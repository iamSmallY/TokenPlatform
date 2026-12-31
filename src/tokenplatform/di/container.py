from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from dishka import AsyncContainer, Provider, make_async_container
from dishka.integrations.fastapi import FastapiProvider, setup_dishka
from fastapi import FastAPI

from tokenplatform.core.log import LogConfig
from tokenplatform.core.paths import AppPaths
from tokenplatform.di.providers.core import CoreProvider
from tokenplatform.di.providers.storage import StorageProvider
from tokenplatform.storage.database import DatabaseConfig


@dataclass(frozen=True, slots=True)
class ContainerConfig:
    log: LogConfig = field(default_factory=LogConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    paths: AppPaths = field(default_factory=AppPaths)


class ContainerFactory:
    def __init__(self, config: ContainerConfig | None = None, extra_providers: Sequence[Provider] = ()) -> None:
        self._config = config if config is not None else ContainerConfig()
        self._extra_providers = tuple(extra_providers)

    @property
    def config(self) -> ContainerConfig:
        return self._config

    def build_providers(self, *, include_fastapi: bool = False) -> tuple[Provider, ...]:
        providers: list[Provider] = [
            CoreProvider(self._config.log),
            StorageProvider(self._config.database),
        ]
        if include_fastapi:
            providers.append(FastapiProvider())
        providers.extend(self._extra_providers)
        return tuple(providers)

    def create_async_container(self, *, include_fastapi: bool = False) -> AsyncContainer:
        return make_async_container(
            *self.build_providers(include_fastapi=include_fastapi),
            context={AppPaths: self._config.paths},
        )

    def setup_fastapi(self, app: FastAPI) -> AsyncContainer:
        container = self.create_async_container(include_fastapi=True)
        setup_dishka(container, app)
        return container
