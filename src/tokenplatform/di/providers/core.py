from __future__ import annotations

from collections.abc import Iterable

from dishka import provide

from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.paths import AppPaths
from tokenplatform.di.providers.base import ConfiguredProvider


class CoreProvider(ConfiguredProvider[LogConfig]):
    @provide
    def provide_log_manager(self, paths: AppPaths) -> Iterable[LogManager]:
        manager = LogManager(self._config, paths=paths)
        with manager:
            yield manager
