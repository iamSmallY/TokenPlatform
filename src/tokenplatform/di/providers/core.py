from __future__ import annotations

from collections.abc import Iterable

from dishka import provide

from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.log.manager import LogPathResolver
from tokenplatform.di.providers.base import ConfiguredProvider


class CoreProvider(ConfiguredProvider[LogConfig]):
    @provide
    def provide_log_path_resolver(self) -> LogPathResolver:
        return LogPathResolver(self._config)

    @provide
    def provide_log_manager(self, path_resolver: LogPathResolver) -> Iterable[LogManager]:
        manager = LogManager(self._config, path_resolver=path_resolver)
        with manager:
            yield manager
