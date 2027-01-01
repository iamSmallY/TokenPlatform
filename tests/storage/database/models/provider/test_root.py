from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tokenplatform.core import AppPaths
from tokenplatform.core.security import SecretCipher
from tokenplatform.provider.enums import AdapterType, PriceType, ThinkingLevel
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator
from tokenplatform.storage.database.models import (
    Account,
    CustomPrice,
    HttpEndpoint,
    ModelPrice,
    Provider,
    ProviderEndpoint,
    ProviderEndpointModel,
    ProviderModel,
    ReferencePrice,
)


class TestProviderRoot:
    KEY = b"k" * 32
    API_KEY = "sk-primary"
    PRECISE = Decimal("123456789012345678901234567890.123456789")
    SCIENTIFIC = Decimal("1.23456789012345678901234567890E-27")
    ZERO = Decimal("0.000")
    NEG_ZERO = Decimal("-0.000")
    URL_OPENAI = "https://a.test/v1"
    URL_ANTHROPIC = "https://a.test/anthropic"

    @pytest.fixture
    async def manager(self) -> AsyncIterator[DatabaseManager]:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(DatabaseMigrator())
            yield manager

    @classmethod
    def build_sample(cls, cipher: SecretCipher, name: str = "primary") -> Provider:
        provider = Provider(name=name)
        responses = HttpEndpoint(adapter=AdapterType.OPENAI_RESPONSES, base_url=cls.URL_OPENAI)
        messages = HttpEndpoint(adapter=AdapterType.ANTHROPIC_MESSAGES, base_url=cls.URL_ANTHROPIC)
        account = Account(name="account", max_concurrency=12)
        account.set_api_key(cls.API_KEY, cipher)
        reference = ProviderModel(
            model_id="reference-model",
            context_window=200000,
            max_input_tokens=160000,
            max_output_tokens=32000,
            thinking_levels=frozenset({ThinkingLevel.PERSISTENT, ThinkingLevel.NONE, ThinkingLevel.HIGH}),
        )
        reference.price = ReferencePrice(provider_ref="deepseek", model_ref="deepseek-v4-pro")
        custom = ProviderModel(model_id="custom-model", thinking_levels=frozenset())
        price = CustomPrice(
            input_price=cls.PRECISE,
            output_price=cls.SCIENTIFIC,
            cache_read_price=cls.ZERO,
            cache_write_price=cls.NEG_ZERO,
        )
        custom.price = price
        unpriced = ProviderModel(model_id="unpriced-model")
        provider.endpoints.extend([responses, messages])
        provider.accounts.append(account)
        provider.models.extend([reference, custom, unpriced])
        responses.model_links.extend(
            [
                ProviderEndpointModel(model=reference),
                ProviderEndpointModel(model=custom),
                ProviderEndpointModel(model=unpriced),
            ]
        )
        messages.model_links.extend(
            [
                ProviderEndpointModel(model=reference),
                ProviderEndpointModel(model=unpriced),
            ]
        )
        return provider

    async def test_sample_graph_round_trip(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_sample(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        source_endpoints = {endpoint.adapter: endpoint for endpoint in provider.endpoints}
        async with manager.session_factory() as session:
            loaded = await session.scalar(
                select(Provider)
                .where(Provider.id == provider.id)
                .options(
                    selectinload(Provider.endpoints).selectinload(ProviderEndpoint.provider),
                    selectinload(Provider.accounts).selectinload(Account.provider),
                    selectinload(Provider.models).selectinload(ProviderModel.provider),
                    selectinload(Provider.models)
                    .selectinload(ProviderModel.price)
                    .selectinload(ModelPrice.provider_model),
                )
            )
            assert loaded is not None
            assert loaded.name == "primary"
            assert loaded.enabled is True
            loaded_endpoints = {endpoint.adapter: endpoint for endpoint in loaded.endpoints}
            for adapter, source in source_endpoints.items():
                endpoint = loaded_endpoints[adapter]
                assert isinstance(source, HttpEndpoint)
                assert isinstance(endpoint, HttpEndpoint)
                assert endpoint.provider is loaded
                assert endpoint.enabled is True
                assert endpoint.id == source.id
                assert endpoint.base_url == source.base_url
            (account,) = loaded.accounts
            assert account.provider is loaded
            assert account.id == provider.accounts[0].id
            assert account.enabled is True
            assert account.name == "account"
            assert account.max_concurrency == 12
            assert account.api_key != self.API_KEY
            assert cipher.decrypt(account.api_key, associated_data=str(account.id)) == self.API_KEY
            loaded_models = {model.model_id: model for model in loaded.models}
            reference = loaded_models["reference-model"]
            assert (
                reference.max_output_tokens,
                reference.context_window,
                reference.max_input_tokens,
                reference.thinking_levels,
            ) == (
                32000,
                200000,
                160000,
                frozenset({ThinkingLevel.NONE, ThinkingLevel.HIGH, ThinkingLevel.PERSISTENT}),
            )
            reference_price = reference.price
            assert isinstance(reference_price, ReferencePrice)
            assert reference_price.provider_model is reference
            assert reference_price.type is PriceType.REFERENCE
            assert (reference_price.provider_ref, reference_price.model_ref) == ("deepseek", "deepseek-v4-pro")
            assert loaded_models["custom-model"].thinking_levels == frozenset()
            custom_price = loaded_models["custom-model"].price
            assert isinstance(custom_price, CustomPrice)
            assert custom_price.provider_model is not None
            assert custom_price.input_price.as_tuple() == self.PRECISE.as_tuple()
            assert custom_price.output_price.as_tuple() == self.SCIENTIFIC.as_tuple()
            assert custom_price.cache_read_price.as_tuple() == self.ZERO.as_tuple()
            assert custom_price.cache_write_price.is_zero()
            assert not custom_price.cache_write_price.is_signed()
            unpriced = loaded_models["unpriced-model"]
            assert unpriced.provider is loaded
            assert unpriced.price is None
            assert unpriced.context_window is None
            assert unpriced.thinking_levels is None

    async def test_provider_cascade_delete_isolates_other_provider(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        primary, secondary = self.build_sample(cipher), self.build_sample(cipher, name="secondary")
        async with manager.session_factory.begin() as session:
            session.add_all([primary, secondary])
        async with manager.session_factory.begin() as session:
            provider = await session.scalar(
                select(Provider)
                .where(Provider.id == primary.id)
                .options(
                    selectinload(Provider.endpoints), selectinload(Provider.accounts), selectinload(Provider.models)
                )
            )
            assert provider is not None
            await session.delete(provider)
        async with manager.session_factory() as session:
            assert list(await session.scalars(select(Provider.id))) == [secondary.id]
            assert await session.scalar(select(func.count()).select_from(ProviderEndpoint)) == 2
            assert await session.scalar(select(func.count()).select_from(HttpEndpoint)) == 2
            assert await session.scalar(select(func.count()).select_from(Account)) == 1
            assert await session.scalar(select(func.count()).select_from(ProviderModel)) == 3
            assert await session.scalar(select(func.count()).select_from(ModelPrice)) == 2
            assert await session.scalar(select(func.count()).select_from(ReferencePrice)) == 1
            assert await session.scalar(select(func.count()).select_from(CustomPrice)) == 1
            assert await session.scalar(select(func.count()).select_from(ProviderEndpointModel)) == 5

    async def test_provider_name_is_unique(self, manager: DatabaseManager) -> None:
        provider = Provider(name="primary")
        async with manager.session_factory.begin() as session:
            session.add(provider)
        duplicate = Provider(name="primary")
        async with manager.session_factory() as session:
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()
