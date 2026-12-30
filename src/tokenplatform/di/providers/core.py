from __future__ import annotations

from collections.abc import Iterable

from dishka import Scope, provide

from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.log.manager import LogPathResolver
from tokenplatform.di.providers.base import BaseProvider


class CoreProvider(BaseProvider):
    def __init__(self, config: LogConfig | None = None) -> None:
        super().__init__(scope=Scope.APP)
        self._config = config if config is not None else LogConfig()

    @provide(scope=Scope.APP)
    def provide_log_path_resolver(self) -> LogPathResolver:
        return LogPathResolver(self._config)

    @provide(scope=Scope.APP)
    def provide_log_manager(self, path_resolver: LogPathResolver) -> Iterable[LogManager]:
        manager = LogManager(self._config, path_resolver=path_resolver)
        with manager:
            yield manager
