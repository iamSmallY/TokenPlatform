from __future__ import annotations

import base64
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx2
import pytest
from dishka import AsyncContainer, Provider, Scope, provide
from dishka.integrations.fastapi import FromDishka, inject
from fastapi import FastAPI
from loguru import logger
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.security import SecretCipher
from tokenplatform.di import ContainerConfig, ContainerFactory
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager


@dataclass(frozen=True, slots=True)
class Greeting:
    message: str


class GreetingProvider(Provider):
    @provide(scope=Scope.APP)
    def provide_greeting(self) -> Greeting:
        return Greeting("hello")


class CustomLogManagerProvider(Provider):
    def __init__(self, config: LogConfig, paths: AppPaths) -> None:
        super().__init__(scope=Scope.APP)
        self._config = config
        self._paths = paths

    @provide(scope=Scope.APP, override=True)
    def provide_log_manager(self) -> Iterable[LogManager]:
        manager = LogManager(self._config, paths=self._paths)
        with manager:
            yield manager


class InjectionEndpoints:
    def __init__(self) -> None:
        self.log_managers: list[LogManager] = []
        self.database_managers: list[DatabaseManager] = []
        self.sessions: list[AsyncSession] = []

    @inject
    async def read_probe(
        self,
        log_manager: FromDishka[LogManager],
        database_manager: FromDishka[DatabaseManager],
        session: FromDishka[AsyncSession],
    ) -> dict[str, str]:
        self.log_managers.append(log_manager)
        self.database_managers.append(database_manager)
        self.sessions.append(session)
        logger.info("fastapi-probe-line")
        result = await session.execute(text("SELECT 1"))
        probe = result.scalar_one()
        return {
            "log_path": log_manager.log_path.as_posix(),
            "database_url": database_manager.url,
            "probe": str(probe),
        }

    @inject
    async def create_sample_table(self, session: FromDishka[AsyncSession]) -> dict[str, str]:
        self.sessions.append(session)
        await session.execute(text("CREATE TABLE IF NOT EXISTS sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
        await session.commit()
        return {"status": "created"}

    @inject
    async def fail_sample_write(self, session: FromDishka[AsyncSession]) -> dict[str, str]:
        self.sessions.append(session)
        await session.execute(text("INSERT INTO sample_rows (id, value) VALUES (1, 'failed')"))
        await session.flush()
        raise RuntimeError("sample write failed")

    @inject
    async def count_sample_rows(self, session: FromDishka[AsyncSession]) -> dict[str, str]:
        self.sessions.append(session)
        result = await session.execute(text("SELECT COUNT(*) FROM sample_rows"))
        count = result.scalar_one()
        return {"count": str(count)}


class TestContainerFactory:
    async def test_default_container_resolves_source_paths_without_creating_files(
        self,
        pytestconfig: pytest.Config,
    ) -> None:
        factory = ContainerFactory()
        container = factory.create_async_container()
        try:
            paths = await container.get(AppPaths)
            assert paths is factory.config.paths
            assert paths.is_packaged is False
            assert paths.log_dir == pytestconfig.rootpath / "logs"
            assert paths.data_dir == pytestconfig.rootpath / "data"
        finally:
            await container.close()

    async def test_create_async_container_injects_shared_paths_and_extra_providers(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        config = ContainerConfig(
            log=LogConfig(filename="sync.log", console=False),
            database=DatabaseConfig(filename="sync.db"),
            paths=paths,
        )
        factory = ContainerFactory(config=config, extra_providers=[GreetingProvider()])
        container = factory.create_async_container()
        assert isinstance(container, AsyncContainer)
        try:
            log_manager = await container.get(LogManager)
            database_manager = await container.get(DatabaseManager)
            greeting = await container.get(Greeting)
            assert log_manager.log_path == paths.log_dir / "sync.log"
            expected_database_path = paths.data_dir / "sync.db"
            assert database_manager.url == f"sqlite+aiosqlite:///{expected_database_path.as_posix()}"
            assert isinstance(database_manager.engine, AsyncEngine)
            assert isinstance(database_manager.session_factory, async_sessionmaker)
            assert await database_manager.check_connection() is True
            assert expected_database_path.exists()
            logger.info("container-log-line")
            await logger.complete()
            assert log_manager.log_path.exists()
            assert "container-log-line" in log_manager.log_path.read_text(encoding="utf-8")
            assert greeting == Greeting("hello")
        finally:
            await container.close()

    async def test_extra_provider_overrides_default_log_manager(self, tmp_path: Path) -> None:
        container_paths = AppPaths(project_root=tmp_path / "container")
        override_paths = AppPaths(project_root=tmp_path / "override")
        override_config = LogConfig(filename="override.log", console=False)
        config = ContainerConfig(
            log=LogConfig(filename="default.log", console=False),
            database=DatabaseConfig(filename="default.db"),
            paths=container_paths,
        )
        factory = ContainerFactory(
            config=config,
            extra_providers=[CustomLogManagerProvider(override_config, override_paths)],
        )
        container = factory.create_async_container()
        try:
            log_manager = await container.get(LogManager)
            database_manager = await container.get(DatabaseManager)
            assert log_manager is await container.get(LogManager)
            assert log_manager.log_path == override_paths.log_dir / override_config.filename
            logger.info("override-log-line")
            await logger.complete()
            assert "override-log-line" in log_manager.log_path.read_text(encoding="utf-8")
            assert not (container_paths.log_dir / config.log.filename).exists()
            expected_database_path = container_paths.data_dir / config.database.filename
            assert database_manager.url == f"sqlite+aiosqlite:///{expected_database_path.as_posix()}"
        finally:
            await container.close()

    async def test_setup_fastapi_injects_request_dependencies(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        config = ContainerConfig(
            log=LogConfig(filename="fastapi.log", console=False),
            database=DatabaseConfig(filename="fastapi.db"),
            paths=paths,
        )
        factory = ContainerFactory(config=config)
        app = FastAPI()
        endpoints = InjectionEndpoints()
        app.add_api_route("/probe", endpoints.read_probe, methods=["GET"])
        container = factory.setup_fastapi(app)
        assert isinstance(container, AsyncContainer)
        assert app.state.dishka_container is container
        expected_path = paths.log_dir / config.log.filename
        expected_database_path = paths.data_dir / config.database.filename
        expected_payload = {
            "log_path": expected_path.as_posix(),
            "database_url": f"sqlite+aiosqlite:///{expected_database_path.as_posix()}",
            "probe": "1",
        }
        transport = httpx2.ASGITransport(app=app)
        try:
            async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
                first_response = await client.get("/probe")
                second_response = await client.get("/probe")
            assert first_response.status_code == 200
            assert second_response.status_code == 200
            assert first_response.json() == expected_payload
            assert second_response.json() == expected_payload
            assert endpoints.log_managers[0] is endpoints.log_managers[1]
            assert endpoints.database_managers[0] is endpoints.database_managers[1]
            logger.info("fastapi-log-line")
            await logger.complete()
            assert expected_path.exists()
            content = expected_path.read_text(encoding="utf-8")
            assert content.count("fastapi-probe-line") == 2
            assert "fastapi-log-line" in content
            assert expected_database_path.exists()
        finally:
            await container.close()
        content_after_close = expected_path.read_text(encoding="utf-8")
        logger.info("after-close-line")
        assert expected_path.read_text(encoding="utf-8") == content_after_close
        expected_database_path.unlink()
        assert not expected_database_path.exists()

    async def test_async_request_session_is_scoped_and_closed(self, tmp_path: Path) -> None:
        config = ContainerConfig(
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
            paths=AppPaths(project_root=tmp_path),
        )
        factory = ContainerFactory(config=config)
        container = factory.create_async_container()
        try:
            async with container() as first_scope:
                first_session = await first_scope.get(AsyncSession)
                assert first_session is await first_scope.get(AsyncSession)
                first_result = await first_session.execute(text("SELECT 1"))
                assert first_result.scalar_one() == 1
                assert first_session.in_transaction() is True
            assert first_session.in_transaction() is False
            async with container() as second_scope:
                second_session = await second_scope.get(AsyncSession)
                assert second_session is not first_session
                assert second_session is await second_scope.get(AsyncSession)
                second_result = await second_session.execute(text("SELECT 1"))
                assert second_result.scalar_one() == 1
                assert second_session.in_transaction() is True
            assert second_session.in_transaction() is False
        finally:
            await container.close()

    async def test_fastapi_request_sessions_are_isolated_and_closed(self, tmp_path: Path) -> None:
        config = ContainerConfig(
            log=LogConfig(filename="isolated.log", console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
            paths=AppPaths(project_root=tmp_path),
        )
        factory = ContainerFactory(config=config)
        app = FastAPI()
        endpoints = InjectionEndpoints()
        app.add_api_route("/probe", endpoints.read_probe, methods=["GET"])
        container = factory.setup_fastapi(app)
        transport = httpx2.ASGITransport(app=app)
        try:
            async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
                first_response = await client.get("/probe")
                second_response = await client.get("/probe")
            assert first_response.status_code == 200
            assert second_response.status_code == 200
            assert endpoints.sessions[0] is not endpoints.sessions[1]
            assert endpoints.sessions[0].in_transaction() is False
            assert endpoints.sessions[1].in_transaction() is False
        finally:
            await container.close()

    async def test_fastapi_request_session_rolls_back_and_closes_on_error(self, tmp_path: Path) -> None:
        config = ContainerConfig(
            log=LogConfig(filename="rollback.log", console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
            paths=AppPaths(project_root=tmp_path),
        )
        factory = ContainerFactory(config=config)
        app = FastAPI()
        endpoints = InjectionEndpoints()
        app.add_api_route("/setup", endpoints.create_sample_table, methods=["GET"])
        app.add_api_route("/fail", endpoints.fail_sample_write, methods=["GET"])
        app.add_api_route("/count", endpoints.count_sample_rows, methods=["GET"])
        container = factory.setup_fastapi(app)
        transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
        try:
            async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
                setup_response = await client.get("/setup")
                fail_response = await client.get("/fail")
                count_response = await client.get("/count")
            assert setup_response.status_code == 200
            assert fail_response.status_code == 500
            assert count_response.status_code == 200
            assert count_response.json() == {"count": "0"}
            assert endpoints.sessions[0] is not endpoints.sessions[1]
            assert endpoints.sessions[1] is not endpoints.sessions[2]
            for session in endpoints.sessions:
                assert session.in_transaction() is False
        finally:
            await container.close()

    async def test_security_services_resolve_with_stored_master_key(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        stored_key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        keyring_backend = mocker.patch("keyring.get_keyring").return_value
        keyring_backend.get_password.return_value = stored_key
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        config = ContainerConfig(paths=paths)
        factory = ContainerFactory(config=config)
        container = factory.create_async_container()
        try:
            cipher = await container.get(SecretCipher)
            expected_cipher = SecretCipher(base64.urlsafe_b64decode(stored_key))
            encrypted = expected_cipher.encrypt("container-round-trip", associated_data="container-round-trip")
            assert cipher.decrypt(encrypted, associated_data="container-round-trip") == "container-round-trip"
            keyring_backend.get_password.assert_called_with("Worker", "master-key")
            keyring_backend.set_password.assert_not_called()
        finally:
            await container.close()
