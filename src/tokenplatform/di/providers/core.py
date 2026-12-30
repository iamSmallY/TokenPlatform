from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from dishka import Scope, provide

from tokenplatform.core.log import LogManager
from tokenplatform.core.log.manager import LogPathResolver
from tokenplatform.di.providers.base import BaseProvider


@dataclass(frozen=True, slots=True)
class LogConfig:
    project_root: Path | None = None
    app_name: str = "TokenPlatform"
    filename: str = "tokenplatform.log"
    level: str = "INFO"
    console: bool = True


class CoreProvider(BaseProvider):
    def __init__(self, config: LogConfig | None = None) -> None:
        super().__init__(scope=Scope.APP)
        self._config = config if config is not None else LogConfig()

    @provide(scope=Scope.APP)
    def provide_log_path_resolver(self) -> LogPathResolver:
        return LogPathResolver(
            project_root=self._config.project_root,
            app_name=self._config.app_name,
            filename=self._config.filename,
        )

    @provide(scope=Scope.APP)
    def provide_log_manager(self, path_resolver: LogPathResolver) -> Iterable[LogManager]:
        manager = LogManager(
            path_resolver=path_resolver,
            level=self._config.level,
            console=self._config.console,
        )
        with manager:
            yield manager
