from __future__ import annotations

from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.di import ContainerConfig, ContainerFactory
from tokenplatform.main import Application, ApplicationProvider, main
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager


class TestApplication:
    async def test_run_without_container_logs_and_checks_connection(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        log_config = LogConfig(project_root=tmp_path, filename="application.log", console=False)
        log_manager = LogManager(log_config)
        database_manager = DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"))
        check_connection_spy = mocker.spy(DatabaseManager, "check_connection")

        with log_manager:
            try:
                await Application(log_manager=log_manager, database_manager=database_manager).run()
            finally:
                await database_manager.dispose()

        log_path = tmp_path / "logs" / "application.log"
        assert log_path.exists()
        content = log_path.read_text(encoding="utf-8")
        assert "TokenPlatform started" in content
        assert f"log_path={log_path}" in content
        assert "database_connected=True" in content
        check_connection_spy.assert_called_once_with(database_manager)


class TestMain:
    def test_main_injects_managers_and_cleans_up(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, filename="application.log", console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
        )
        setup_spy = mocker.spy(LogManager, "setup")
        close_spy = mocker.spy(LogManager, "close")
        check_connection_spy = mocker.spy(DatabaseManager, "check_connection")
        dispose_spy = mocker.spy(DatabaseManager, "dispose")
        run_spy = mocker.spy(Application, "run")

        main(config=config)

        run_spy.assert_called_once()
        application = run_spy.call_args.args[0]
        assert isinstance(application._log_manager, LogManager)
        assert isinstance(application._database_manager, DatabaseManager)
        assert setup_spy.call_count == 1
        check_connection_spy.assert_called_once_with(application._database_manager)
        dispose_spy.assert_called_once_with(application._database_manager)
        assert close_spy.call_args is not None
        assert close_spy.call_args.args[0] is application._log_manager
        assert application._log_manager._sink_ids == []
        log_path = tmp_path / "logs" / "application.log"
        content = log_path.read_text(encoding="utf-8")
        assert "TokenPlatform started" in content
        assert "database_connected=True" in content

    def test_main_closes_container_when_run_fails(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, filename="failure.log", console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
        )
        close_spy = mocker.spy(LogManager, "close")
        dispose_spy = mocker.spy(DatabaseManager, "dispose")
        mocker.patch.object(Application, "run", new_callable=mocker.AsyncMock, side_effect=RuntimeError("run failed"))

        with pytest.raises(RuntimeError, match="run failed"):
            main(config=config)

        dispose_spy.assert_called_once()
        assert close_spy.call_args is not None
        assert close_spy.call_args.args[0]._sink_ids == []

    def test_main_closes_container_when_check_connection_fails(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        config = ContainerConfig(
            log=LogConfig(project_root=tmp_path, filename="failure.log", console=False),
            database=DatabaseConfig(url="sqlite+aiosqlite:///:memory:"),
        )
        close_spy = mocker.spy(LogManager, "close")
        dispose_spy = mocker.spy(DatabaseManager, "dispose")
        check_connection_mock = mocker.patch.object(
            DatabaseManager,
            "check_connection",
            new_callable=mocker.AsyncMock,
            side_effect=RuntimeError("check failed"),
        )

        with pytest.raises(RuntimeError, match="check failed"):
            main(config=config)

        check_connection_mock.assert_called_once()
        dispose_spy.assert_called_once()
        assert close_spy.call_args is not None
        assert close_spy.call_args.args[0]._sink_ids == []

    def test_main_without_config_uses_default_configuration(self, mocker: MockerFixture) -> None:
        container = mocker.AsyncMock()
        application = container.get.return_value
        create_container_mock = mocker.patch.object(
            ContainerFactory,
            "create_async_container",
            autospec=True,
            return_value=container,
        )

        main()

        factory = create_container_mock.call_args.args[0]
        create_container_mock.assert_called_once_with(factory)
        assert factory.config == ContainerConfig()
        providers = factory.build_providers()
        assert any(isinstance(provider, ApplicationProvider) for provider in providers)
        container.get.assert_awaited_once_with(Application)
        application.run.assert_awaited_once_with()
        container.close.assert_awaited_once_with()
