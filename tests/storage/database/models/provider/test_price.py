from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import time_machine
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tokenplatform.core import AppPaths
from tokenplatform.provider.enums import PriceType
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator
from tokenplatform.storage.database.models import (
    CustomPrice,
    ModelPrice,
    Provider,
    ProviderModel,
    ReferencePrice,
)


class TestPrice:
    PRECISE = Decimal("123456789012345678901234567890.123456789")
    SCIENTIFIC = Decimal("1.23456789012345678901234567890E-27")
    ZERO = Decimal("0.000")
    NEG_ZERO = Decimal("-0.000")

    @pytest.fixture
    async def manager(self) -> AsyncIterator[DatabaseManager]:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(DatabaseMigrator())
            yield manager

    @classmethod
    def build_sample(cls) -> Provider:
        provider = Provider(name="primary")
        reference = ProviderModel(model_id="reference-model")
        reference.price = ReferencePrice(provider_ref="deepseek", model_ref="deepseek-v4-pro")
        custom = ProviderModel(model_id="custom-model")
        custom.price = CustomPrice(
            input_price=cls.PRECISE,
            output_price=cls.SCIENTIFIC,
            cache_read_price=cls.ZERO,
            cache_write_price=cls.NEG_ZERO,
        )
        unpriced = ProviderModel(model_id="unpriced-model")
        provider.models.extend([reference, custom, unpriced])
        return provider

    async def test_price_jti_polymorphic_round_trip(self, manager: DatabaseManager) -> None:
        provider = self.build_sample()
        async with manager.session_factory.begin() as session:
            session.add(provider)
        async with manager.session_factory() as session:
            loaded = await session.scalar(
                select(Provider)
                .where(Provider.id == provider.id)
                .options(
                    selectinload(Provider.models)
                    .selectinload(ProviderModel.price)
                    .selectinload(ModelPrice.provider_model)
                )
            )
            assert loaded is not None
            loaded_models = {model.model_id: model for model in loaded.models}
            reference = loaded_models["reference-model"]
            reference_price = reference.price
            assert isinstance(reference_price, ReferencePrice)
            assert reference_price.provider_model is reference
            assert reference_price.type is PriceType.REFERENCE
            assert (reference_price.provider_ref, reference_price.model_ref) == ("deepseek", "deepseek-v4-pro")
            custom_price = loaded_models["custom-model"].price
            assert isinstance(custom_price, CustomPrice)
            assert custom_price.provider_model is not None
            assert custom_price.type is PriceType.CUSTOM
            assert custom_price.input_price.as_tuple() == self.PRECISE.as_tuple()
            assert custom_price.output_price.as_tuple() == self.SCIENTIFIC.as_tuple()
            assert custom_price.cache_read_price.as_tuple() == self.ZERO.as_tuple()
            assert custom_price.cache_write_price.is_zero()
            assert not custom_price.cache_write_price.is_signed()
            assert loaded_models["unpriced-model"].price is None
        async with manager.session_factory() as session:
            prices = list(await session.scalars(select(ModelPrice)))
            by_type = {price.type: price for price in prices}
            assert set(by_type) == {PriceType.REFERENCE, PriceType.CUSTOM}
            assert isinstance(by_type[PriceType.REFERENCE], ReferencePrice)
            assert isinstance(by_type[PriceType.CUSTOM], CustomPrice)

    async def test_jti_child_updates_refresh_parent_updated_at(self, manager: DatabaseManager) -> None:
        created = datetime(2025, 4, 5, 6, 7, 8, tzinfo=UTC)
        updated = datetime(2025, 4, 5, 6, 7, 9, tzinfo=UTC)
        provider = self.build_sample()
        with time_machine.travel(created, tick=False):
            async with manager.session_factory.begin() as session:
                session.add(provider)
        reference_price = {model.model_id: model for model in provider.models}["reference-model"].price
        assert isinstance(reference_price, ReferencePrice)
        with time_machine.travel(updated, tick=False):
            async with manager.session_factory.begin() as session:
                price_row = await session.get(ReferencePrice, reference_price.id)
                assert price_row is not None
                price_row.model_ref = "updated-ref"
        async with manager.session_factory() as session:
            price_row = await session.get(ReferencePrice, reference_price.id)
            assert price_row is not None
            assert price_row.model_ref == "updated-ref"
            assert price_row.created_at == created
            assert price_row.updated_at == updated

    @pytest.mark.parametrize("column_name", ["input_price", "output_price", "cache_read_price", "cache_write_price"])
    def test_custom_price_orm_rejects_negative_and_non_finite(self, column_name: str) -> None:
        zero = Decimal("0")
        price = CustomPrice(input_price=zero, output_price=zero, cache_read_price=zero, cache_write_price=zero)
        for invalid in (Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with pytest.raises(ValueError, match=r"non-negative|finite"):
                setattr(price, column_name, invalid)
            assert getattr(price, column_name) == zero

    async def test_custom_price_constraints_reject_invalid_writes(self, manager: DatabaseManager) -> None:
        provider = self.build_sample()
        async with manager.session_factory.begin() as session:
            session.add(provider)
        custom_price = {model.model_id: model for model in provider.models}["custom-model"].price
        assert isinstance(custom_price, CustomPrice)
        custom_id = custom_price.id
        checks = (
            ("UPDATE model_prices_custom SET input_price = :value WHERE id = :id", (None, "-0.01")),
            ("UPDATE model_prices_custom SET output_price = :value WHERE id = :id", (None, "-0.01")),
            ("UPDATE model_prices_custom SET cache_read_price = :value WHERE id = :id", (None, "-0.01")),
            ("UPDATE model_prices_custom SET cache_write_price = :value WHERE id = :id", (None, "-0.01")),
        )
        async with manager.engine.connect() as connection:
            for statement, values in checks:
                for value in values:
                    with pytest.raises(IntegrityError):
                        await connection.execute(text(statement), {"id": custom_id.hex, "value": value})
                    await connection.rollback()

    async def test_provider_model_price_is_unique(self, manager: DatabaseManager) -> None:
        provider = self.build_sample()
        async with manager.session_factory.begin() as session:
            session.add(provider)
        reference = {model.model_id: model for model in provider.models}["reference-model"]
        duplicate = ReferencePrice(
            provider_model_id=reference.id,
            provider_ref="deepseek",
            model_ref="duplicate",
        )
        async with manager.session_factory() as session:
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()
