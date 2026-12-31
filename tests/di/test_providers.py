from __future__ import annotations

import sys
from pathlib import Path

import pytest
from dishka import AsyncContainer, Scope, make_async_container
from loguru import logger
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.log.manager import LogPathResolver
from tokenplatform.di.providers.base import BaseProvider
from tokenplatform.di.providers.core import CoreProvider
from tokenplatform.di.providers.storage import StorageProvider
from tokenplatform.storage.database import DatabaseConfig
from tokenplatform.storage.database.engine import DatabaseManager, DatabasePathResolver


class FixedUserLogDirectory:
    def __init__(self, base: Path) -> None:
        self._base = base

    def __call__(self, appname: str, appauthor: bool | str | None = None) -> str:
        return (self._base / appname).as_posix()


class FailingSessionWork:
    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def run(self) -> None:
        async with self._container() as request_scope:
            session = await request_scope.get(AsyncSession)
            await session.execute(text("INSERT INTO sample_rows (id, value) VALUES (2, 'failed')"))
            await session.flush()
            raise RuntimeError("boom")


class TestBaseProvider:
    def test_default_scope_is_app(self) -> None:
        provider = BaseProvider()
        assert provider.scope is Scope.APP

    def test_custom_scope(self) -> None:
        provider = BaseProvider(scope=Scope.REQUEST)
        assert provider.scope is Scope.REQUEST


class TestLogConfig:
    def test_defaults(self) -> None:
        config = LogConfig()
        assert config.project_root is None
        assert config.app_name == "TokenPlatform"
        assert config.filename == "tokenplatform.log"
        assert config.level == "INFO"
        assert config.console is True

    def test_custom_values(self, tmp_path: Path) -> None:
        config = LogConfig(
            project_root=tmp_path,
            app_name="Worker",
            filename="worker.log",
            level="DEBUG",
            console=False,
        )
        assert config.project_root == tmp_path
        assert config.app_name == "Worker"
        assert config.filename == "worker.log"
        assert config.level == "DEBUG"
        assert config.console is False


class TestCoreProvider:
    async def test_default_config_resolves_project_paths(self, pytestconfig: pytest.Config) -> None:
        container = make_async_container(CoreProvider())
        try:
            resolver = await container.get(LogPathResolver)
            assert resolver.is_packaged is False
            expected_dir = pytestconfig.rootpath / "logs"
            assert resolver.log_dir == expected_dir
            assert resolver.log_path == expected_dir / "tokenplatform.log"
        finally:
            await container.close()

    async def test_custom_config_provides_singleton_log_manager(self, tmp_path: Path) -> None:
        config = LogConfig(
            project_root=tmp_path,
            filename="worker.log",
            level="DEBUG",
            console=False,
        )
        container = make_async_container(CoreProvider(config))
        try:
            resolver = await container.get(LogPathResolver)
            manager = await container.get(LogManager)
            assert manager.path_resolver is resolver
            assert manager is await container.get(LogManager)
            expected_path = tmp_path / "logs" / "worker.log"
            assert resolver.log_path == expected_path
            assert manager.log_path == expected_path
            assert expected_path.parent.is_dir()
            assert expected_path.exists()
            assert len(manager._sink_ids) == 1
            logger.info("provider-log-line")
            assert "provider-log-line" in expected_path.read_text(encoding="utf-8")
        finally:
            await container.close()
        assert manager._sink_ids == []
        content_after_close = manager.log_path.read_text(encoding="utf-8")
        logger.info("after-close-line")
        assert manager.log_path.read_text(encoding="utf-8") == content_after_close

    async def test_packaged_config_uses_custom_app_name(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            "tokenplatform.core.log.manager.user_log_dir",
            FixedUserLogDirectory(tmp_path),
        )
        config = LogConfig(app_name="CustomApp", filename="custom.log", console=False)
        container = make_async_container(CoreProvider(config))
        try:
            resolver = await container.get(LogPathResolver)
            assert resolver.is_packaged is True
            assert resolver.log_path == tmp_path / "CustomApp" / "custom.log"
        finally:
            await container.close()


class TestDatabaseConfig:
    def test_defaults(self) -> None:
        config = DatabaseConfig()
        assert config.url is None
        assert config.echo is False
        assert config.pool_pre_ping is True
        assert config.busy_timeout_ms == 5000
        assert config.project_root is None
        assert config.app_name == "TokenPlatform"
        assert config.filename == "tokenplatform.db"

    def test_custom_values(self, tmp_path: Path) -> None:
        config = DatabaseConfig(
            url="sqlite+aiosqlite:///:memory:",
            echo=True,
            pool_pre_ping=False,
            busy_timeout_ms=1500,
            project_root=tmp_path,
            app_name="Worker",
            filename="worker.db",
        )
        assert config.url == "sqlite+aiosqlite:///:memory:"
        assert config.echo is True
        assert config.pool_pre_ping is False
        assert config.busy_timeout_ms == 1500
        assert config.project_root == tmp_path
        assert config.app_name == "Worker"
        assert config.filename == "worker.db"


