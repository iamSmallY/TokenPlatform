from __future__ import annotations

import inspect
import logging
import sys
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, ClassVar, override

from loguru import logger

from tokenplatform.core import AppPaths
from tokenplatform.core.log.context import TraceContext

if TYPE_CHECKING:
    from loguru import Record


@dataclass(frozen=True, slots=True)
class LogConfig:
    filename: str = "tokenplatform.log"
    level: str = "INFO"
    console: bool = True
    third_party_level: str = "INFO"


class InterceptHandler(logging.Handler):
    def __init__(self, level: int = logging.NOTSET) -> None:
        super().__init__(level=level)
        self._logger = logger.bind(_from_stdlib=True)

    @override
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame = inspect.currentframe()
        depth = 0
        while frame is not None and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        self._logger.opt(depth=depth, exception=record.exc_info).log(level, "{}", record.getMessage())


class BridgedRecordFilter:
    def __init__(self, application_level: int) -> None:
        self._application_level = application_level

    def __call__(self, record: Record) -> bool:
        return bool(record["extra"].get("_from_stdlib")) or record["level"].no >= self._application_level


class LogManager(AbstractContextManager["LogManager"]):
    ROTATION: ClassVar[str | int] = "10 MB"
    RETENTION: ClassVar[int] = 10
    LOG_FORMAT: ClassVar[str] = (
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | {extra[trace_id]} | {name}:{function}:{line} | {message}"
    )

    def __init__(self, config: LogConfig, paths: AppPaths) -> None:
        self._config = config
        self._paths = paths
        self._handler: InterceptHandler | None = None
        self._root_level: int = logging.NOTSET

    @property
    def log_path(self) -> Path:
        return self._paths.log_dir / self._config.filename

    def setup(self) -> None:
        self.close()
        application_threshold = logger.level(self._config.level).no
        third_party_threshold = logger.level(self._config.third_party_level).no
        sink_level = min(application_threshold, third_party_threshold)
        sink_filter = (
            BridgedRecordFilter(application_threshold) if application_threshold > third_party_threshold else None
        )
        logger.configure(patcher=TraceContext())
        self._paths.log_dir.mkdir(parents=True, exist_ok=True)
        logger.add(
            self.log_path,
            level=sink_level,
            format=self.LOG_FORMAT,
            filter=sink_filter,
            rotation=self.ROTATION,
            retention=self.RETENTION,
            encoding="utf-8",
            enqueue=True,
            diagnose=False,
        )
        if self._config.console and sys.stderr is not None:
            logger.add(
                sys.stderr,
                level=sink_level,
                format=self.LOG_FORMAT,
                filter=sink_filter,
                enqueue=True,
                diagnose=False,
            )
        root_logger = logging.getLogger()
        self._root_level = root_logger.level
        root_logger.setLevel(third_party_threshold)
        handler = InterceptHandler(level=third_party_threshold)
        root_logger.addHandler(handler)
        self._handler = handler

    def close(self) -> None:
        if self._handler is not None:
            root_logger = logging.getLogger()
            root_logger.removeHandler(self._handler)
            self._handler.close()
            self._handler = None
            root_logger.setLevel(self._root_level)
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
