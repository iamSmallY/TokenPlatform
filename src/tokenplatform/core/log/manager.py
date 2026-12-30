from __future__ import annotations

import sys
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import ClassVar, override

from loguru import logger
from platformdirs import user_log_dir

from tokenplatform.core.log.context import TraceContext


@dataclass(frozen=True, slots=True)
class LogConfig:
    project_root: Path | None = None
    app_name: str = "TokenPlatform"
    filename: str = "tokenplatform.log"
    level: str = "INFO"
    console: bool = True


class LogPathResolver:
    def __init__(self, config: LogConfig | None = None) -> None:
        resolved = config if config is not None else LogConfig()
        self._project_root = (
            resolved.project_root if resolved.project_root is not None else Path(__file__).resolve().parents[4]
        )
        self._app_name = resolved.app_name
        self._filename = resolved.filename

    @property
    def is_packaged(self) -> bool:
        return bool(getattr(sys, "frozen", False))

    @property
    def log_dir(self) -> Path:
        if self.is_packaged:
            return Path(user_log_dir(self._app_name, appauthor=False))
        return self._project_root / "logs"

    @property
    def log_path(self) -> Path:
        return self.log_dir / self._filename


class LogManager(AbstractContextManager["LogManager"]):
    ROTATION: ClassVar[str | int] = "10 MB"
    RETENTION: ClassVar[int] = 10
    LOG_FORMAT: ClassVar[str] = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | {extra[trace_id]} | {name}:{function}:{line} | {message}"
    )

    def __init__(
        self,
        config: LogConfig | None = None,
        path_resolver: LogPathResolver | None = None,
    ) -> None:
        resolved = config if config is not None else LogConfig()
        self._config = resolved
        self._path_resolver = path_resolver if path_resolver is not None else LogPathResolver(resolved)
        self._sink_ids: list[int] = []

    @property
    def path_resolver(self) -> LogPathResolver:
        return self._path_resolver

    @property
    def log_path(self) -> Path:
        return self._path_resolver.log_path

    def setup(self) -> None:
        self.close()
        logger.remove()
        self._path_resolver.log_dir.mkdir(parents=True, exist_ok=True)
        logger.configure(extra={"trace_id": TraceContext.DEFAULT_TRACE_ID})
        file_sink_id = logger.add(
            self.log_path,
            level=self._config.level,
            format=self.LOG_FORMAT,
            rotation=self.ROTATION,
            retention=self.RETENTION,
            encoding="utf-8",
        )
        self._sink_ids.append(file_sink_id)
        if self._config.console:
            console_sink_id = logger.add(sys.stderr, level=self._config.level, format=self.LOG_FORMAT)
            self._sink_ids.append(console_sink_id)

    def close(self) -> None:
        for sink_id in self._sink_ids:
            with suppress(ValueError):
                logger.remove(sink_id)
        self._sink_ids.clear()

    @override
    def __enter__(self) -> LogManager:
        self.setup()
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()
