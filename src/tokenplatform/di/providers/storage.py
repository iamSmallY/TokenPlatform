from __future__ import annotations

from collections.abc import AsyncIterable

from dishka import Scope, provide
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tokenplatform.core import AppPaths
from tokenplatform.di.providers.base import ConfiguredProvider
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator


class StorageProvider(ConfiguredProvider[DatabaseConfig]):
    @provide
    async def provide_database_manager(self, paths: AppPaths) -> AsyncIterable[DatabaseManager]:
        async with DatabaseManager(self._config, paths=paths) as manager:
            yield manager

    @provide
    def provide_database_migrator(self) -> DatabaseMigrator:
        return DatabaseMigrator()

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
