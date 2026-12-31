from __future__ import annotations

import io
import runpy
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import tokenplatform
from tokenplatform.core.log import LogConfig
from tokenplatform.core.paths import AppPaths
from tokenplatform.di import ContainerConfig
from tokenplatform.main import Application, main
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database.migration import DatabaseMigrator


class MigrationScripts:
    @staticmethod
    def head() -> str:
        head = ScriptDirectory.from_config(DatabaseMigrator.build_config()).get_current_head()
        assert head is not None
        return head

    @staticmethod
    def copy_into(project_root: Path) -> Path:
        source = Path(__file__).resolve().parents[1] / "migrations"
        target = project_root / "migrations"
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        return target

    @staticmethod
    def prepare_package(monkeypatch: pytest.MonkeyPatch, package_file: Path) -> None:
        package_file.parent.mkdir(parents=True)
        monkeypatch.setattr(tokenplatform, "__file__", str(package_file))
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)

    @staticmethod
    def prepare_source_checkout(monkeypatch: pytest.MonkeyPatch, project_root: Path) -> None:
        MigrationScripts.prepare_package(monkeypatch, project_root / "src" / "tokenplatform" / "__init__.py")
        (project_root / "pyproject.toml").write_text("", encoding="utf-8")
        MigrationScripts.copy_into(project_root)


class TestApplication:
    async def test_run_migrates_in_memory_database_using_live_connection(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        database_manager = DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), paths=paths)
        try:
            await Application(database_manager=database_manager).run()
            async with database_manager.engine.connect() as connection:
                result = await connection.execute(text("SELECT version_num FROM alembic_version"))
            assert result.scalar_one() == MigrationScripts.head()
        finally:
            await database_manager.dispose()


class TestMigrationEnvironment:
    def test_online_upgrade_uses_explicit_url_and_wal(self, tmp_path: Path) -> None:
        database_path = tmp_path / "cli-online.db"
        config = DatabaseMigrator.build_config()
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path.as_posix()}")

        command.upgrade(config, "head")

        with closing(sqlite3.connect(database_path)) as connection:
            version_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            journal_mode_row = connection.execute("PRAGMA journal_mode").fetchone()
        assert version_row == (MigrationScripts.head(),)
        assert journal_mode_row == ("wal",)

    def test_offline_upgrade_renders_version_table_sql(self, tmp_path: Path) -> None:
        output_buffer = io.StringIO()
        config = DatabaseMigrator.build_config(output_buffer=output_buffer)
        config.set_main_option("sqlalchemy.url", f"sqlite:///{(tmp_path / 'offline.db').as_posix()}")

        command.upgrade(config, "head", sql=True)

        output = output_buffer.getvalue()
        assert "alembic_version" in output
        assert not (tmp_path / "offline.db").exists()

    def test_source_checkout_upgrade_uses_project_root_with_percent_path(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project_root = tmp_path / "project%root"
        MigrationScripts.prepare_source_checkout(monkeypatch, project_root)
        migration_root = project_root / "migrations"
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        database_path = tmp_path / "source-percent.db"
        config = DatabaseMigrator.build_config()
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path.as_posix()}")

        assert config.get_main_option("script_location") == migration_root.resolve().as_posix()

        command.upgrade(config, "head")

        with closing(sqlite3.connect(database_path)) as connection:
            version_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version_row == (MigrationScripts.head(),)

    def test_frozen_bundle_upgrade_uses_meipass_migrations(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bundle_root = tmp_path / "bundle%frozen"
        migration_root = MigrationScripts.copy_into(bundle_root)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(bundle_root), raising=False)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        database_path = tmp_path / "frozen.db"
        config = DatabaseMigrator.build_config()
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path.as_posix()}")

        assert config.get_main_option("script_location") == migration_root.resolve().as_posix()

        command.upgrade(config, "head")

        with closing(sqlite3.connect(database_path)) as connection:
            version_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version_row == (MigrationScripts.head(),)

    def test_missing_migrations_raise_without_cwd_fallback(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        bundle_root = tmp_path / "empty-bundle"
        migration_root = MigrationScripts.copy_into(bundle_root)
        for version_file in (migration_root / "versions").glob("*.py"):
            version_file.unlink()
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(bundle_root), raising=False)
        monkeypatch.chdir(Path(__file__).resolve().parents[1])

        with pytest.raises(FileNotFoundError):
            DatabaseMigrator.build_config()

    def test_source_checkout_upgrade_without_url_builds_database_in_checkout(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        project_root = tmp_path / "source-checkout"
        MigrationScripts.prepare_source_checkout(monkeypatch, project_root)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        config = DatabaseMigrator.build_config()

        command.upgrade(config, "head")

        database_path = project_root / "data" / "tokenplatform.db"
        assert database_path.is_file()
        with closing(sqlite3.connect(database_path)) as connection:
            version_row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version_row == (MigrationScripts.head(),)
        assert not (elsewhere / "data").exists()

    def test_wheel_install_rejects_cwd_migrations_without_source_or_bundle(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        MigrationScripts.prepare_package(monkeypatch, tmp_path / "site-packages" / "tokenplatform" / "__init__.py")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        MigrationScripts.copy_into(elsewhere)
        monkeypatch.chdir(elsewhere)

        with pytest.raises(RuntimeError, match="source checkout or a frozen application bundle"):
            DatabaseMigrator.build_config()


class TestMain:
    @pytest.mark.parametrize("console", [False, True])
    def test_main_migrates_empty_database_and_logs_started(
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

        main(config=config)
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

    @pytest.mark.parametrize("console", [False, True])
    def test_main_repeated_startup_preserves_existing_data(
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

        main(config=config)
        first_capture = capsys.readouterr()
        with closing(sqlite3.connect(database_path)) as connection:
            connection.execute("CREATE TABLE preserved_records (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
            connection.execute("INSERT INTO preserved_records (value) VALUES (?)", ("kept",))
            connection.commit()
        main(config=config)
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

    def test_main_invalid_database_path_propagates_operational_error_without_starting(self, tmp_path: Path) -> None:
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
            main(config=config)

        content = (paths.log_dir / "failure.log").read_text(encoding="utf-8")
        assert "TokenPlatform started" not in content
        shutil.rmtree(workspace)
        assert not workspace.exists()

    def test_main_unknown_migration_revision_fails_without_starting(self, tmp_path: Path) -> None:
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
            main(config=config)

        content = (paths.log_dir / "unknown.log").read_text(encoding="utf-8")
        assert "TokenPlatform started" not in content
        shutil.rmtree(workspace)
        assert not workspace.exists()

    def test_main_releases_resources_after_successful_exit(self, tmp_path: Path) -> None:
        workspace = tmp_path / "workspace"
        paths = AppPaths(project_root=workspace)
        config = ContainerConfig(
            paths=paths,
            log=LogConfig(filename="cleanup.log", console=False),
            database=DatabaseConfig(filename="cleanup.db"),
        )

        main(config=config)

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