class TestStorageProvider:
    async def test_default_config_resolves_project_paths(self, pytestconfig: pytest.Config) -> None:
        container = make_async_container(StorageProvider())
        try:
            resolver = await container.get(DatabasePathResolver)
            expected_path = pytestconfig.rootpath / "data" / "tokenplatform.db"
            assert resolver.db_path == expected_path
            assert resolver.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"
        finally:
            await container.close()

    async def test_custom_config_provides_singleton_resources(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        dispose_spy = mocker.spy(DatabaseManager, "dispose")
        config = DatabaseConfig(
            echo=True,
            busy_timeout_ms=2500,
            project_root=tmp_path,
            filename="custom.db",
        )
        container = make_async_container(StorageProvider(config))
        try:
            resolver = await container.get(DatabasePathResolver)
            manager = await container.get(DatabaseManager)
            engine = await container.get(AsyncEngine)
            session_factory = await container.get(async_sessionmaker[AsyncSession])
            expected_path = tmp_path / "data" / "custom.db"
            assert resolver.db_path == expected_path
            assert manager is await container.get(DatabaseManager)
            assert manager.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"
            assert engine is manager.engine
            assert session_factory is manager.session_factory
            assert engine.echo is True
            assert await manager.check_connection() is True
            async with engine.connect() as connection:
                busy_timeout = await connection.execute(text("PRAGMA busy_timeout"))
                assert busy_timeout.scalar_one() == 2500
        finally:
            await container.close()
        dispose_spy.assert_called_once_with(manager)

    async def test_request_session_is_scoped_and_closed(
        self,
        mocker: MockerFixture,
    ) -> None:
        container = make_async_container(StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")))
        try:
            async with container() as first_scope:
                first_session = await first_scope.get(AsyncSession)
                close_spy = mocker.spy(first_session, "close")
                assert first_session is await first_scope.get(AsyncSession)
                first_result = await first_session.execute(text("SELECT 1"))
                assert first_result.scalar_one() == 1
            assert close_spy.call_count == 1
            async with container() as second_scope:
                second_session = await second_scope.get(AsyncSession)
                assert second_session is not first_session
                assert second_session is await second_scope.get(AsyncSession)
                second_result = await second_session.execute(text("SELECT 1"))
                assert second_result.scalar_one() == 1
        finally:
            await container.close()

    async def test_normal_scope_exit_does_not_commit_uncommitted_work(self) -> None:
        container = make_async_container(StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")))
        try:
            async with container() as setup_scope:
                setup_session = await setup_scope.get(AsyncSession)
                await setup_session.execute(text("CREATE TABLE sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
                await setup_session.commit()
            async with container() as uncommitted_scope:
                session = await uncommitted_scope.get(AsyncSession)
                await session.execute(text("INSERT INTO sample_rows (id, value) VALUES (1, 'pending')"))
                await session.flush()
            async with container() as verify_scope:
                verify_session = await verify_scope.get(AsyncSession)
                count_result = await verify_session.execute(text("SELECT COUNT(*) FROM sample_rows"))
                assert count_result.scalar_one() == 0
        finally:
            await container.close()

    async def test_failed_scope_rolls_back_uncommitted_work(self) -> None:
        container = make_async_container(StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")))
        try:
            async with container() as setup_scope:
                setup_session = await setup_scope.get(AsyncSession)
                await setup_session.execute(text("CREATE TABLE sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
                await setup_session.commit()
            with pytest.raises(RuntimeError, match="boom"):
                await FailingSessionWork(container).run()
            async with container() as verify_scope:
                verify_session = await verify_scope.get(AsyncSession)
                count_result = await verify_session.execute(text("SELECT COUNT(*) FROM sample_rows"))
                assert count_result.scalar_one() == 0
        finally:
            await container.close()

    async def test_committed_work_persists_after_scope_exit(self) -> None:
        container = make_async_container(StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")))
        try:
            async with container() as setup_scope:
                setup_session = await setup_scope.get(AsyncSession)
                await setup_session.execute(text("CREATE TABLE sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
                await setup_session.commit()
            async with container() as committing_scope:
                session = await committing_scope.get(AsyncSession)
                await session.execute(text("INSERT INTO sample_rows (id, value) VALUES (3, 'kept')"))
                await session.commit()
            async with container() as verify_scope:
                verify_session = await verify_scope.get(AsyncSession)
                count_result = await verify_session.execute(text("SELECT COUNT(*) FROM sample_rows"))
                assert count_result.scalar_one() == 1
        finally:
            await container.close()
