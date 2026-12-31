from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import cast, override

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import IntegrityError, NoSuchModuleError
from sqlalchemy.pool import ConnectionPoolEntry

from tokenplatform.core import AppPaths
from tokenplatform.core import paths as paths_module
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database import engine as database_engine
from tokenplatform.storage.database.engine import SqliteEngineConfigurator


class FixedUserDataDirectory:
    def __init__(self, base: Path) -> None:
        self._base = base

    def __call__(self, appname: str, appauthor: bool | str | None = None) -> str:
        return (self._base / appname).as_posix()


class StubDialect:
    name: str = "postgresql"


class StubAsyncEngine:
    def __init__(self) -> None:
        self.dialect = StubDialect()
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


class CreateAsyncEngineRecorder:
    def __init__(self, engine: StubAsyncEngine) -> None:
        self._engine = engine
        self.url: URL | None = None
        self.options: dict[str, object] = {}

    def __call__(self, url: URL, *, echo: bool, pool_pre_ping: bool, hide_parameters: bool) -> StubAsyncEngine:
        self.url = url
        self.options = {"echo": echo, "pool_pre_ping": pool_pre_ping, "hide_parameters": hide_parameters}
        return self._engine


class RecordingCursor:
    def __init__(self, statements: list[str]) -> None:
        self._statements = statements
        self.closed = False

    def execute(self, statement: str) -> None:
        self._statements.append(statement)

    def close(self) -> None:
        self.closed = True


class RecordingConnection:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.cursors: list[RecordingCursor] = []

    def cursor(self) -> RecordingCursor:
        cursor = RecordingCursor(self.statements)
        self.cursors.append(cursor)
        return cursor


