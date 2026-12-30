from __future__ import annotations

import sys
from pathlib import Path

import pytest
from dishka import Container, Scope, make_container
from loguru import logger
from pytest_mock import MockerFixture
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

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
    def __init__(self, container: Container) -> None:
        self._container = container

    def run(self) -> None:
        with self._container() as request_scope:
            session = request_scope.get(Session)
            session.execute(text("INSERT INTO sample_rows (id, value) VALUES (2, 'failed')"))
            session.flush()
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
    def test_default_config_resolves_project_paths(self) -> None:
        container = make_container(CoreProvider())
        try:
            resolver = container.get(LogPathResolver)
            assert resolver.is_packaged is False
            expected_dir = Path(__file__).resolve().parents[2] / "logs"
            assert resolver.log_dir == expected_dir
            assert resolver.log_path == expected_dir / "tokenplatform.log"
        finally:
            container.close()

    def test_custom_config_provides_singleton_log_manager(self, tmp_path: Path) -> None:
        config = LogConfig(
            project_root=tmp_path,
            filename="worker.log",
            level="DEBUG",
            console=False,
        )
        container = make_container(CoreProvider(config))
        try:
            resolver = container.get(LogPathResolver)
            manager = container.get(LogManager)
            assert manager.path_resolver is resolver
            assert manager is container.get(LogManager)
            expected_path = tmp_path / "logs" / "worker.log"
            assert resolver.log_path == expected_path
            assert manager.log_path == expected_path
            assert expected_path.parent.is_dir()
            assert expected_path.exists()
            assert len(manager._sink_ids) == 1
            logger.info("provider-log-line")
            assert "provider-log-line" in expected_path.read_text(encoding="utf-8")
        finally:
            container.close()
        assert manager._sink_ids == []
        content_after_close = manager.log_path.read_text(encoding="utf-8")
        logger.info("after-close-line")
        assert manager.log_path.read_text(encoding="utf-8") == content_after_close

    def test_packaged_config_uses_custom_app_name(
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
        container = make_container(CoreProvider(config))
        try:
            resolver = container.get(LogPathResolver)
            assert resolver.is_packaged is True
            assert resolver.log_path == tmp_path / "CustomApp" / "custom.log"
        finally:
            container.close()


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
            url="sqlite:///:memory:",
            echo=True,
            pool_pre_ping=False,
            busy_timeout_ms=1500,
            project_root=tmp_path,
            app_name="Worker",
            filename="worker.db",
        )
        assert config.url == "sqlite:///:memory:"
        assert config.echo is True
        assert config.pool_pre_ping is False
        assert config.busy_timeout_ms == 1500
        assert config.project_root == tmp_path
        assert config.app_name == "Worker"
        assert config.filename == "worker.db"


class TestStorageProvider:
    def test_default_config_resolves_project_paths(self) -> None:
        container = make_container(StorageProvider())
        try:
            resolver = container.get(DatabasePathResolver)
            expected_path = Path(__file__).resolve().parents[2] / "data" / "tokenplatform.db"
            assert resolver.db_path == expected_path
            assert resolver.url == f"sqlite:///{expected_path.as_posix()}"
        finally:
            container.close()

    def test_custom_config_provides_singleton_resources(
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
        container = make_container(StorageProvider(config))
        try:
            resolver = container.get(DatabasePathResolver)
            manager = container.get(DatabaseManager)
            engine = container.get(Engine)
            session_factory = container.get(sessionmaker[Session])
            assert resolver.db_path == tmp_path / "data" / "custom.db"
            assert manager is container.get(DatabaseManager)
            assert manager.url == resolver.url
            assert engine is manager.engine
            assert session_factory is manager.session_factory
            assert engine.echo is True
            assert manager.check_connection() is True
            with engine.connect() as connection:
                assert connection.execute(text("PRAGMA busy_timeout")).scalar_one() == 2500
        finally:
            container.close()
        dispose_spy.assert_called_once_with(manager)

    def test_request_session_is_scoped_and_closed(
        self,
        mocker: MockerFixture,
    ) -> None:
        container = make_container(StorageProvider(DatabaseConfig(url="sqlite:///:memory:")))
        try:
            with container() as first_scope:
                first_session = first_scope.get(Session)
                close_spy = mocker.spy(first_session, "close")
                assert first_session is first_scope.get(Session)
                assert first_session.execute(text("SELECT 1")).scalar_one() == 1
            assert close_spy.call_count == 1
            with container() as second_scope:
                second_session = second_scope.get(Session)
                assert second_session is not first_session
                assert second_session is second_scope.get(Session)
                assert second_session.execute(text("SELECT 1")).scalar_one() == 1
        finally:
            container.close()

    def test_normal_scope_exit_does_not_commit_uncommitted_work(self) -> None:
        container = make_container(StorageProvider(DatabaseConfig(url="sqlite:///:memory:")))
        try:
            with container() as setup_scope:
                setup_session = setup_scope.get(Session)
                setup_session.execute(text("CREATE TABLE sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
                setup_session.commit()
            with container() as uncommitted_scope:
                session = uncommitted_scope.get(Session)
                session.execute(text("INSERT INTO sample_rows (id, value) VALUES (1, 'pending')"))
                session.flush()
            with container() as verify_scope:
                verify_session = verify_scope.get(Session)
                assert verify_session.execute(text("SELECT COUNT(*) FROM sample_rows")).scalar_one() == 0
        finally:
            container.close()

    def test_failed_scope_rolls_back_uncommitted_work(self) -> None:
        container = make_container(StorageProvider(DatabaseConfig(url="sqlite:///:memory:")))
        try:
            with container() as setup_scope:
                setup_session = setup_scope.get(Session)
                setup_session.execute(text("CREATE TABLE sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
                setup_session.commit()
            with pytest.raises(RuntimeError, match="boom"):
                FailingSessionWork(container).run()
            with container() as verify_scope:
                verify_session = verify_scope.get(Session)
                assert verify_session.execute(text("SELECT COUNT(*) FROM sample_rows")).scalar_one() == 0
        finally:
            container.close()

    def test_committed_work_persists_after_scope_exit(self) -> None:
        container = make_container(StorageProvider(DatabaseConfig(url="sqlite:///:memory:")))
        try:
            with container() as setup_scope:
                setup_session = setup_scope.get(Session)
                setup_session.execute(text("CREATE TABLE sample_rows (id INTEGER PRIMARY KEY, value TEXT)"))
                setup_session.commit()
            with container() as committing_scope:
                session = committing_scope.get(Session)
                session.execute(text("INSERT INTO sample_rows (id, value) VALUES (3, 'kept')"))
                session.commit()
            with container() as verify_scope:
                verify_session = verify_scope.get(Session)
                assert verify_session.execute(text("SELECT COUNT(*) FROM sample_rows")).scalar_one() == 1
        finally:
            container.close()
