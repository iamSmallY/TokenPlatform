from __future__ import annotations

from dataclasses import dataclass

from dishka import Scope, make_async_container, provide

from tokenplatform.di.providers.base import ConfiguredProvider


@dataclass(frozen=True, slots=True)
class SampleConfig:
    prefix: str
    suffix: str


@dataclass(frozen=True, slots=True)
class DerivedValue:
    text: str


class SampleProvider(ConfiguredProvider[SampleConfig]):
    @provide
    def provide_derived_value(self) -> DerivedValue:
        return DerivedValue(text=f"{self._config.prefix}-{self._config.suffix}")


class TestConfiguredProvider:
    def test_initializes_with_app_scope_and_stores_config(self) -> None:
        config = SampleConfig(prefix="alpha", suffix="omega")
        provider = SampleProvider(config)
        assert provider.scope == Scope.APP
        assert provider._config is config

    async def test_derived_value_resolves_as_app_singleton(self) -> None:
        config = SampleConfig(prefix="alpha", suffix="omega")
        container = make_async_container(SampleProvider(config))
        try:
            first = await container.get(DerivedValue)
            second = await container.get(DerivedValue)
            assert first is second
            assert first == DerivedValue(text="alpha-omega")
            async with container() as request_scope:
                scoped = await request_scope.get(DerivedValue)
                assert scoped is first
        finally:
            await container.close()
