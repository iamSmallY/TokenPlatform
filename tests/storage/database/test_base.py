from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid7

import pytest
import time_machine
from sqlalchemy import Enum, ForeignKey, text
from sqlalchemy.dialects import sqlite
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Mapped, mapped_column

from tokenplatform.core import AppPaths
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database.base import (
    NAMING_CONVENTION,
    Base,
    Identified,
    Timestamped,
)
from tokenplatform.storage.database.types import UtcDateTime


class SampleCombinedEntity(Identified, Timestamped):
    __tablename__ = "sample_combined_entities"
    name: Mapped[str] = mapped_column()


class SampleIdentifiedEntity(Identified):
    __tablename__ = "sample_identified_entities"
    name: Mapped[str] = mapped_column()


class SampleTimestampedEntity(Timestamped):
    __tablename__ = "sample_timestamped_entities"
    code: Mapped[str] = mapped_column(primary_key=True)


class SampleJoinedParentEntity(Identified, Timestamped):
    __tablename__ = "sample_joined_parent_entities"
    name: Mapped[str] = mapped_column()


class SampleJoinedChildEntity(SampleJoinedParentEntity):
    __tablename__ = "sample_joined_child_entities"
    id: Mapped[UUID] = mapped_column(
        ForeignKey("sample_joined_parent_entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    detail: Mapped[str] = mapped_column()


class SampleAnnotationEntity(Base):
    __tablename__ = "sample_annotation_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime | None] = mapped_column(nullable=True)


class SampleOrderState(StrEnum):
    PENDING = "pending"
    SHIPPED = "shipped"


class SampleDeliveryState(StrEnum):
    PENDING = "queued"
    FAILED = "failed"


class SampleEnumEntity(Base):
    __tablename__ = "sample_enum_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_state: Mapped[SampleOrderState]
    delivery_state: Mapped[SampleDeliveryState | None] = mapped_column(nullable=True)


class SampleDecimalEntity(Base):
    __tablename__ = "sample_decimal_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    amount: Mapped[Decimal | None] = mapped_column(nullable=True)


class TestBaseMetadata:
    def test_naming_convention_keys(self) -> None:
        assert set(Base.metadata.naming_convention) == {"ix", "uq", "ck", "fk", "pk"}
        assert set(Base.metadata.naming_convention) == set(NAMING_CONVENTION)


class TestTypeAnnotationMap:
    def test_datetime_annotation_uses_utc_datetime(self) -> None:
        assert isinstance(SampleAnnotationEntity.__table__.c.occurred_at.type, UtcDateTime)

    def test_enum_annotations_compile_to_varchar_32(self) -> None:
        dialect = sqlite.dialect()
        for column_name, enum_type in (
            ("order_state", SampleOrderState),
            ("delivery_state", SampleDeliveryState),
        ):
            column_type = SampleEnumEntity.__table__.c[column_name].type
            assert isinstance(column_type, Enum)
            assert column_type.enum_class is enum_type
            assert column_type.native_enum is False
            assert column_type.compile(dialect=dialect) == "VARCHAR(32)"

    def test_decimal_annotation_compiles_to_text(self) -> None:
        column_type = SampleDecimalEntity.__table__.c.amount.type
        assert column_type.compile(dialect=sqlite.dialect()) == "TEXT"

    async def test_datetime_round_trip_preserves_utc(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            shifted = datetime(2024, 5, 6, 7, 8, 9, tzinfo=timezone(timedelta(hours=8)))
            async with manager.session_factory.begin() as session:
                session.add(SampleAnnotationEntity(id=1, occurred_at=shifted))
            async with manager.session_factory() as session:
                row = await session.get(SampleAnnotationEntity, 1)
                assert row is not None
                assert row.occurred_at == datetime(2024, 5, 5, 23, 8, 9, tzinfo=UTC)
                assert row.occurred_at.tzinfo is UTC

    async def test_enum_round_trip_preserves_members_and_stores_values(self) -> None:
        expected: dict[int, tuple[SampleOrderState, SampleDeliveryState | None]] = {
            1: (SampleOrderState.PENDING, SampleDeliveryState.PENDING),
            2: (SampleOrderState.SHIPPED, SampleDeliveryState.FAILED),
            3: (SampleOrderState.PENDING, None),
        }
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory.begin() as session:
                session.add_all(
                    [
                        SampleEnumEntity(id=entity_id, order_state=order_state, delivery_state=delivery_state)
                        for entity_id, (order_state, delivery_state) in expected.items()
                    ]
                )
            async with manager.session_factory() as session:
                for entity_id, (order_state, delivery_state) in expected.items():
                    row = await session.get(SampleEnumEntity, entity_id)
                    assert row is not None
                    assert row.order_state is order_state
                    assert row.delivery_state is delivery_state
            async with manager.engine.connect() as connection:
                raw_rows = (
                    await connection.execute(
                        text("SELECT id, order_state, delivery_state FROM sample_enum_entities ORDER BY id")
                    )
                ).all()
            assert [tuple(raw_row) for raw_row in raw_rows] == [
                (1, SampleOrderState.PENDING.value, SampleDeliveryState.PENDING.value),
                (2, SampleOrderState.SHIPPED.value, SampleDeliveryState.FAILED.value),
                (3, SampleOrderState.PENDING.value, None),
            ]

    async def test_decimal_round_trip_preserves_exact_text_and_tuple(self) -> None:
        amounts: tuple[Decimal | None, ...] = (
            Decimal("123456789012345678901234567890.12345678900"),
            Decimal("1.2300"),
            Decimal("1.2345E-20"),
            Decimal("-98765432109876543210.500"),
            Decimal("0"),
            None,
        )
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with manager.session_factory.begin() as session:
                session.add_all(
                    [
                        SampleDecimalEntity(id=entity_id, amount=amount)
                        for entity_id, amount in enumerate(amounts, start=1)
                    ]
                )
            async with manager.session_factory() as session:
                for entity_id, expected_amount in enumerate(amounts, start=1):
                    row = await session.get(SampleDecimalEntity, entity_id)
                    assert row is not None
                    if expected_amount is None:
                        assert row.amount is None
                    else:
                        assert row.amount is not None
                        assert row.amount.as_tuple() == expected_amount.as_tuple()
            async with manager.engine.connect() as connection:
                raw_rows = (
                    await connection.execute(
                        text("SELECT amount, typeof(amount) FROM sample_decimal_entities ORDER BY id")
                    )
                ).all()
            assert len(raw_rows) == len(amounts)
            for raw_row, expected_amount in zip(raw_rows, amounts, strict=True):
                if expected_amount is None:
                    assert raw_row[0] is None
                    assert raw_row[1] == "null"
                else:
                    assert raw_row[0] == str(expected_amount)
                    assert raw_row[1] == "text"

    async def test_decimal_rejects_non_finite_values(self) -> None:
        invalid_amounts = (
            Decimal("NaN"),
            Decimal("sNaN"),
            Decimal("Infinity"),
            Decimal("-Infinity"),
        )
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            for invalid_amount in invalid_amounts:
                with pytest.raises(StatementError) as exc_info:
                    async with manager.session_factory.begin() as session:
                        session.add(SampleDecimalEntity(id=1, amount=invalid_amount))
                assert isinstance(exc_info.value.orig, ValueError)
            async with manager.engine.connect() as connection:
                count = (await connection.execute(text("SELECT COUNT(*) FROM sample_decimal_entities"))).scalar_one()
            assert count == 0


class TestIdentified:
    def test_abstract_and_not_registered_as_table(self) -> None:
        assert Identified.__abstract__ is True
        assert "identified" not in Base.metadata.tables

    def test_identified_only_entity_has_no_timestamps(self) -> None:
        assert set(SampleIdentifiedEntity.__table__.columns.keys()) == {"id", "name"}


class TestTimestamped:
    def test_abstract_and_not_registered_as_table(self) -> None:
        assert Timestamped.__abstract__ is True
        assert "timestamped" not in Base.metadata.tables

    def test_timestamped_only_entity_keeps_custom_primary_key_without_extra_id(self) -> None:
        assert set(SampleTimestampedEntity.__table__.columns.keys()) == {"code", "created_at", "updated_at"}
        assert [column.name for column in SampleTimestampedEntity.__mapper__.primary_key] == ["code"]


class TestIdentifiedTimestamped:
    def test_id_column_is_first(self) -> None:
        assert next(iter(SampleCombinedEntity.__table__.columns.keys())) == "id"
        assert [column.name for column in SampleCombinedEntity.__mapper__.primary_key] == ["id"]

    def test_timestamps_are_required_client_defaults(self) -> None:
        for column_name in ("created_at", "updated_at"):
            column = SampleCombinedEntity.__table__.c[column_name]
            assert column.server_default is None
            assert column.nullable is False

    async def test_raw_insert_requires_timestamps(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            with pytest.raises(IntegrityError):
                async with manager.engine.begin() as connection:
                    await connection.execute(
                        text("INSERT INTO sample_combined_entities (id, name) VALUES (:id, :name)"),
                        {"id": uuid7().hex, "name": "raw"},
                    )

    async def test_insert_populates_id_and_timestamps(self) -> None:
        instant = datetime(2025, 4, 5, 6, 7, 8, 123456, tzinfo=UTC)
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            with time_machine.travel(instant, tick=False):
                created = SampleCombinedEntity(name="sample")
                async with manager.session_factory.begin() as session:
                    session.add(created)
            assert created.created_at == instant
            assert created.updated_at == instant
            assert created.created_at.tzinfo is UTC
            assert created.updated_at.tzinfo is UTC
            async with manager.session_factory() as session:
                row = await session.get(SampleCombinedEntity, created.id)
                assert row is not None
                assert isinstance(row.id, UUID)
                assert row.id.version == 7
                assert row.created_at == instant
                assert row.updated_at == instant
                assert row.created_at.tzinfo is UTC
                assert row.updated_at.tzinfo is UTC

    async def test_orm_update_refreshes_updated_at(self) -> None:
        created_instant = datetime(2025, 4, 5, 6, 7, 8, 123456, tzinfo=UTC)
        updated_instant = datetime(2025, 4, 5, 6, 7, 9, 654321, tzinfo=UTC)
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            with time_machine.travel(created_instant, tick=False):
                created = SampleCombinedEntity(name="before")
                async with manager.session_factory.begin() as session:
                    session.add(created)
            entity_id = created.id
            with time_machine.travel(updated_instant, tick=False):
                async with manager.session_factory.begin() as session:
                    loaded = await session.get(SampleCombinedEntity, entity_id)
                    assert loaded is not None
                    loaded.name = "after"
            assert loaded.created_at == created_instant
            assert loaded.updated_at == updated_instant
            assert loaded.updated_at.tzinfo is UTC
            async with manager.session_factory() as session:
                updated = await session.get(SampleCombinedEntity, entity_id)
                assert updated is not None
                assert updated.name == "after"
                assert updated.created_at == created_instant
                assert updated.updated_at == updated_instant

    async def test_joined_child_update_refreshes_updated_at(self) -> None:
        created_instant = datetime(2025, 4, 5, 6, 7, 8, 123456, tzinfo=UTC)
        updated_instant = datetime(2025, 4, 5, 6, 7, 9, 654321, tzinfo=UTC)
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            with time_machine.travel(created_instant, tick=False):
                created = SampleJoinedChildEntity(name="parent", detail="before")
                async with manager.session_factory.begin() as session:
                    session.add(created)
            entity_id = created.id
            with time_machine.travel(updated_instant, tick=False):
                async with manager.session_factory.begin() as session:
                    loaded = await session.get(SampleJoinedChildEntity, entity_id)
                    assert loaded is not None
                    loaded.detail = "after"
            assert loaded.created_at == created_instant
            assert loaded.updated_at == updated_instant
            assert loaded.updated_at.tzinfo is UTC
            async with manager.session_factory() as session:
                updated = await session.get(SampleJoinedChildEntity, entity_id)
                assert updated is not None
                assert updated.name == "parent"
                assert updated.detail == "after"
                assert updated.created_at == created_instant
                assert updated.updated_at == updated_instant

    async def test_joined_child_update_preserves_explicit_updated_at(self) -> None:
        created_instant = datetime(2025, 4, 5, 6, 7, 8, 123456, tzinfo=UTC)
        explicit_instant = datetime(2025, 4, 5, 6, 7, 7, 654321, tzinfo=UTC)
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            with time_machine.travel(created_instant, tick=False):
                created = SampleJoinedChildEntity(name="parent", detail="before")
                async with manager.session_factory.begin() as session:
                    session.add(created)
            entity_id = created.id
            with time_machine.travel(created_instant, tick=False):
                async with manager.session_factory.begin() as session:
                    loaded = await session.get(SampleJoinedChildEntity, entity_id)
                    assert loaded is not None
                    loaded.detail = "after"
                    loaded.updated_at = explicit_instant
            assert loaded.created_at == created_instant
            assert loaded.updated_at == explicit_instant
            async with manager.session_factory() as session:
                updated = await session.get(SampleJoinedChildEntity, entity_id)
                assert updated is not None
                assert updated.detail == "after"
                assert updated.created_at == created_instant
                assert updated.updated_at == explicit_instant
