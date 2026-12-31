from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy.dialects import sqlite
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column

from tokenplatform.core.paths import AppPaths
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager
from tokenplatform.storage.database.base import Base
from tokenplatform.storage.database.types import UtcDateTime


class SampleTimestampEntity(Base):
    __tablename__ = "sample_timestamp_entities"
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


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
        manager = DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths())
        try:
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
        finally:
            await manager.dispose()
