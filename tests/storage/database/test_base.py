from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Mapped, mapped_column

from tokenplatform.core import AppPaths
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database.base import NAMING_CONVENTION, Audited, Base
from tokenplatform.storage.database.types import UtcDateTime


class SampleAuditEntity(Audited):
    __tablename__ = "sample_audit_entities"
    name: Mapped[str] = mapped_column()


class SampleAnnotationEntity(Base):
    __tablename__ = "sample_annotation_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime | None] = mapped_column(nullable=True)


class TestBaseMetadata:
    def test_naming_convention_keys(self) -> None:
        assert set(Base.metadata.naming_convention) == {"ix", "uq", "ck", "fk", "pk"}
        assert set(Base.metadata.naming_convention) == set(NAMING_CONVENTION)


class TestTypeAnnotationMap:
    def test_datetime_annotation_uses_utc_datetime(self) -> None:
        assert isinstance(SampleAnnotationEntity.__table__.c.occurred_at.type, UtcDateTime)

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


class TestAudited:
    def test_abstract_and_not_registered_as_table(self) -> None:
        assert Audited.__abstract__ is True
        assert "audited" not in Base.metadata.tables

    def test_id_column_is_first(self) -> None:
        assert next(iter(SampleAuditEntity.__table__.columns.keys())) == "id"
        assert [column.name for column in SampleAuditEntity.__mapper__.primary_key] == ["id"]

    def test_eager_defaults_is_scoped_to_audited_entities(self) -> None:
        assert SampleAuditEntity.__mapper__.eager_defaults is True
        assert SampleAnnotationEntity.__mapper__.eager_defaults == "auto"

    async def test_insert_populates_id_and_timestamps(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            created = SampleAuditEntity(name="sample")
            async with manager.session_factory.begin() as session:
                session.add(created)
            assert created.created_at.tzinfo is UTC
            assert created.updated_at.tzinfo is UTC
            async with manager.session_factory() as session:
                row = await session.get(SampleAuditEntity, created.id)
                assert row is not None
                assert isinstance(row.id, UUID)
                assert row.id.version == 7
                assert row.created_at.tzinfo is UTC
                assert row.updated_at.tzinfo is UTC

    async def test_orm_update_refreshes_updated_at(self) -> None:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            created = SampleAuditEntity(name="before")
            async with manager.session_factory.begin() as session:
                session.add(created)
            entity_id = created.id
            async with manager.session_factory.begin() as session:
                await session.execute(
                    text("UPDATE sample_audit_entities SET updated_at = '2020-01-01 00:00:00' WHERE id = :id"),
                    {"id": entity_id.hex},
                )
            async with manager.session_factory.begin() as session:
                loaded = await session.get(SampleAuditEntity, entity_id)
                assert loaded is not None
                original_created_at = loaded.created_at
                loaded.name = "after"
            assert loaded.updated_at.tzinfo is UTC
            assert loaded.updated_at > datetime(2020, 1, 1, tzinfo=UTC)
            async with manager.session_factory() as session:
                updated = await session.get(SampleAuditEntity, entity_id)
                assert updated is not None
                assert updated.name == "after"
                assert updated.created_at == original_created_at
                assert updated.updated_at > datetime(2020, 1, 1, tzinfo=UTC)
