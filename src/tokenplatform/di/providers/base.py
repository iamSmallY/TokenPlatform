from __future__ import annotations

from typing import override

from dishka import Provider, Scope


class ConfiguredProvider[T](Provider):
    @override
    def __init__(self, config: T) -> None:
        super().__init__(scope=Scope.APP)
        self._config = config
