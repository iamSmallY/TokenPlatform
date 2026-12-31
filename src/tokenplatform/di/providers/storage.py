from __future__ import annotations

from collections.abc import AsyncIterable

from dishka import Scope, provide
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tokenplatform.di.providers.base import ConfiguredProvider
from tokenplatform.storage.database.engine import (
    DatabaseConfig,
    DatabaseManager,
    DatabasePathResolver,
)


class StorageProvider(ConfiguredProvider[DatabaseConfig]):
    @provide
    def provide_database_path_resolver(self) -> DatabasePathResolver:
        return DatabasePathResolver(self._config)

    @provide
    async def provide_database_manager(self, path_resolver: DatabasePathResolver) -> AsyncIterable[DatabaseManager]:
        manager = DatabaseManager(self._config, path_resolver=path_resolver)
        try:
            yield manager
        finally:
            await manager.dispose()

    @provide
    def provide_engine(self, database_manager: DatabaseManager) -> AsyncEngine:
        return database_manager.engine

    @provide
    def provide_session_factory(self, database_manager: DatabaseManager) -> async_sessionmaker[AsyncSession]:
        return database_manager.session_factory

    @provide(scope=Scope.REQUEST)
    async def provide_session(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> AsyncIterable[AsyncSession]:
        async with session_factory() as session:
            yield session
