from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import time_machine
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tokenplatform.core import AppPaths
from tokenplatform.provider.enums import AdapterType, EndpointType
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator
from tokenplatform.storage.database.models import (
    HttpEndpoint,
    Provider,
    ProviderEndpoint,
    ProviderEndpointModel,
    ProviderModel,
)


class TestEndpoint:
    URL_OPENAI = "https://a.test/v1"

    @pytest.fixture
    async def manager(self) -> AsyncIterator[DatabaseManager]:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(DatabaseMigrator())
            yield manager

    async def test_endpoint_jti_polymorphic_round_trip(self, manager: DatabaseManager) -> None:
        provider = Provider(name="primary")
        endpoint = HttpEndpoint(adapter=AdapterType.OPENAI_RESPONSES, base_url=self.URL_OPENAI)
        provider.endpoints.append(endpoint)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        async with manager.session_factory() as session:
            loaded = await session.scalar(
                select(Provider)
                .where(Provider.id == provider.id)
                .options(selectinload(Provider.endpoints).selectinload(ProviderEndpoint.provider))
            )
            assert loaded is not None
            (loaded_endpoint,) = loaded.endpoints
            assert isinstance(loaded_endpoint, HttpEndpoint)
            assert loaded_endpoint.provider is loaded
            assert loaded_endpoint.type is EndpointType.HTTP
            assert loaded_endpoint.adapter is AdapterType.OPENAI_RESPONSES
            assert loaded_endpoint.enabled is True
            assert loaded_endpoint.id == endpoint.id
            assert loaded_endpoint.base_url == self.URL_OPENAI
            loaded_base = await session.scalar(select(ProviderEndpoint).where(ProviderEndpoint.id == endpoint.id))
            assert isinstance(loaded_base, HttpEndpoint)
            assert loaded_base.id == endpoint.id

    async def test_endpoint_toggle_preserves_link_enabled_state_after_reload(self, manager: DatabaseManager) -> None:
        provider = Provider(name="primary")
        endpoint = HttpEndpoint(adapter=AdapterType.OPENAI_RESPONSES, base_url=self.URL_OPENAI)
        default_model = ProviderModel(model_id="default-link-model")
        disabled_model = ProviderModel(model_id="disabled-link-model")
        provider.endpoints.append(endpoint)
        provider.models.extend([default_model, disabled_model])
        endpoint.model_links.append(ProviderEndpointModel(model=default_model))
        endpoint.model_links.append(ProviderEndpointModel(model=disabled_model, enabled=False))
        async with manager.session_factory.begin() as session:
            session.add(provider)
        query = (
            select(HttpEndpoint).where(HttpEndpoint.id == endpoint.id).options(selectinload(HttpEndpoint.model_links))
        )
        expected = {default_model.id: True, disabled_model.id: False}
        async with manager.session_factory() as session:
            loaded = await session.scalar(query)
            assert loaded is not None
            assert loaded.enabled is True
            assert {link.model_id: link.enabled for link in loaded.model_links} == expected
        for enabled in (False, True):
            async with manager.session_factory.begin() as session:
                row = await session.get(HttpEndpoint, endpoint.id)
                assert row is not None
                row.enabled = enabled
            async with manager.session_factory() as session:
                loaded = await session.scalar(query)
                assert loaded is not None
                assert loaded.enabled is enabled
                assert {link.model_id: link.enabled for link in loaded.model_links} == expected

    async def test_jti_child_updates_refresh_parent_updated_at(self, manager: DatabaseManager) -> None:
        created = datetime(2025, 4, 5, 6, 7, 8, tzinfo=UTC)
        updated = datetime(2025, 4, 5, 6, 7, 9, tzinfo=UTC)
        provider = Provider(name="primary")
        endpoint = HttpEndpoint(adapter=AdapterType.OPENAI_RESPONSES, base_url=self.URL_OPENAI)
        provider.endpoints.append(endpoint)
        with time_machine.travel(created, tick=False):
            async with manager.session_factory.begin() as session:
                session.add(provider)
        with time_machine.travel(updated, tick=False):
            async with manager.session_factory.begin() as session:
                endpoint_row = await session.get(HttpEndpoint, endpoint.id)
                assert endpoint_row is not None
                endpoint_row.base_url = "https://a.test/updated"
        async with manager.session_factory() as session:
            endpoint_row = await session.get(HttpEndpoint, endpoint.id)
            assert endpoint_row is not None
            assert endpoint_row.base_url == "https://a.test/updated"
            assert endpoint_row.created_at == created
            assert endpoint_row.updated_at == updated

    async def test_endpoint_adapter_is_unique_per_provider(self, manager: DatabaseManager) -> None:
        provider = Provider(name="primary")
        endpoint = HttpEndpoint(adapter=AdapterType.OPENAI_RESPONSES, base_url=self.URL_OPENAI)
        provider.endpoints.append(endpoint)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        duplicate = HttpEndpoint(
            provider_id=provider.id,
            adapter=AdapterType.OPENAI_RESPONSES,
            base_url="https://b.test/v1",
        )
        async with manager.session_factory() as session:
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()
