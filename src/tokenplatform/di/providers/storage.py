from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from dishka import Scope, provide
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from tokenplatform.di.providers.base import BaseProvider
from tokenplatform.storage.database.engine import DatabaseManager, DatabasePathResolver


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    url: str | None = None
    echo: bool = False
    pool_pre_ping: bool = True
    busy_timeout_ms: int = 5000
    project_root: Path | None = None
    app_name: str = "TokenPlatform"
    filename: str = "tokenplatform.db"


class StorageProvider(BaseProvider):
    def __init__(self, config: DatabaseConfig | None = None) -> None:
        super().__init__(scope=Scope.APP)
        self._config = config if config is not None else DatabaseConfig()

    @provide(scope=Scope.APP)
    def provide_database_path_resolver(self) -> DatabasePathResolver:
        return DatabasePathResolver(
            project_root=self._config.project_root,
            app_name=self._config.app_name,
            filename=self._config.filename,
        )

    @provide(scope=Scope.APP)
    def provide_database_manager(self, path_resolver: DatabasePathResolver) -> Iterable[DatabaseManager]:
        manager = DatabaseManager(
            url=self._config.url,
            echo=self._config.echo,
            pool_pre_ping=self._config.pool_pre_ping,
            busy_timeout_ms=self._config.busy_timeout_ms,
            path_resolver=path_resolver,
        )
        try:
            yield manager
        finally:
            manager.dispose()

    @provide(scope=Scope.APP)
    def provide_engine(self, database_manager: DatabaseManager) -> Engine:
        return database_manager.engine

    @provide(scope=Scope.APP)
    def provide_session_factory(self, database_manager: DatabaseManager) -> sessionmaker[Session]:
        return database_manager.session_factory

    @provide(scope=Scope.REQUEST)
    def provide_session(self, database_manager: DatabaseManager) -> Iterable[Session]:
        session = database_manager.create_session()
        try:
            yield session
        finally:
            session.close()
