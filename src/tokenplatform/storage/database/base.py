from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, ClassVar
from uuid import UUID, uuid7

from sqlalchemy import Enum, MetaData, Uuid, event, inspect
from sqlalchemy.engine import Connection
from sqlalchemy.orm import DeclarativeBase, Mapped, Mapper, mapped_column, object_session
from sqlalchemy.types import TypeEngine

from tokenplatform.storage.database.types import EnumValues, ExactDecimal, UtcDateTime

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class UtcNow:
    def __call__(self) -> datetime:
        return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map: ClassVar[dict[type[Any], TypeEngine[Any] | type[TypeEngine[Any]]]] = {
        datetime: UtcDateTime,
        Decimal: ExactDecimal,
        StrEnum: Enum(StrEnum, native_enum=False, length=32, values_callable=EnumValues()),
    }


class Identified(Base):
    __abstract__ = True
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid7, sort_order=-1)


class Timestamped(Base):
    __abstract__ = True
    created_at: Mapped[datetime] = mapped_column(default=UtcNow())
    updated_at: Mapped[datetime] = mapped_column(default=UtcNow(), onupdate=UtcNow())


class InheritedTimestampRefresher:
    def __call__(self, mapper: Mapper[Any], _connection: Connection, target: Timestamped) -> None:
        if mapper.inherits is None:
            return
        session = object_session(target)
        if session is None or not session.is_modified(target, include_collections=False):
            return
        if inspect(target).attrs.updated_at.history.has_changes():
            return
        target.updated_at = datetime.now(UTC)


event.listen(Timestamped, "before_update", InheritedTimestampRefresher(), propagate=True)
