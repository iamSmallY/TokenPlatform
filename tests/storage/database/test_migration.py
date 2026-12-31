from __future__ import annotations

import io
import logging
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory

import tokenplatform
from tokenplatform.storage.database import DatabaseMigrator


class MigrationScripts:
    @staticmethod
    def head() -> str:
        head = ScriptDirectory.from_config(DatabaseMigrator.build_config()).get_current_head()
        assert head is not None
        return head

    @staticmethod
    def copy_into(project_root: Path) -> Path:
        source = Path(__file__).resolve().parents[3] / "migrations"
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
        monkeypatch.chdir(Path(__file__).resolve().parents[3])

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

    def test_file_config_keeps_existing_loggers_enabled(self, tmp_path: Path) -> None:
        config_file = tmp_path / "alembic.ini"
        config_file.write_text(
            "[loggers]\n"
            "keys = root\n\n"
            "[handlers]\n"
            "keys = console\n\n"
            "[formatters]\n"
            "keys = simple\n\n"
            "[logger_root]\n"
            "level = INFO\n"
            "handlers = console\n\n"
            "[handler_console]\n"
            "class = StreamHandler\n"
            "level = NOTSET\n"
            "formatter = simple\n"
            "args = ()\n\n"
            "[formatter_simple]\n"
            "format = %(message)s\n",
            encoding="utf-8",
        )
        existing_logger = logging.getLogger("tokenplatform.existing_logger")
        existing_logger.disabled = False
        root_logger = logging.getLogger()
        previous_handlers = list(root_logger.handlers)
        previous_level = root_logger.level
        config = DatabaseMigrator.build_config()
        config.config_file_name = config_file.as_posix()
        config.set_main_option("sqlalchemy.url", f"sqlite:///{(tmp_path / 'logging.db').as_posix()}")

        try:
            command.upgrade(config, "head")
        finally:
            root_logger.handlers[:] = previous_handlers
            root_logger.setLevel(previous_level)

        assert existing_logger.disabled is False
