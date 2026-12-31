from __future__ import annotations

import runpy
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import tokenplatform
from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.di import ContainerConfig
from tokenplatform.main import Application
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator


class MigrationScripts:
    @staticmethod
    def head() -> str:
        head = ScriptDirectory.from_config(DatabaseMigrator.build_config()).get_current_head()
        assert head is not None
        return head

    @staticmethod
    def prepare_source_checkout(monkeypatch: pytest.MonkeyPatch, project_root: Path) -> None:
        package_file = project_root / "src" / "tokenplatform" / "__init__.py"
        package_file.parent.mkdir(parents=True)
        monkeypatch.setattr(tokenplatform, "__file__", str(package_file))
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)
        (project_root / "pyproject.toml").write_text("", encoding="utf-8")
        source = Path(__file__).resolve().parents[1] / "migrations"
        shutil.copytree(source, project_root / "migrations", ignore=shutil.ignore_patterns("__pycache__"))


class TestApplication:
    async def test_run_migrates_in_memory_database_using_live_connection(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), paths=paths) as database_manager:
            with LogManager(LogConfig(console=False), paths=paths) as log_manager:
                application = Application(
                    log_manager=log_manager,
                    database_manager=database_manager,
                    migrator=DatabaseMigrator(),
                )
                await application.run()
            async with database_manager.engine.connect() as connection:
                result = await connection.execute(text("SELECT version_num FROM alembic_version"))
                assert result.scalar_one() == MigrationScripts.head()


class TestMain:
    @pytest.mark.parametrize("console", [False, True])
    async def test_main_migrates_empty_database_and_logs_started(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        console: bool,
    ) -> None:
        paths = AppPaths(project_root=tmp_path)
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="application.log", console=console),
            database=DatabaseConfig(filename="application.db"),
        )

        await Application.launch(config)
        captured = capsys.readouterr()

        database_path = paths.data_dir / "application.db"
        with closing(sqlite3.connect(database_path)) as connection:
            version_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            journal_mode_row = connection.execute("PRAGMA journal_mode").fetchone()
        assert version_row == (MigrationScripts.head(),)
        assert journal_mode_row == ("wal",)
        log_path = paths.log_dir / "application.log"
        content = log_path.read_text(encoding="utf-8")
        assert "TokenPlatform started" in content
        assert f"log_path={log_path}" in content
        if console:
            assert captured.err.count("TokenPlatform started") == 1
        else:
            assert captured.out == ""
            assert captured.err == ""

    async def test_launch_routes_alembic_stdlib_logs_into_application_log(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="migration-bridge.log", console=False),
            database=DatabaseConfig(filename="migration-bridge.db"),
        )

        await Application.launch(config)

        content = (paths.log_dir / "migration-bridge.log").read_text(encoding="utf-8")
        assert "Context impl SQLiteImpl." in content
        assert "Running upgrade" in content
        assert "TokenPlatform started" in content

    @pytest.mark.parametrize("console", [False, True])
    async def test_main_repeated_startup_preserves_existing_data(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        console: bool,
    ) -> None:
        paths = AppPaths(project_root=tmp_path)
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="repeat.log", console=console),
            database=DatabaseConfig(filename="repeat.db"),
        )
        database_path = paths.data_dir / "repeat.db"

        await Application.launch(config)
        first_capture = capsys.readouterr()
        with closing(sqlite3.connect(database_path)) as connection:
            connection.execute("CREATE TABLE preserved_records (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
            connection.execute("INSERT INTO preserved_records (value) VALUES (?)", ("kept",))
            connection.commit()
        await Application.launch(config)
        second_capture = capsys.readouterr()

        with closing(sqlite3.connect(database_path)) as connection:
            records = connection.execute("SELECT value FROM preserved_records").fetchall()
            versions = connection.execute("SELECT version_num FROM alembic_version").fetchall()
        assert records == [("kept",)]
        assert versions == [(MigrationScripts.head(),)]
        assert (paths.log_dir / "repeat.log").read_text(encoding="utf-8").count("TokenPlatform started") == 2
        if console:
            assert first_capture.err.count("TokenPlatform started") == 1
            assert second_capture.err.count("TokenPlatform started") == 1
        else:
            assert first_capture.out == ""
            assert first_capture.err == ""
            assert second_capture.out == ""
            assert second_capture.err == ""

    async def test_main_invalid_database_path_propagates_operational_error_without_starting(
        self,
        tmp_path: Path,
    ) -> None:
        workspace = tmp_path / "workspace"
        paths = AppPaths(project_root=workspace)
        database_directory = paths.data_dir
        database_directory.mkdir(parents=True, exist_ok=True)
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="failure.log", console=False),
            database=DatabaseConfig(url=f"sqlite+aiosqlite:///{database_directory.as_posix()}"),
        )

        with pytest.raises(OperationalError):
            await Application.launch(config)

        content = (paths.log_dir / "failure.log").read_text(encoding="utf-8")
        assert "TokenPlatform started" not in content
        shutil.rmtree(workspace)
        assert not workspace.exists()

    async def test_main_unknown_migration_revision_fails_without_starting(self, tmp_path: Path) -> None:
        workspace = tmp_path / "workspace"
        paths = AppPaths(project_root=workspace)
        database_path = paths.data_dir / "unknown.db"
        database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database_path)) as connection:
            connection.execute(
                "CREATE TABLE alembic_version ("
                "version_num VARCHAR(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            connection.execute("INSERT INTO alembic_version (version_num) VALUES (?)", ("unknown_revision",))
            connection.commit()
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="unknown.log", console=False),
            database=DatabaseConfig(filename="unknown.db"),
        )

        with pytest.raises(CommandError, match="unknown_revision"):
            await Application.launch(config)

        content = (paths.log_dir / "unknown.log").read_text(encoding="utf-8")
        assert "TokenPlatform started" not in content
        shutil.rmtree(workspace)
        assert not workspace.exists()

    async def test_main_releases_resources_after_successful_exit(self, tmp_path: Path) -> None:
        workspace = tmp_path / "workspace"
        paths = AppPaths(project_root=workspace)
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="cleanup.log", console=False),
            database=DatabaseConfig(filename="cleanup.db"),
        )

        await Application.launch(config)

        log_path = paths.log_dir / "cleanup.log"
        log_path.unlink()
        (paths.data_dir / "cleanup.db").unlink()
        shutil.rmtree(workspace)
        assert not workspace.exists()

    def test_script_entry_initializes_default_database_and_logs_once(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project_root = tmp_path / "checkout"
        MigrationScripts.prepare_source_checkout(monkeypatch, project_root)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        entry_point = Path(__file__).resolve().parents[1] / "src" / "tokenplatform" / "main.py"

        runpy.run_path(str(entry_point), run_name="__main__")

        database_path = project_root / "data" / "tokenplatform.db"
        log_path = project_root / "logs" / "tokenplatform.log"
        assert database_path.is_file()
        with closing(sqlite3.connect(database_path)) as connection:
            version_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version_row == (MigrationScripts.head(),)
        content = log_path.read_text(encoding="utf-8")
        assert content.count("TokenPlatform started") == 1
        assert f"log_path={log_path}" in content
        assert not (elsewhere / "data").exists()
        assert not (elsewhere / "logs").exists()
