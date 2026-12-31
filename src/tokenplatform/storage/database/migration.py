from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path
from typing import Any, TextIO

from alembic import command, context
from alembic.config import Config
from sqlalchemy import engine_from_config, event, pool
from sqlalchemy.engine import Connection, Engine, make_url

from tokenplatform.core import AppPaths
from tokenplatform.storage.database.base import Base
from tokenplatform.storage.database.engine import DatabaseConfig, SqliteEngineConfigurator


class DatabaseMigrator:
    @staticmethod
    def script_location() -> str:
        source_root = AppPaths.source_root()
        if source_root is not None:
            migration_directory = source_root / "migrations"
        else:
            bundle_root = getattr(sys, "_MEIPASS", None)
            if not isinstance(bundle_root, str):
                raise RuntimeError("Migration scripts require a source checkout or a frozen application bundle")
            migration_directory = Path(bundle_root) / "migrations"
        resolved = migration_directory.resolve()
        versions = resolved / "versions"
        if not (resolved / "env.py").is_file() or not (versions.is_dir() and any(versions.glob("*.py"))):
            raise FileNotFoundError(f"Migration scripts are missing at {resolved.as_posix()}")
        return resolved.as_posix()

    @classmethod
    def build_config(
        cls,
        *,
        connection: Connection | None = None,
        output_buffer: TextIO | None = None,
    ) -> Config:
        attributes: dict[str, Any] | None = {"connection": connection} if connection is not None else None
        config = Config(attributes=attributes, output_buffer=output_buffer)
        config.set_main_option("script_location", cls.script_location().replace("%", "%%"))
        return config

    def __call__(self, connection: Connection) -> None:
        command.upgrade(self.build_config(connection=connection), "head")


class MigrationEnvironment:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._target_metadata = Base.metadata

    def run(self) -> None:
        if self._config.config_file_name is not None and self.provided_connection() is None:
            fileConfig(self._config.config_file_name, disable_existing_loggers=False)
        if context.is_offline_mode():
            self.run_migrations_offline()
        else:
            self.run_migrations_online()

    def resolve_url(self) -> str:
        configured_url = self._config.get_main_option("sqlalchemy.url")
        if configured_url:
            return configured_url
        return f"sqlite:///{(AppPaths().data_dir / DatabaseConfig().filename).as_posix()}"

    def provided_connection(self) -> Connection | None:
        connection = self._config.attributes.get("connection")
        if isinstance(connection, Connection):
            return connection
        return None

    def create_connectable(self, url: str) -> Engine:
        parsed_url = make_url(url)
        is_sqlite = parsed_url.get_backend_name() == "sqlite"
        if is_sqlite:
            SqliteEngineConfigurator.ensure_directory(parsed_url)
        connectable = engine_from_config(
            self._config.get_section(self._config.config_ini_section, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
            url=parsed_url,
        )
        if is_sqlite:
            event.listen(connectable, "connect", SqliteEngineConfigurator())
        return connectable

    def run_migrations_offline(self) -> None:
        context.configure(
            url=self.resolve_url(),
            target_metadata=self._target_metadata,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()

    def run_migrations_online(self) -> None:
        connection = self.provided_connection()
        if connection is not None:
            self.run_with_connection(connection)
            return
        connectable = self.create_connectable(self.resolve_url())
        try:
            with connectable.connect() as managed_connection:
                self.run_with_connection(managed_connection)
        finally:
            connectable.dispose()

    def run_with_connection(self, connection: Connection) -> None:
        context.configure(
            connection=connection,
            target_metadata=self._target_metadata,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