class LogRecordCollector(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    @override
    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


class TestSqliteEngineConfigurator:
    def test_negative_busy_timeout_raises(self) -> None:
        with pytest.raises(ValueError, match="busy_timeout_ms must be non-negative"):
            SqliteEngineConfigurator(-1)

    def test_ensure_directory_creates_parent_for_file_database(self, tmp_path: Path) -> None:
        database_path = tmp_path / "nested" / "data" / "created.db"
        url = make_url(f"sqlite+aiosqlite:///{database_path.as_posix()}")
        SqliteEngineConfigurator.ensure_directory(url)
        assert database_path.parent.is_dir()
        assert not database_path.exists()

    def test_ensure_directory_skips_memory_and_file_uris(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        SqliteEngineConfigurator.ensure_directory(make_url("sqlite+aiosqlite://"))
        SqliteEngineConfigurator.ensure_directory(make_url("sqlite+aiosqlite:///:memory:"))
        SqliteEngineConfigurator.ensure_directory(make_url("sqlite+aiosqlite:///file:shared?mode=memory&uri=true"))
        assert list(tmp_path.iterdir()) == []

    def test_busy_timeout_pragma_executes_first(self) -> None:
        connection = RecordingConnection()
        configurator = SqliteEngineConfigurator(busy_timeout_ms=2500)

        configurator(cast(DBAPIConnection, connection), cast(ConnectionPoolEntry, object()))

        assert connection.statements == [
            "PRAGMA busy_timeout=2500",
            "PRAGMA journal_mode=WAL",
            "PRAGMA foreign_keys=ON",
            "PRAGMA synchronous=NORMAL",
        ]
        assert connection.cursors[0].closed is True


class TestDatabaseManager:
    async def test_default_url_uses_project_paths(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        expected_path = tmp_path / "data" / "resolved.db"
        async with DatabaseManager(DatabaseConfig(filename="resolved.db"), paths=paths) as manager:
            assert manager.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"
            assert expected_path.parent.is_dir()
            assert await manager.check_connection() is True
            assert expected_path.exists()

    async def test_default_url_uses_packaged_paths(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(paths_module, "user_data_dir", FixedUserDataDirectory(tmp_path))
        paths = AppPaths(app_name="CustomApp")
        expected_path = tmp_path / "CustomApp" / "packaged.db"
        async with DatabaseManager(DatabaseConfig(filename="packaged.db"), paths=paths) as manager:
            assert manager.url == f"sqlite+aiosqlite:///{expected_path.as_posix()}"
            assert await manager.check_connection() is True
            assert expected_path.exists()

    async def test_explicit_url_overrides_paths_and_skips_data_directory(self, tmp_path: Path) -> None:
        explicit_url = "sqlite+aiosqlite:///:memory:"
        async with DatabaseManager(
            DatabaseConfig(url=explicit_url),
            paths=AppPaths(project_root=tmp_path),
        ) as manager:
            assert manager.url == explicit_url
            assert await manager.check_connection() is True
            assert not (tmp_path / "data").exists()

    async def test_file_backed_sqlite(self, tmp_path: Path) -> None:
        db_path = tmp_path / "nested" / "data" / "test.db"
        explicit_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
        async with DatabaseManager(
            DatabaseConfig(url=explicit_url, busy_timeout_ms=2500),
            AppPaths(project_root=tmp_path),
        ) as manager:
            assert manager.url == explicit_url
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
        assert await manager.check_connection() is True
        await manager.dispose()

    async def test_memory_sqlite(self) -> None:
        explicit_url = "sqlite+aiosqlite:///:memory:"
        async with DatabaseManager(DatabaseConfig(url=explicit_url), AppPaths()) as manager:
            assert manager.url == explicit_url
            assert await manager.check_connection() is True
            async with manager.session_factory.begin() as session:
                await session.execute(text("CREATE TABLE memory_items (id INTEGER PRIMARY KEY)"))
                await session.execute(text("INSERT INTO memory_items (id) VALUES (42)"))
            async with manager.session_factory() as session:
                result = await session.execute(text("SELECT id FROM memory_items"))
                assert result.scalar_one() == 42

    async def _insert_then_fail(self, manager: DatabaseManager) -> None:
        async with manager.session_factory.begin() as session:
            await session.execute(text("INSERT INTO transaction_items (id, name) VALUES (2, 'rolled-back')"))
            raise RuntimeError("force rollback")

    async def test_async_transaction_commit_and_rollback(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.execute(text("CREATE TABLE transaction_items (id INTEGER PRIMARY KEY, name TEXT)"))
            async with manager.session_factory.begin() as session:
                await session.execute(text("INSERT INTO transaction_items (id, name) VALUES (1, 'committed')"))
            with pytest.raises(RuntimeError, match="force rollback"):
                await self._insert_then_fail(manager)
            async with manager.session_factory() as session:
                result = await session.execute(text("SELECT id FROM transaction_items ORDER BY id"))
                assert result.scalars().all() == [1]

    async def test_check_connection_failure(self, tmp_path: Path) -> None:
        async with DatabaseManager(
            DatabaseConfig(url=f"sqlite+aiosqlite:///{tmp_path.as_posix()}"),
            AppPaths(project_root=tmp_path),
        ) as manager:
            assert await manager.check_connection() is False

    async def test_session_factory_creates_working_sessions(self) -> None:
        async with (
            DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager,
            manager.session_factory() as session,
        ):
            result = await session.execute(text("SELECT 1"))
            assert result.scalar_one() == 1

    async def test_sqlite_url_without_database_creates_no_directories(self, tmp_path: Path) -> None:
        async with DatabaseManager(
            DatabaseConfig(url="sqlite+aiosqlite://"),
            paths=AppPaths(project_root=tmp_path),
        ) as manager:
            assert manager.url == "sqlite+aiosqlite://"
            assert await manager.check_connection() is True
            assert not (tmp_path / "data").exists()

    async def test_echo_logging_hides_bound_parameters(self) -> None:
        engine_logger = logging.getLogger("sqlalchemy.engine.Engine")
        collector = LogRecordCollector()
        previous_level = engine_logger.level
        engine_logger.addHandler(collector)
        engine_logger.setLevel(logging.INFO)
        try:
            async with (
                DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:", echo=True), AppPaths()) as manager,
                manager.engine.connect() as connection,
            ):
                await connection.execute(
                    text("SELECT :secret_value AS value"),
                    {"secret_value": "classified-token"},
                )
        finally:
            engine_logger.removeHandler(collector)
            collector.close()
            engine_logger.setLevel(previous_level)
        assert any("SELECT" in message for message in collector.messages)
        assert all("classified-token" not in message for message in collector.messages)

    @pytest.mark.parametrize("echo", [False, True])
    async def test_echo_controls_sql_logging_without_driver_debug_stdout_or_parameters(
        self,
        echo: bool,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        paths = AppPaths(project_root=tmp_path)
        bound_value = "classified-secret-token"
        log_config = LogConfig(filename="echo.log", console=False, level="DEBUG")
        with LogManager(log_config, paths=paths) as log_manager:
            async with (
                DatabaseManager(
                    DatabaseConfig(url="sqlite+aiosqlite:///:memory:", echo=echo),
                    paths,
                ) as manager,
                manager.engine.connect() as connection,
            ):
                await connection.execute(
                    text("SELECT :secret_value AS echo_marker_4f9c"),
                    {"secret_value": bound_value},
                )
                logging.getLogger("aiosqlite").debug("driver-debug-probe")
        content = log_manager.log_path.read_text(encoding="utf-8")
        captured = capsys.readouterr()
        assert content.count("echo_marker_4f9c") == int(echo)
        assert "echo_marker_4f9c" not in captured.out
        assert "echo_marker_4f9c" not in captured.err
        for output in (content, captured.out, captured.err):
            assert bound_value not in output
            assert "driver-debug-probe" not in output

    def test_failed_echo_engine_construction_preserves_external_engine_handler(self) -> None:
        engine_logger = logging.getLogger("sqlalchemy.engine.Engine")
        collector = LogRecordCollector()
        previous_level = engine_logger.level
        engine_logger.addHandler(collector)
        engine_logger.setLevel(logging.INFO)
        try:
            with pytest.raises(NoSuchModuleError):
                DatabaseManager(
                    DatabaseConfig(url="unsupporteddialect://localhost/missing", echo=True),
                    AppPaths(),
                )
            engine_logger.info("post failure probe")
        finally:
            engine_logger.removeHandler(collector)
            collector.close()
            engine_logger.setLevel(previous_level)
        assert collector.messages == ["post failure probe"]

    async def test_non_sqlite_engine_skips_sqlite_configuration(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_engine = StubAsyncEngine()
        recorder = CreateAsyncEngineRecorder(stub_engine)
        monkeypatch.setattr(database_engine, "create_async_engine", recorder)
        explicit_url = "postgresql+asyncpg://user@localhost/tokenplatform"
        async with DatabaseManager(
            DatabaseConfig(url=explicit_url, echo=True, pool_pre_ping=False),
            paths=AppPaths(project_root=tmp_path),
        ) as manager:
            assert manager.url == explicit_url
            assert recorder.url is not None
            assert recorder.url.get_backend_name() == "postgresql"
            assert recorder.url.get_driver_name() == "asyncpg"
            assert recorder.options == {"echo": True, "pool_pre_ping": False, "hide_parameters": True}
            assert not (tmp_path / "data").exists()
        assert stub_engine.disposed is True
