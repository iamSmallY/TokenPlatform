from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir
from sqlalchemy import event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import ConnectionPoolEntry


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    url: str | None = None
    echo: bool = False
    pool_pre_ping: bool = True
    busy_timeout_ms: int = 5000
    project_root: Path | None = None
    app_name: str = "TokenPlatform"
    filename: str = "tokenplatform.db"


class DatabasePathResolver:
    def __init__(self, config: DatabaseConfig | None = None) -> None:
        resolved = config if config is not None else DatabaseConfig()
        self._project_root = (
            resolved.project_root if resolved.project_root is not None else Path(__file__).resolve().parents[4]
        )
        self._app_name = resolved.app_name
        self._filename = resolved.filename

    @property
    def is_packaged(self) -> bool:
        return bool(getattr(sys, "frozen", False))

    @property
    def db_path(self) -> Path:
        if self.is_packaged:
            return Path(user_data_dir(self._app_name, appauthor=False)) / self._filename
        return self._project_root / "data" / self._filename

    @property
    def url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_path.as_posix()}"


class SqlitePragmaConfigurator:
    def __init__(self, busy_timeout_ms: int = 5000) -> None:
        if busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be non-negative")
        self._busy_timeout_ms = busy_timeout_ms

    def __call__(self, dbapi_connection: DBAPIConnection, connection_record: ConnectionPoolEntry) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
        finally:
            cursor.close()


class DatabaseManager:
    def __init__(
        self,
        config: DatabaseConfig | None = None,
        path_resolver: DatabasePathResolver | None = None,
    ) -> None:
        resolved = config if config is not None else DatabaseConfig()
        self._config = resolved
        if resolved.url is not None:
            self._url = resolved.url
        else:
            resolver = path_resolver if path_resolver is not None else DatabasePathResolver(resolved)
            self._url = resolver.url
        self._pragma_configurator = SqlitePragmaConfigurator(resolved.busy_timeout_ms)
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
            self._ensure_sqlite_directory(url)
        engine = create_async_engine(
            url,
            echo=self._config.echo,
            pool_pre_ping=self._config.pool_pre_ping,
        )
        if engine.dialect.name == "sqlite":
            event.listen(engine.sync_engine, "connect", self._pragma_configurator)
        return engine

    @staticmethod
    def _ensure_sqlite_directory(url: URL) -> None:
        database = url.database
        if database is None or database in {"", ":memory:"} or database.startswith("file:"):
            return
        Path(database).expanduser().parent.mkdir(parents=True, exist_ok=True)

    async def check_connection(self) -> bool:
        try:
            async with self._engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False
        return True

    async def dispose(self) -> None:
        await self._engine.dispose()
