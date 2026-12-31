from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from platformdirs import user_data_dir
from sqlalchemy import event, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database import engine as database_engine
from tokenplatform.storage.database.engine import (
    DatabasePathResolver,
    SqlitePragmaConfigurator,
)


class FixedUserDataDirectory:
    def __init__(self, base: Path) -> None:
        self._base = base

    def __call__(self, appname: str, appauthor: bool | str | None = None) -> str:
        return (self._base / appname).as_posix()


class CreateAsyncEngineStub:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self.calls: list[tuple[URL, bool, bool]] = []

    def __call__(self, url: URL, *, echo: bool, pool_pre_ping: bool) -> AsyncEngine:
        self.calls.append((url, echo, pool_pre_ping))
        return self._engine


class EventListenRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[object, str, object]] = []

    def __call__(self, target: object, identifier: str, fn: object) -> None:
        self.calls.append((target, identifier, fn))


class PathMkdirRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def __call__(self, *args: object, **kwargs: object) -> None:
        self.calls.append((args, kwargs))


class TestDatabasePathResolver:
    def test_development_default_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        resolver = DatabasePathResolver()
        expected_path = Path(__file__).resolve().parents[3] / "data" / "tokenplatform.db"
        assert resolver.is_packaged is False
        assert resolver.db_path == expected_path
        assert resolver.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"

    def test_development_custom_project_root(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        resolver = DatabasePathResolver(DatabaseConfig(project_root=tmp_path))
        expected_path = tmp_path / "data" / "tokenplatform.db"
        assert resolver.is_packaged is False
        assert resolver.db_path == expected_path
        assert resolver.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"

    def test_packaged_default_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        resolver = DatabasePathResolver()
        expected_path = Path(user_data_dir("TokenPlatform", appauthor=False)) / "tokenplatform.db"
        assert resolver.is_packaged is True
        assert resolver.db_path == expected_path
        assert resolver.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"

    def test_packaged_custom_app_name_and_filename(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            "tokenplatform.storage.database.engine.user_data_dir",
            FixedUserDataDirectory(tmp_path),
        )
        resolver = DatabasePathResolver(DatabaseConfig(app_name="CustomApp", filename="custom.db"))
        expected_path = tmp_path / "CustomApp" / "custom.db"
        assert resolver.is_packaged is True
        assert resolver.db_path == expected_path
        assert resolver.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"


class TestSqlitePragmaConfigurator:
    def test_negative_busy_timeout_raises(self) -> None:
        with pytest.raises(ValueError, match="busy_timeout_ms must be non-negative"):
            SqlitePragmaConfigurator(-1)


class TestDatabaseManager:
    async def test_custom_path_resolver(self, tmp_path: Path) -> None:
        resolver = DatabasePathResolver(DatabaseConfig(project_root=tmp_path, filename="resolved.db"))
        db_path = tmp_path / "data" / "resolved.db"
        manager = DatabaseManager(path_resolver=resolver)
        try:
            assert resolver.url == f"sqlite+aiosqlite:///{db_path.as_posix()}"
            assert manager.url == f"sqlite+aiosqlite:///{db_path.as_posix()}"
            assert db_path.parent.is_dir()
            assert await manager.check_connection() is True
            assert db_path.exists()
        finally:
            await manager.dispose()

    async def test_file_backed_sqlite(self, tmp_path: Path) -> None:
        db_path = tmp_path / "nested" / "data" / "test.db"
        explicit_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
        manager = DatabaseManager(DatabaseConfig(url=explicit_url, busy_timeout_ms=2500))
        try:
            assert manager.url == f"sqlite+aiosqlite:///{db_path.as_posix()}"
            assert db_path.parent.is_dir()
            assert await manager.check_connection() is True
            async with manager.engine.connect() as connection:
                journal_mode = await connection.execute(text("PRAGMA journal_mode"))
                assert journal_mode.scalar_one() == "wal"
                foreign_keys = await connection.execute(text("PRAGMA foreign_keys"))
                assert foreign_keys.scalar_one() == 1
                busy_timeout = await connection.execute(text("PRAGMA busy_timeout"))
                assert busy_timeout.scalar_one() == 2500
            async with manager.session_factory.begin() as session:
                await session.execute(text("CREATE TABLE sample_items (id INTEGER PRIMARY KEY, name TEXT)"))
                await session.execute(text("INSERT INTO sample_items (id, name) VALUES (1, 'kept')"))
            async with manager.engine.connect() as connection:
                result = await connection.execute(text("SELECT COUNT(*) FROM sample_items"))
                assert result.scalar_one() == 1
            with pytest.raises(IntegrityError):
                async with manager.session_factory.begin() as session:
                    await session.execute(text("INSERT INTO sample_items (id, name) VALUES (1, 'duplicate')"))
            async with manager.engine.connect() as connection:
                result = await connection.execute(text("SELECT COUNT(*) FROM sample_items"))
                assert result.scalar_one() == 1
            async with manager.session_factory() as session:
                assert await session.scalar(text("SELECT COUNT(*) FROM sample_items")) == 1
        finally:
            await manager.dispose()
        assert await manager.check_connection() is True
        await manager.dispose()

    async def test_memory_sqlite(self) -> None:
        explicit_url = "sqlite+aiosqlite:///:memory:"
        manager = DatabaseManager(DatabaseConfig(url=explicit_url))
        try:
            assert manager.url == explicit_url
            assert await manager.check_connection() is True
            async with manager.session_factory.begin() as session:
                await session.execute(text("CREATE TABLE memory_items (id INTEGER PRIMARY KEY)"))
                await session.execute(text("INSERT INTO memory_items (id) VALUES (42)"))
            async with manager.session_factory() as session:
                result = await session.execute(text("SELECT id FROM memory_items"))
                assert result.scalar_one() == 42
        finally:
            await manager.dispose()

    async def _insert_then_fail(self, manager: DatabaseManager) -> None:
        async with manager.session_factory.begin() as session:
            await session.execute(text("INSERT INTO transaction_items (id, name) VALUES (2, 'rolled-back')"))
            raise RuntimeError("force rollback")

    async def test_async_transaction_commit_and_rollback(self) -> None:
        manager = DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"))
        try:
            async with manager.engine.begin() as connection:
                await connection.execute(text("CREATE TABLE transaction_items (id INTEGER PRIMARY KEY, name TEXT)"))
            async with manager.session_factory.begin() as session:
                await session.execute(text("INSERT INTO transaction_items (id, name) VALUES (1, 'committed')"))
            with pytest.raises(RuntimeError, match="force rollback"):
                await self._insert_then_fail(manager)
            async with manager.session_factory() as session:
                result = await session.execute(text("SELECT id FROM transaction_items ORDER BY id"))
                assert result.scalars().all() == [1]
        finally:
            await manager.dispose()

    async def test_check_connection_failure(self, tmp_path: Path) -> None:
        manager = DatabaseManager(DatabaseConfig(url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}"))
        try:
            assert await manager.check_connection() is False
        finally:
            await manager.dispose()

    async def test_session_factory_creates_working_sessions(self) -> None:
        manager = DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"))
        try:
            async with manager.session_factory() as session:
                result = await session.execute(text("SELECT 1"))
                assert result.scalar_one() == 1
        finally:
            await manager.dispose()

    async def test_default_arguments_resolve_packaged_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytestconfig: pytest.Config
    ) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            "tokenplatform.storage.database.engine.user_data_dir",
            FixedUserDataDirectory(tmp_path),
        )
        repo_data_dir = pytestconfig.rootpath / "data"
        repo_data_existed = repo_data_dir.exists()
        manager = DatabaseManager()
        try:
            expected_path = tmp_path / "TokenPlatform" / "tokenplatform.db"
            assert manager.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"
            assert await manager.check_connection() is True
            assert expected_path.exists()
            assert repo_data_dir.exists() == repo_data_existed
        finally:
            await manager.dispose()

    async def test_sqlite_url_without_database_creates_no_directories(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mkdir_recorder = PathMkdirRecorder()
        monkeypatch.setattr(Path, "mkdir", mkdir_recorder)
        manager = DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite://"))
        try:
            assert manager.url == "sqlite+aiosqlite://"
            assert await manager.check_connection() is True
        finally:
            await manager.dispose()
        assert mkdir_recorder.calls == []

    async def test_non_sqlite_engine_skips_sqlite_setup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        engine_mock = AsyncMock(spec=AsyncEngine)
        dialect_mock = MagicMock()
        dialect_mock.name = "postgresql"
        engine_mock.dialect = dialect_mock
        create_engine_stub = CreateAsyncEngineStub(engine_mock)
        listen_recorder = EventListenRecorder()
        mkdir_recorder = PathMkdirRecorder()
        monkeypatch.setattr(database_engine, "create_async_engine", create_engine_stub)
        monkeypatch.setattr(event, "listen", listen_recorder)
        monkeypatch.setattr(Path, "mkdir", mkdir_recorder)
        explicit_url = "postgresql+asyncpg://user@localhost/tokenplatform"
        manager = DatabaseManager(
            DatabaseConfig(
                url=explicit_url,
                echo=True,
                pool_pre_ping=False,
            )
        )
        try:
            assert manager.url == explicit_url
            assert manager.engine is engine_mock
            assert len(create_engine_stub.calls) == 1
            called_url, echo, pool_pre_ping = create_engine_stub.calls[0]
            assert called_url.get_backend_name() == "postgresql"
            assert called_url.get_driver_name() == "asyncpg"
            assert echo is True
            assert pool_pre_ping is False
            assert mkdir_recorder.calls == []
            assert listen_recorder.calls == []
        finally:
            await manager.dispose()
        engine_mock.dispose.assert_called_once()
