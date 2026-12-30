from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from platformdirs import user_data_dir
from sqlalchemy import Engine, event, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database import engine as database_engine
from tokenplatform.storage.database.engine import (
    DatabasePathResolver,
    SessionScope,
    SqlitePragmaConfigurator,
)


class FixedUserDataDirectory:
    def __init__(self, base: Path) -> None:
        self._base = base

    def __call__(self, appname: str, appauthor: bool | str | None = None) -> str:
        return (self._base / appname).as_posix()


class CreateEngineStub:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self.calls: list[tuple[URL, bool, bool]] = []

    def __call__(self, url: URL, *, echo: bool, pool_pre_ping: bool) -> Engine:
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
        assert resolver.url == f"sqlite:///{expected_path.as_posix()}"

    def test_development_custom_project_root(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        resolver = DatabasePathResolver(DatabaseConfig(project_root=tmp_path))
        expected_path = tmp_path / "data" / "tokenplatform.db"
        assert resolver.is_packaged is False
        assert resolver.db_path == expected_path
        assert resolver.url == f"sqlite:///{expected_path.as_posix()}"

    def test_packaged_default_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        resolver = DatabasePathResolver()
        expected_path = Path(user_data_dir("TokenPlatform", appauthor=False)) / "tokenplatform.db"
        assert resolver.is_packaged is True
        assert resolver.db_path == expected_path
        assert resolver.url == f"sqlite:///{expected_path.as_posix()}"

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
        assert resolver.url == f"sqlite:///{expected_path.as_posix()}"


class TestSqlitePragmaConfigurator:
    def test_negative_busy_timeout_raises(self) -> None:
        with pytest.raises(ValueError, match="busy_timeout_ms must be non-negative"):
            SqlitePragmaConfigurator(-1)


class TestDatabaseManager:
    def test_custom_path_resolver(self, tmp_path: Path) -> None:
        resolver = DatabasePathResolver(DatabaseConfig(project_root=tmp_path, filename="resolved.db"))
        manager = DatabaseManager(path_resolver=resolver)
        try:
            assert manager.url == resolver.url
            db_path = tmp_path / "data" / "resolved.db"
            assert db_path.parent.is_dir()
            assert manager.check_connection() is True
            assert db_path.exists()
        finally:
            manager.dispose()

    def test_file_backed_sqlite(self, tmp_path: Path) -> None:
        db_path = tmp_path / "nested" / "data" / "test.db"
        explicit_url = f"sqlite:///{db_path.as_posix()}"
        manager = DatabaseManager(DatabaseConfig(url=explicit_url, busy_timeout_ms=2500))
        try:
            assert manager.url == explicit_url
            assert db_path.parent.is_dir()
            assert manager.check_connection() is True
            with manager.engine.connect() as connection:
                assert connection.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
                assert connection.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
                assert connection.execute(text("PRAGMA busy_timeout")).scalar_one() == 2500
            with manager.session_scope() as session:
                session.execute(text("CREATE TABLE sample_items (id INTEGER PRIMARY KEY, name TEXT)"))
                session.execute(text("INSERT INTO sample_items (id, name) VALUES (1, 'kept')"))
            with manager.engine.connect() as connection:
                assert connection.execute(text("SELECT COUNT(*) FROM sample_items")).scalar_one() == 1
            with pytest.raises(IntegrityError), manager.session_scope() as session:
                session.execute(text("INSERT INTO sample_items (id, name) VALUES (1, 'duplicate')"))
            with manager.engine.connect() as connection:
                assert connection.execute(text("SELECT COUNT(*) FROM sample_items")).scalar_one() == 1
            session = manager.create_session()
            try:
                assert session.execute(text("SELECT COUNT(*) FROM sample_items")).scalar_one() == 1
            finally:
                session.close()
        finally:
            manager.dispose()
        assert manager.check_connection() is True
        manager.dispose()

    def test_memory_sqlite(self) -> None:
        manager = DatabaseManager(DatabaseConfig(url="sqlite:///:memory:"))
        try:
            assert manager.url == "sqlite:///:memory:"
            assert manager.check_connection() is True
            with manager.session_scope() as session:
                session.execute(text("CREATE TABLE memory_items (id INTEGER PRIMARY KEY)"))
                session.execute(text("INSERT INTO memory_items (id) VALUES (42)"))
            with manager.session_scope() as session:
                assert session.execute(text("SELECT id FROM memory_items")).scalar_one() == 42
        finally:
            manager.dispose()

    def test_check_connection_failure(self, tmp_path: Path) -> None:
        manager = DatabaseManager(DatabaseConfig(url=f"sqlite:///{tmp_path.as_posix()}"))
        try:
            assert manager.check_connection() is False
        finally:
            manager.dispose()

    def test_session_scope_exit_without_enter(self) -> None:
        manager = DatabaseManager(DatabaseConfig(url="sqlite:///:memory:"))
        try:
            scope = manager.session_scope()
            assert isinstance(scope, SessionScope)
            assert scope.__exit__(None, None, None) is None
        finally:
            manager.dispose()

    def test_session_factory_creates_working_sessions(self) -> None:
        manager = DatabaseManager(DatabaseConfig(url="sqlite:///:memory:"))
        try:
            session = manager.session_factory()
            try:
                assert session.execute(text("SELECT 1")).scalar_one() == 1
            finally:
                session.close()
        finally:
            manager.dispose()

    def test_default_arguments_resolve_packaged_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(
            "tokenplatform.storage.database.engine.user_data_dir",
            FixedUserDataDirectory(tmp_path),
        )
        repo_data_dir = Path(__file__).resolve().parents[3] / "data"
        repo_data_existed = repo_data_dir.exists()
        manager = DatabaseManager()
        try:
            expected_path = tmp_path / "TokenPlatform" / "tokenplatform.db"
            assert manager.url == f"sqlite:///{expected_path.as_posix()}"
            assert manager.check_connection() is True
            assert expected_path.exists()
            assert repo_data_dir.exists() == repo_data_existed
        finally:
            manager.dispose()

    def test_sqlite_url_without_database_creates_no_directories(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mkdir_recorder = PathMkdirRecorder()
        monkeypatch.setattr(Path, "mkdir", mkdir_recorder)
        manager = DatabaseManager(DatabaseConfig(url="sqlite://"))
        try:
            assert manager.url == "sqlite://"
            assert manager.check_connection() is True
        finally:
            manager.dispose()
        assert mkdir_recorder.calls == []

    def test_non_sqlite_engine_skips_sqlite_setup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        engine_mock = MagicMock(spec=Engine)
        dialect_mock = MagicMock()
        dialect_mock.name = "postgresql"
        engine_mock.dialect = dialect_mock
        create_engine_stub = CreateEngineStub(engine_mock)
        listen_recorder = EventListenRecorder()
        mkdir_recorder = PathMkdirRecorder()
        monkeypatch.setattr(database_engine, "create_engine", create_engine_stub)
        monkeypatch.setattr(event, "listen", listen_recorder)
        monkeypatch.setattr(Path, "mkdir", mkdir_recorder)
        manager = DatabaseManager(
            DatabaseConfig(
                url="postgresql://user@localhost/tokenplatform",
                echo=True,
                pool_pre_ping=False,
            )
        )
        assert manager.engine is engine_mock
        assert len(create_engine_stub.calls) == 1
        called_url, echo, pool_pre_ping = create_engine_stub.calls[0]
        assert called_url.get_backend_name() == "postgresql"
        assert echo is True
        assert pool_pre_ping is False
        assert mkdir_recorder.calls == []
        assert listen_recorder.calls == []
        manager.dispose()
        engine_mock.dispose.assert_called_once()
