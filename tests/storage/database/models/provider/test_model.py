from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import time_machine
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tokenplatform.core import AppPaths
from tokenplatform.core.security import SecretCipher
from tokenplatform.provider.enums import AdapterType, ThinkingLevel
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator
from tokenplatform.storage.database.models import (
    Account,
    CustomPrice,
    HttpEndpoint,
    Provider,
    ProviderEndpoint,
    ProviderEndpointModel,
    ProviderModel,
    ReferencePrice,
)


class TestProviderModel:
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

    async def test_thinking_levels_stored_as_canonical_json_text(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_sample(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        async with manager.engine.connect() as connection:
            stored = {
                model_id: await connection.scalar(
                    text("SELECT thinking_levels FROM provider_models WHERE model_id = :model_id"),
                    {"model_id": model_id},
                )
                for model_id in ("reference-model", "custom-model", "unpriced-model")
            }
        assert stored == {
            "reference-model": '["none","high","persistent"]',
            "custom-model": "[]",
            "unpriced-model": None,
        }

    async def test_sample_endpoint_model_links_round_trip(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_sample(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        async with manager.session_factory() as session:
            loaded = await session.scalar(
                select(Provider)
                .where(Provider.id == provider.id)
                .options(
                    selectinload(Provider.endpoints)
                    .selectinload(ProviderEndpoint.model_links)
                    .selectinload(ProviderEndpointModel.model),
                    selectinload(Provider.models)
                    .selectinload(ProviderModel.endpoint_links)
                    .selectinload(ProviderEndpointModel.endpoint),
                )
            )
            assert loaded is not None
            links = {
                (endpoint, link.model.model_id): link for endpoint in loaded.endpoints for link in endpoint.model_links
            }
            assert {(endpoint.adapter, model_id) for endpoint, model_id in links} == {
                (AdapterType.OPENAI_RESPONSES, "reference-model"),
                (AdapterType.OPENAI_RESPONSES, "custom-model"),
                (AdapterType.OPENAI_RESPONSES, "unpriced-model"),
                (AdapterType.ANTHROPIC_MESSAGES, "reference-model"),
                (AdapterType.ANTHROPIC_MESSAGES, "unpriced-model"),
            }
            for (endpoint, _), link in links.items():
                assert link.endpoint is endpoint
                assert link in link.model.endpoint_links
                assert (link.provider_id, link.enabled) == (loaded.id, True)

    async def test_cross_provider_association_and_delete_isolation(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        first, second = self.build_sample(cipher), self.build_sample(cipher, name="secondary")
        async with manager.session_factory.begin() as session:
            session.add_all([first, second])
        endpoints = {endpoint.adapter: endpoint for endpoint in first.endpoints}
        models = {model.model_id: model for model in first.models}
        responses, messages = endpoints[AdapterType.OPENAI_RESPONSES], endpoints[AdapterType.ANTHROPIC_MESSAGES]
        reference, custom = models["reference-model"], models["custom-model"]
        other_model = {model.model_id: model for model in second.models}["reference-model"]
        endpoint_id, model_id = responses.id, other_model.id
        query = (
            select(HttpEndpoint).where(HttpEndpoint.id == endpoint_id).options(selectinload(HttpEndpoint.model_links))
        )
        async with manager.session_factory() as session:
            loaded_endpoint = await session.scalar(query)
            loaded_model = await session.scalar(
                select(ProviderModel)
                .where(ProviderModel.id == model_id)
                .options(selectinload(ProviderModel.endpoint_links))
            )
            assert loaded_endpoint is not None
            assert loaded_model is not None
            loaded_endpoint.model_links.append(ProviderEndpointModel(model=loaded_model))
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()
        insert_statement = insert(ProviderEndpointModel)
        async with manager.engine.connect() as connection:
            for provider_id in (first.id, second.id):
                with pytest.raises(IntegrityError):
                    await connection.execute(
                        insert_statement.values(provider_id=provider_id, endpoint_id=endpoint_id, model_id=model_id)
                    )
                await connection.rollback()
            assert await connection.scalar(select(func.count()).select_from(ProviderEndpointModel)) == 10

        query = (
            select(HttpEndpoint)
            .where(HttpEndpoint.id == messages.id)
            .options(selectinload(HttpEndpoint.model_links).selectinload(ProviderEndpointModel.model))
        )
        async with manager.session_factory.begin() as session:
            endpoint = await session.get(HttpEndpoint, responses.id)
            assert endpoint is not None
            await session.delete(endpoint)
        async with manager.session_factory() as session:
            remaining = await session.scalar(query)
            assert remaining is not None
            assert {link.model.model_id for link in remaining.model_links} == {"reference-model", "unpriced-model"}
            assert await session.get(HttpEndpoint, responses.id) is None
            assert await session.get(ProviderModel, custom.id) is not None
            assert await session.scalar(select(func.count()).select_from(ProviderEndpointModel)) == 7
        async with manager.session_factory.begin() as session:
            model = await session.get(ProviderModel, reference.id)
            assert model is not None
            await session.delete(model)
        async with manager.session_factory() as session:
            remaining = await session.scalar(query)
            assert remaining is not None
            assert {link.model.model_id for link in remaining.model_links} == {"unpriced-model"}
            assert await session.get(ProviderModel, reference.id) is None
            assert await session.scalar(select(func.count()).select_from(ProviderEndpointModel)) == 6

    async def test_disabling_endpoint_model_link_is_isolated_after_reload(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_sample(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        endpoints = {endpoint.adapter: endpoint for endpoint in provider.endpoints}
        models = {model.model_id: model for model in provider.models}
        responses, messages = endpoints[AdapterType.OPENAI_RESPONSES], endpoints[AdapterType.ANTHROPIC_MESSAGES]
        reference, custom, unpriced = models["reference-model"], models["custom-model"], models["unpriced-model"]
        async with manager.session_factory.begin() as session:
            link = await session.get(ProviderEndpointModel, (responses.id, reference.id))
            assert link is not None
            link.enabled = False
        async with manager.session_factory() as session:
            rows = await session.scalars(select(ProviderEndpointModel))
            links = {(link.endpoint_id, link.model_id): link.enabled for link in rows}
        assert links == {
            (responses.id, reference.id): False,
            (responses.id, custom.id): True,
            (responses.id, unpriced.id): True,
            (messages.id, reference.id): True,
            (messages.id, unpriced.id): True,
        }

    async def test_thinking_levels_update_refreshes_updated_at(self, manager: DatabaseManager) -> None:
        created = datetime(2025, 4, 5, 6, 7, 8, tzinfo=UTC)
        updated = datetime(2025, 4, 5, 6, 7, 9, tzinfo=UTC)
        provider = Provider(name="primary")
        model = ProviderModel(
            model_id="thinking-model",
            thinking_levels=frozenset({ThinkingLevel.NONE, ThinkingLevel.HIGH, ThinkingLevel.PERSISTENT}),
        )
        provider.models.append(model)
        with time_machine.travel(created, tick=False):
            async with manager.session_factory.begin() as session:
                session.add(provider)
        model_id = model.id
        with time_machine.travel(updated, tick=False):
            async with manager.session_factory.begin() as session:
                row = await session.get(ProviderModel, model_id)
                assert row is not None
                row.thinking_levels = frozenset({ThinkingLevel.LOW, ThinkingLevel.MAX})
        async with manager.session_factory() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            assert row.thinking_levels == frozenset({ThinkingLevel.LOW, ThinkingLevel.MAX})
            assert row.created_at == created
            assert row.updated_at == updated

    async def test_provider_model_constraints_reject_invalid_writes(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_sample(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        reference = {model.model_id: model for model in provider.models}["reference-model"]
        model_id = reference.id
        checks = (
            ("UPDATE provider_models SET context_window = :value WHERE id = :id", (0, -1)),
            ("UPDATE provider_models SET max_input_tokens = :value WHERE id = :id", (0, -1)),
            ("UPDATE provider_models SET max_output_tokens = :value WHERE id = :id", (0, -1)),
            (
                "UPDATE provider_models SET thinking_levels = :value WHERE id = :id",
                ("not-json", "{}", '"low"', "null", "true"),
            ),
        )
        async with manager.engine.connect() as connection:
            for statement, values in checks:
                for value in values:
                    with pytest.raises(IntegrityError):
                        await connection.execute(text(statement), {"id": model_id.hex, "value": value})
                    await connection.rollback()

    async def test_provider_model_unique_constraint_rejects_duplicate(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_sample(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        duplicate = ProviderModel(provider_id=provider.id, model_id="reference-model")
        async with manager.session_factory() as session:
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()

    async def test_thinking_levels_three_state_transitions(self, manager: DatabaseManager) -> None:
        provider = Provider(name="primary")
        model = ProviderModel(model_id="thinking-transition-model")
        provider.models.append(model)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        model_id = model.id
        async with manager.session_factory() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            assert row.thinking_levels is None
        populated = frozenset({ThinkingLevel.LOW, ThinkingLevel.HIGH})
        async with manager.session_factory.begin() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            row.thinking_levels = populated
        async with manager.session_factory() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            assert row.thinking_levels == populated
        async with manager.session_factory.begin() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            row.thinking_levels = frozenset()
        async with manager.session_factory() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            assert row.thinking_levels == frozenset()
        async with manager.session_factory.begin() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            row.thinking_levels = None
        async with manager.session_factory() as session:
            row = await session.get(ProviderModel, model_id)
            assert row is not None
            assert row.thinking_levels is None
