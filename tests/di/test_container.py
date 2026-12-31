from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx2
import pytest
from dishka import AsyncContainer, Provider, Scope, provide
from dishka.integrations.fastapi import FastapiProvider, FromDishka, inject
from fastapi import FastAPI
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.log.manager import LogPathResolver
from tokenplatform.di import ContainerConfig, ContainerFactory
from tokenplatform.di.providers.core import CoreProvider
from tokenplatform.di.providers.storage import StorageProvider
from tokenplatform.storage.database import DatabaseConfig
from tokenplatform.storage.database.engine import DatabaseManager, DatabasePathResolver


@dataclass(frozen=True, slots=True)
class Greeting:
    message: str


class GreetingProvider(Provider):
    @provide(scope=Scope.APP)
    def provide_greeting(self) -> Greeting:
        return Greeting("hello")


class CustomLogPathResolverProvider(Provider):
    def __init__(self, resolver: LogPathResolver) -> None:
        super().__init__(scope=Scope.APP)
        self._resolver = resolver

    @provide(scope=Scope.APP)
    def provide_log_path_resolver(self) -> LogPathResolver:
        return self._resolver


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


class TestContainerConfig:
    def test_defaults(self) -> None:
        config = ContainerConfig()
        assert config.log == LogConfig()
        assert config.database == DatabaseConfig()

    def test_custom_values(self, tmp_path: Path) -> None:
        log_config = LogConfig(project_root=tmp_path)
        database_config = DatabaseConfig(url="sqlite+aiosqlite:///:memory:")
        config = ContainerConfig(log=log_config, database=database_config)
        assert config.log is log_config
        assert config.database is database_config


