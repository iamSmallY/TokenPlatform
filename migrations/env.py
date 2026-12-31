from __future__ import annotations

from logging.config import fileConfig
from pathlib import Path

from alembic import context
from alembic.config import Config
from sqlalchemy import MetaData, engine_from_config, event, pool
from sqlalchemy.engine import make_url

from tokenplatform.storage.database.base import Base
from tokenplatform.storage.database.engine import DatabasePathResolver, SqlitePragmaConfigurator


class AlembicMigrationEnvironment:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._target_metadata: MetaData = Base.metadata

    def run(self) -> None:
        config_file_name = self._config.config_file_name
        if config_file_name is not None:
            fileConfig(config_file_name)
        if context.is_offline_mode():
            self.run_migrations_offline()
        else:
            self.run_migrations_online()

    def resolve_url(self) -> str:
        configured_url = self._config.get_main_option("sqlalchemy.url")
        if configured_url:
            return configured_url
        return f"sqlite:///{DatabasePathResolver().db_path.as_posix()}"

    def ensure_sqlite_directory(self, url: str) -> None:
        database = make_url(url).database
        if database is None or database in {"", ":memory:"} or database.startswith("file:"):
            return
        Path(database).expanduser().parent.mkdir(parents=True, exist_ok=True)

    def run_migrations_offline(self) -> None:
        url = self.resolve_url()
        context.configure(
            url=url,
            target_metadata=self._target_metadata,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()

    def run_migrations_online(self) -> None:
        url = self.resolve_url()
        connectable = engine_from_config(
            self._config.get_section(self._config.config_ini_section, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
            url=url,
        )
        if make_url(url).get_backend_name() == "sqlite":
            self.ensure_sqlite_directory(url)
            event.listen(connectable, "connect", SqlitePragmaConfigurator(5000))
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=self._target_metadata,
                render_as_batch=True,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()


AlembicMigrationEnvironment(context.config).run()
