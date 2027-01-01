from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum

import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects import sqlite
from sqlalchemy.engine import Dialect
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Mapped, mapped_column

from tokenplatform.core import AppPaths
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database.base import Base
from tokenplatform.storage.database.types import ExactDecimal, NonNegativeDecimal, StrEnumSet, UtcDateTime


class SampleTimestampEntity(Base):
    __tablename__ = "sample_timestamp_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class SampleExactDecimalEntity(Base):
    __tablename__ = "sample_exact_decimal_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    amount: Mapped[Decimal | None] = mapped_column(ExactDecimal(), nullable=True)


class SampleNonNegativeDecimalEntity(Base):
    __tablename__ = "sample_non_negative_decimal_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    amount: Mapped[Decimal | None] = mapped_column(NonNegativeDecimal(), nullable=True)


class SamplePriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class SampleChannel(StrEnum):
    CHAT = "chat"
    EMAIL = "email"


class SampleEnumSetEntity(Base):
    __tablename__ = "sample_enum_set_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    priorities: Mapped[frozenset[SamplePriority] | None] = mapped_column(StrEnumSet(SamplePriority))
    channels: Mapped[frozenset[SampleChannel] | None] = mapped_column(StrEnumSet(SampleChannel))


class TestUtcDateTime:
    def _sqlite_dialect(self) -> Dialect:
        return sqlite.dialect()

    def test_bind_param_none(self) -> None:
        assert UtcDateTime().process_bind_param(None, self._sqlite_dialect()) is None

    def test_bind_param_naive_datetime_assumes_utc(self) -> None:
        naive = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC).replace(tzinfo=None)
        result = UtcDateTime().process_bind_param(naive, self._sqlite_dialect())
        assert result == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert result is not None
        assert result.tzinfo is UTC

    def test_bind_param_shifted_datetime_converts_to_utc(self) -> None:
        shifted = datetime(2024, 1, 2, 11, 4, 5, tzinfo=timezone(timedelta(hours=8)))
        result = UtcDateTime().process_bind_param(shifted, self._sqlite_dialect())
        assert result == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert result is not None
        assert result.tzinfo is UTC

    def test_result_value_none(self) -> None:
        assert UtcDateTime().process_result_value(None, self._sqlite_dialect()) is None

    def test_result_value_naive_datetime_assumes_utc(self) -> None:
        naive = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC).replace(tzinfo=None)
        result = UtcDateTime().process_result_value(naive, self._sqlite_dialect())
        assert result == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert result is not None
        assert result.tzinfo is UTC

    def test_result_value_shifted_datetime_converts_to_utc(self) -> None:
        shifted = datetime(2024, 1, 2, 11, 4, 5, tzinfo=timezone(timedelta(hours=8)))
        result = UtcDateTime().process_result_value(shifted, self._sqlite_dialect())
        assert result == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert result is not None
        assert result.tzinfo is UTC

    async def test_orm_round_trip(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            naive = datetime(2024, 5, 6, 7, 8, 9, tzinfo=UTC).replace(tzinfo=None)
            shifted = datetime(2024, 5, 6, 7, 8, 9, tzinfo=timezone(timedelta(hours=8)))
            async with manager.session_factory.begin() as session:
                session.add_all(
                    [
                        SampleTimestampEntity(id=1, occurred_at=None),
                        SampleTimestampEntity(id=2, occurred_at=naive),
                        SampleTimestampEntity(id=3, occurred_at=shifted),
                    ]
                )
            async with manager.session_factory() as session:
                none_row = await session.get(SampleTimestampEntity, 1)
                naive_row = await session.get(SampleTimestampEntity, 2)
                shifted_row = await session.get(SampleTimestampEntity, 3)
                assert none_row is not None
                assert naive_row is not None
                assert shifted_row is not None
                assert none_row.occurred_at is None
                assert naive_row.occurred_at == datetime(2024, 5, 6, 7, 8, 9, tzinfo=UTC)
                assert naive_row.occurred_at is not None
                assert naive_row.occurred_at.tzinfo is UTC
                assert shifted_row.occurred_at == datetime(2024, 5, 5, 23, 8, 9, tzinfo=UTC)
                assert shifted_row.occurred_at is not None
                assert shifted_row.occurred_at.tzinfo is UTC


class TestExactDecimal:
    async def test_orm_round_trip(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory.begin() as session:
                session.add_all(
                    [
                        SampleExactDecimalEntity(id=1, amount=None),
                        SampleExactDecimalEntity(id=2, amount=Decimal("12.3400")),
                        SampleExactDecimalEntity(id=3, amount=Decimal("-0.0100")),
                        SampleExactDecimalEntity(id=4, amount=Decimal("1.2345E-20")),
                    ]
                )
            async with manager.session_factory() as session:
                none_row = await session.get(SampleExactDecimalEntity, 1)
                positive_row = await session.get(SampleExactDecimalEntity, 2)
                negative_row = await session.get(SampleExactDecimalEntity, 3)
                scientific_row = await session.get(SampleExactDecimalEntity, 4)
                assert none_row is not None
                assert positive_row is not None
                assert negative_row is not None
                assert scientific_row is not None
                assert none_row.amount is None
                assert positive_row.amount is not None
                assert negative_row.amount is not None
                assert scientific_row.amount is not None
                assert positive_row.amount.as_tuple() == Decimal("12.3400").as_tuple()
                assert negative_row.amount.as_tuple() == Decimal("-0.0100").as_tuple()
                assert scientific_row.amount.as_tuple() == Decimal("1.2345E-20").as_tuple()
            async with manager.engine.connect() as connection:
                result = await connection.execute(
                    text("SELECT id, amount FROM sample_exact_decimal_entities ORDER BY id")
                )
                rows = [tuple(row) for row in result.all()]
            assert rows == [
                (1, None),
                (2, "12.3400"),
                (3, "-0.0100"),
                (4, "1.2345E-20"),
            ]

    @pytest.mark.parametrize(
        "value",
        [Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")],
    )
    async def test_orm_rejects_non_finite_decimal(self, value: Decimal) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory() as session:
                session.add(SampleExactDecimalEntity(id=1, amount=value))
                with pytest.raises(StatementError) as error:
                    await session.flush()
                await session.rollback()
                assert isinstance(error.value.orig, ValueError)


class TestNonNegativeDecimal:
    async def test_orm_round_trip(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory.begin() as session:
                session.add_all(
                    [
                        SampleNonNegativeDecimalEntity(id=1, amount=None),
                        SampleNonNegativeDecimalEntity(id=2, amount=Decimal("0")),
                        SampleNonNegativeDecimalEntity(id=3, amount=Decimal("12.3400")),
                        SampleNonNegativeDecimalEntity(id=4, amount=Decimal("-0.000")),
                    ]
                )
            async with manager.session_factory() as session:
                none_row = await session.get(SampleNonNegativeDecimalEntity, 1)
                zero_row = await session.get(SampleNonNegativeDecimalEntity, 2)
                positive_row = await session.get(SampleNonNegativeDecimalEntity, 3)
                negative_zero_row = await session.get(SampleNonNegativeDecimalEntity, 4)
                assert none_row is not None
                assert zero_row is not None
                assert positive_row is not None
                assert negative_zero_row is not None
                assert none_row.amount is None
                assert zero_row.amount is not None
                assert positive_row.amount is not None
                assert negative_zero_row.amount is not None
                assert zero_row.amount.as_tuple() == Decimal("0").as_tuple()
                assert positive_row.amount.as_tuple() == Decimal("12.3400").as_tuple()
                assert not negative_zero_row.amount.is_signed()
                assert negative_zero_row.amount.as_tuple() == Decimal("0.000").as_tuple()
            async with manager.engine.connect() as connection:
                result = await connection.execute(
                    text("SELECT id, amount FROM sample_non_negative_decimal_entities ORDER BY id")
                )
                rows = [tuple(row) for row in result.all()]
            assert rows == [
                (1, None),
                (2, "0"),
                (3, "12.3400"),
                (4, "0.000"),
            ]

    @pytest.mark.parametrize(
        "value",
        [Decimal("-0.01"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")],
    )
    async def test_orm_rejects_negative_and_non_finite_decimal(self, value: Decimal) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory() as session:
                session.add(SampleNonNegativeDecimalEntity(id=1, amount=value))
                with pytest.raises(StatementError) as error:
                    await session.flush()
                await session.rollback()
                assert isinstance(error.value.orig, ValueError)


class TestStrEnumSet:
    async def test_orm_round_trip(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory.begin() as session:
                session.add_all(
                    [
                        SampleEnumSetEntity(id=1),
                        SampleEnumSetEntity(id=2, priorities=frozenset(), channels=frozenset()),
                        SampleEnumSetEntity(
                            id=3,
                            priorities=frozenset({SamplePriority.CRITICAL, SamplePriority.LOW, SamplePriority.HIGH}),
                            channels=frozenset({SampleChannel.EMAIL}),
                        ),
                    ]
                )
            async with manager.session_factory() as session:
                unset_row = await session.get(SampleEnumSetEntity, 1)
                empty_row = await session.get(SampleEnumSetEntity, 2)
                populated_row = await session.get(SampleEnumSetEntity, 3)
                assert unset_row is not None
                assert empty_row is not None
                assert populated_row is not None
                assert unset_row.priorities is None
                assert unset_row.channels is None
                assert empty_row.priorities == frozenset()
                assert empty_row.channels == frozenset()
                assert populated_row.priorities == frozenset(
                    {SamplePriority.CRITICAL, SamplePriority.LOW, SamplePriority.HIGH}
                )
                assert populated_row.channels == frozenset({SampleChannel.EMAIL})
            async with manager.engine.connect() as connection:
                result = await connection.execute(
                    text("SELECT id, priorities, channels FROM sample_enum_set_entities ORDER BY id")
                )
                rows = [tuple(row) for row in result.all()]
            assert rows == [
                (1, None, None),
                (2, "[]", "[]"),
                (3, '["low","high","critical"]', '["email"]'),
            ]

    @pytest.mark.parametrize(
        "value",
        ["not-json", "{}", '"low"', "123", "[1]", "[null]", '["urgent"]', '["low","low"]'],
    )
    async def test_orm_rejects_corrupted_payload(self, value: str) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
                await connection.execute(
                    text("INSERT INTO sample_enum_set_entities (id, priorities) VALUES (:id, :value)"),
                    {"id": 1, "value": value},
                )
            async with manager.session_factory() as session:
                with pytest.raises(ValueError, match=r"JSON|string|unknown|duplicate|Expecting"):
                    await session.get(SampleEnumSetEntity, 1)

    async def test_distinct_enum_columns_filter_independently(self) -> None:
        priorities = frozenset({SamplePriority.LOW, SamplePriority.HIGH})
        channels = frozenset({SampleChannel.EMAIL})
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory.begin() as session:
                session.add(SampleEnumSetEntity(id=1, priorities=priorities, channels=channels))
            for _ in range(2):
                async with manager.session_factory() as session:
                    stored_priorities = await session.scalar(
                        select(SampleEnumSetEntity.priorities).where(SampleEnumSetEntity.priorities == priorities)
                    )
                    stored_channels = await session.scalar(
                        select(SampleEnumSetEntity.channels).where(SampleEnumSetEntity.channels == channels)
                    )
                assert stored_priorities == priorities
                assert stored_channels == channels