class TestContainerFactory:
    async def test_default_config_resolves_project_paths(self, pytestconfig: pytest.Config) -> None:
        container = ContainerFactory().create_async_container()
        try:
            log_resolver = await container.get(LogPathResolver)
            database_resolver = await container.get(DatabasePathResolver)
            expected_log_dir = pytestconfig.rootpath / "logs"
            assert log_resolver.is_packaged is False
            assert log_resolver.log_dir == expected_log_dir
            assert log_resolver.log_path == expected_log_dir / "tokenplatform.log"
            expected_database_path = pytestconfig.rootpath / "data" / "tokenplatform.db"
            assert database_resolver.db_path == expected_database_path
            assert database_resolver.url == f"sqlite+aiosqlite:///{expected_database_path.as_posix()}"
        finally:
            await container.close()

    def test_custom_config(self, tmp_path: Path) -> None:
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
        )
        factory = ContainerFactory(config=config)
        assert factory.config is config

    def test_build_providers_without_fastapi(self) -> None:
        extra = GreetingProvider()
        factory = ContainerFactory(extra_providers=[extra])
        providers = factory.build_providers()
        assert len(providers) == 3
        assert isinstance(providers[0], CoreProvider)
        assert isinstance(providers[1], StorageProvider)
        assert providers[2] is extra

    def test_build_providers_with_fastapi(self) -> None:
        extra = GreetingProvider()
        factory = ContainerFactory(extra_providers=[extra])
        providers = factory.build_providers(include_fastapi=True)
        assert len(providers) == 4
        assert isinstance(providers[0], CoreProvider)
        assert isinstance(providers[1], StorageProvider)
        assert isinstance(providers[2], FastapiProvider)
        assert providers[3] is extra

    async def test_extra_providers_override_default_provider(self, tmp_path: Path) -> None:
        custom_resolver = LogPathResolver(
            LogConfig(
                project_root=tmp_path / "override",
                filename="override.log",
            )
        )
        config = ContainerConfig(
            log=LogConfig(
                project_root=tmp_path / "default",
                filename="default.log",
                console=False,
            ),
        )
        factory = ContainerFactory(
            config=config,
            extra_providers=[CustomLogPathResolverProvider(custom_resolver)],
        )
        container = factory.create_async_container()
        try:
            resolved_resolver = await container.get(LogPathResolver)
            log_manager = await container.get(LogManager)
            assert resolved_resolver is custom_resolver
            assert log_manager.path_resolver is custom_resolver
            assert log_manager.log_path == tmp_path / "override" / "logs" / "override.log"
        finally:
            await container.close()

    async def test_create_async_container_resolves_configured_services(self, tmp_path: Path) -> None:
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, filename="sync.log", console=False),
            database=DatabaseConfig(
                project_root=tmp_path,
                filename="sync.db",
            ),
        )
        factory = ContainerFactory(config=config, extra_providers=[GreetingProvider()])
        container = factory.create_async_container()
        assert isinstance(container, AsyncContainer)
        try:
            log_resolver = await container.get(LogPathResolver)
            database_resolver = await container.get(DatabasePathResolver)
            manager = await container.get(DatabaseManager)
            greeting = await container.get(Greeting)
            assert log_resolver.log_path == tmp_path / "logs" / "sync.log"
            expected_database_path = tmp_path / "data" / "sync.db"
            assert database_resolver.db_path == expected_database_path
            assert database_resolver.url == f"sqlite+aiosqlite:///{expected_database_path.as_posix()}"
            assert manager.url == f"sqlite+aiosqlite:///{expected_database_path.as_posix()}"
            assert isinstance(manager.engine, AsyncEngine)
            assert isinstance(manager.session_factory, async_sessionmaker)
            assert await manager.check_connection() is True
            assert greeting == Greeting("hello")
        finally:
            await container.close()

    async def test_create_async_container_resolves_services(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        dispose_spy = mocker.spy(DatabaseManager, "dispose")
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, filename="async.log", console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
        )
        factory = ContainerFactory(config=config, extra_providers=[GreetingProvider()])
        container = factory.create_async_container()
        assert isinstance(container, AsyncContainer)
        try:
            log_manager = await container.get(LogManager)
            database_manager = await container.get(DatabaseManager)
            greeting = await container.get(Greeting)
            assert log_manager.log_path == tmp_path / "logs" / "async.log"
            assert log_manager.log_path.exists()
            assert database_manager.url == "sqlite+aiosqlite:///:memory:"
            assert await database_manager.check_connection() is True
            assert greeting == Greeting("hello")
        finally:
            await container.close()
        assert log_manager._sink_ids == []
        dispose_spy.assert_called_once_with(database_manager)

    async def test_setup_fastapi_injects_request_dependencies(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        dispose_spy = mocker.spy(DatabaseManager, "dispose")
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
        )
        factory = ContainerFactory(config=config)
        app = FastAPI()
        endpoints = InjectionEndpoints()
        app.add_api_route("/probe", endpoints.read_probe, methods=["GET"])
        container = factory.setup_fastapi(app)
        assert isinstance(container, AsyncContainer)
        assert app.state.dishka_container is container
        expected_path = tmp_path / "logs" / "tokenplatform.log"
        expected_payload = {
            "log_path": expected_path.as_posix(),
            "database_url": "sqlite+aiosqlite:///:memory:",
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
            assert len(endpoints.log_managers) == 2
            assert endpoints.log_managers[0] is endpoints.log_managers[1]
            assert len(endpoints.database_managers) == 2
            assert endpoints.database_managers[0] is endpoints.database_managers[1]
            assert len(endpoints.log_managers[0]._sink_ids) == 1
            assert expected_path.exists()
        finally:
            await container.close()
        assert endpoints.log_managers[0]._sink_ids == []
        dispose_spy.assert_called_once_with(endpoints.database_managers[0])

    async def test_async_request_session_is_scoped_and_closed(
        self,
        mocker: MockerFixture,
    ) -> None:
        config = ContainerConfig(database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"))
        factory = ContainerFactory(config=config)
        container = factory.create_async_container()
        try:
            async with container() as first_scope:
                first_session = await first_scope.get(AsyncSession)
                first_close_spy = mocker.spy(first_session, "close")
                assert first_session is await first_scope.get(AsyncSession)
                first_result = await first_session.execute(text("SELECT 1"))
                assert first_result.scalar_one() == 1
            assert first_close_spy.call_count == 1
            async with container() as second_scope:
                second_session = await second_scope.get(AsyncSession)
                second_close_spy = mocker.spy(second_session, "close")
                assert second_session is not first_session
                assert second_session is await second_scope.get(AsyncSession)
                second_result = await second_session.execute(text("SELECT 1"))
                assert second_result.scalar_one() == 1
            assert second_close_spy.call_count == 1
        finally:
            await container.close()

    async def test_fastapi_request_sessions_are_isolated_and_closed(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        close_spy = mocker.spy(AsyncSession, "close")
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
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
            assert len(endpoints.sessions) == 2
            assert endpoints.sessions[0] is not endpoints.sessions[1]
            assert close_spy.call_count == 2
            close_spy.assert_any_call(endpoints.sessions[0])
            close_spy.assert_any_call(endpoints.sessions[1])
        finally:
            await container.close()

    async def test_fastapi_request_session_rolls_back_and_closes_on_error(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        close_spy = mocker.spy(AsyncSession, "close")
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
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
            assert len(endpoints.sessions) == 3
            assert endpoints.sessions[1] is not endpoints.sessions[2]
            assert close_spy.call_count == 3
            close_spy.assert_any_call(endpoints.sessions[0])
            close_spy.assert_any_call(endpoints.sessions[1])
            close_spy.assert_any_call(endpoints.sessions[2])
        finally:
            await container.close()
