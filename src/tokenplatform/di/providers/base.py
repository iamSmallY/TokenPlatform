from __future__ import annotations

from typing import override

from dishka import Provider, Scope


class BaseProvider(Provider):
    @override
    def __init__(self, scope: Scope | None = Scope.APP) -> None:
        super().__init__(scope=scope)
