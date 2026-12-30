from __future__ import annotations

from collections.abc import Iterable

from dishka import Scope, provide
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from tokenplatform.di.providers.base import BaseProvider
from tokenplatform.storage.database.engine import (
    DatabaseConfig,
    DatabaseManager,
    DatabasePathResolver,
)


class StorageProvider(BaseProvider):
    def __init__(self, config: DatabaseConfig | None = None) -> None:
        super().__init__(scope=Scope.APP)
        self._config = config if config is not None else DatabaseConfig()

    @provide(scope=Scope.APP)
    def provide_database_path_resolver(self) -> DatabasePathResolver:
        return DatabasePathResolver(self._config)

    @provide(scope=Scope.APP)
    def provide_database_manager(self, path_resolver: DatabasePathResolver) -> Iterable[DatabaseManager]:
        manager = DatabaseManager(self._config, path_resolver=path_resolver)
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
