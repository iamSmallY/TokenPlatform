from __future__ import annotations

from pathlib import Path

import pytest
from dishka import AsyncContainer, make_async_container
from loguru import logger
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.di.providers.core import CoreProvider
from tokenplatform.di.providers.storage import StorageProvider
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator


class ConnectionCloseRecorder:
    def __init__(self) -> None:
        self.closed_connections: list[object] = []

    def __call__(self, dbapi_connection: object, connection_record: object) -> None:
        self.closed_connections.append(dbapi_connection)


class FailingSessionWork:
    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def run(self) -> None:
        async with self._container() as request_scope:
            session = await request_scope.get(AsyncSession)
            await session.execute(text("INSERT INTO sample_rows (id, value) VALUES (2, 'failed')"))
            await session.flush()
            raise RuntimeError("boom")


class TestCoreProvider:
    async def test_injected_paths_write_logs_and_stop_after_close(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        config = LogConfig(filename="worker.log", level="DEBUG", console=False)
        container = make_async_container(CoreProvider(config), context={AppPaths: paths})
        try:
            manager = await container.get(LogManager)
            assert manager is await container.get(LogManager)
            expected_path = paths.log_dir / config.filename
            assert manager.log_path == expected_path
            assert expected_path.parent.is_dir()
            logger.debug("provider-debug-line")
            await logger.complete()
            assert expected_path.exists()
            assert "provider-debug-line" in expected_path.read_text(encoding="utf-8")
        finally:
            await container.close()
        content_after_close = manager.log_path.read_text(encoding="utf-8")
        logger.info("after-close-line")
        assert manager.log_path.read_text(encoding="utf-8") == content_after_close


class TestStorageProvider:
    async def test_custom_config_provides_singleton_resources_and_disposes(
        self,
        tmp_path: Path,
    ) -> None:
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        config = DatabaseConfig(echo=True, busy_timeout_ms=2500, filename="custom.db")
        container = make_async_container(StorageProvider(config), context={AppPaths: paths})
        close_recorder = ConnectionCloseRecorder()
        try:
            manager = await container.get(DatabaseManager)
            engine = await container.get(AsyncEngine)
            session_factory = await container.get(async_sessionmaker[AsyncSession])
            migrator = await container.get(DatabaseMigrator)
            expected_path = paths.data_dir / config.filename
            assert manager is await container.get(DatabaseManager)
            assert migrator is await container.get(DatabaseMigrator)
            assert manager.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"
            assert engine is manager.engine
            assert session_factory is manager.session_factory
            assert engine.echo is True
            assert await manager.check_connection() is True
            assert expected_path.exists()
            async with engine.connect() as connection:
                busy_timeout = await connection.execute(text("PRAGMA busy_timeout"))
                assert busy_timeout.scalar_one() == 2500
            event.listen(engine.sync_engine, "close", close_recorder)
            assert close_recorder.closed_connections == []
        finally:
            await container.close()
        assert len(close_recorder.closed_connections) > 0

    async def test_explicit_url_takes_precedence_over_injected_paths(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        config = DatabaseConfig(url="sqlite+aiosqlite:///:memory:", filename="ignored.db")
        container = make_async_container(StorageProvider(config), context={AppPaths: paths})
        try:
            manager = await container.get(DatabaseManager)
            assert manager.url == "sqlite+aiosqlite:///:memory:"
            assert await manager.check_connection() is True
            assert not paths.data_dir.exists()
        finally:
            await container.close()

    async def test_request_session_is_scoped_and_closed(self, tmp_path: Path) -> None:
        container = make_async_container(
            StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")),
            context={AppPaths: AppPaths(project_root=tmp_path)},
        )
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

    async def test_normal_scope_exit_does_not_commit_uncommitted_work(self, tmp_path: Path) -> None:
        container = make_async_container(
            StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")),
            context={AppPaths: AppPaths(project_root=tmp_path)},
        )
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

    async def test_failed_scope_rolls_back_uncommitted_work(self, tmp_path: Path) -> None:
        container = make_async_container(
            StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")),
            context={AppPaths: AppPaths(project_root=tmp_path)},
        )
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

    async def test_committed_work_persists_after_scope_exit(self, tmp_path: Path) -> None:
        container = make_async_container(
            StorageProvider(DatabaseConfig(url="sqlite+aiosqlite:///:memory:")),
            context={AppPaths: AppPaths(project_root=tmp_path)},
        )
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
