from __future__ import annotations

import logging
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import override

from sqlalchemy import event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import ConnectionPoolEntry

from tokenplatform.core import AppPaths


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    url: str | None = None
    echo: bool = False
    pool_pre_ping: bool = True
    busy_timeout_ms: int = 5000
    filename: str = "tokenplatform.db"


class SqliteEngineConfigurator:
    def __init__(self, busy_timeout_ms: int = 5000) -> None:
        if busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be non-negative")
        self._busy_timeout_ms = busy_timeout_ms

    @staticmethod
    def ensure_directory(url: URL) -> None:
        database = url.database
        if database is None or database in {"", ":memory:"} or database.startswith("file:"):
            return
        Path(database).expanduser().parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, dbapi_connection: DBAPIConnection, connection_record: ConnectionPoolEntry) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


class DatabaseManager(AbstractAsyncContextManager["DatabaseManager"]):
    def __init__(self, config: DatabaseConfig, paths: AppPaths) -> None:
        self._config = config
        if config.url is not None:
            self._url = config.url
        else:
            database_path = paths.data_dir / config.filename
            self._url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
        self._sqlite_configurator = SqliteEngineConfigurator(config.busy_timeout_ms)
        self._engine = self._build_engine()
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self._engine,
            autoflush=False,
            expire_on_commit=False,
        )

    @property
    def url(self) -> str:
        return self._url

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory

    def _build_engine(self) -> AsyncEngine:
        url = make_url(self._url)
        if url.get_backend_name() == "sqlite":
            self._sqlite_configurator.ensure_directory(url)
        if not self._config.echo:
            return self._create_engine(url)
        engine_logger = logging.getLogger("sqlalchemy.engine.Engine")
        echo_handler = logging.NullHandler()
        engine_logger.addHandler(echo_handler)
        try:
            return self._create_engine(url)
        finally:
            engine_logger.removeHandler(echo_handler)
            echo_handler.close()

    def _create_engine(self, url: URL) -> AsyncEngine:
        engine = create_async_engine(
            url,
            echo=self._config.echo,
            pool_pre_ping=self._config.pool_pre_ping,
            hide_parameters=True,
        )
        if engine.dialect.name == "sqlite":
            event.listen(engine.sync_engine, "connect", self._sqlite_configurator)
        return engine

    async def check_connection(self) -> bool:
        try:
            async with self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False
        return True

    @override
    async def __aenter__(self) -> DatabaseManager:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.dispose()

    async def dispose(self) -> None:
        await self._engine.dispose()
