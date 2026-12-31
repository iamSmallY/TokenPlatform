from __future__ import annotations

import sys
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import ClassVar, override

from loguru import logger

from tokenplatform.core.log.context import TraceContext
from tokenplatform.core.paths import AppPaths


@dataclass(frozen=True, slots=True)
class LogConfig:
    filename: str = "tokenplatform.log"
    level: str = "INFO"
    console: bool = True


class LogManager(AbstractContextManager["LogManager"]):
    ROTATION: ClassVar[str | int] = "10 MB"
    RETENTION: ClassVar[int] = 10
    LOG_FORMAT: ClassVar[str] = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | {extra[trace_id]} | {name}:{function}:{line} | {message}"
    )

    def __init__(self, config: LogConfig, paths: AppPaths) -> None:
        self._config = config
        self._paths = paths

    @property
    def log_path(self) -> Path:
        return self._paths.log_dir / self._config.filename

    def setup(self) -> None:
        self.close()
        logger.configure(patcher=TraceContext())
        self._paths.log_dir.mkdir(parents=True, exist_ok=True)
        logger.add(
            self.log_path,
            level=self._config.level,
            format=self.LOG_FORMAT,
            rotation=self.ROTATION,
            retention=self.RETENTION,
            encoding="utf-8",
            diagnose=False,
        )
        if self._config.console and sys.stderr is not None:
            logger.add(
                sys.stderr,
                level=self._config.level,
                format=self.LOG_FORMAT,
                diagnose=False,
            )

    def close(self) -> None:
        logger.remove()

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
