from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, override

from sqlalchemy import DateTime, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator, TypeEngine


class EnumValues:
    def __call__(self, enum_type: type[StrEnum]) -> list[str]:
        return [member.value for member in enum_type]


class UtcDateTime(TypeDecorator[datetime]):
    impl: TypeEngine[Any] | type[TypeEngine[Any]] = DateTime(timezone=True)
    cache_ok: bool | None = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @override
    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class ExactDecimal(TypeDecorator[Decimal]):
    impl: TypeEngine[Any] | type[TypeEngine[Any]] = Text()
    cache_ok: bool | None = True

    def validate(self, value: object) -> Decimal:
        if not isinstance(value, Decimal):
            raise ValueError(f"{type(self).__name__} requires a Decimal, got {value!r}")
        if not value.is_finite():
            raise ValueError(f"{type(self).__name__} requires a finite Decimal, got {value!r}")
        return value

    @override
    def process_bind_param(self, value: object, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return str(self.validate(value))

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        return Decimal(value)


class NonNegativeDecimal(ExactDecimal):
    cache_ok: bool | None = True

    @override
    def validate(self, value: object) -> Decimal:
        validated = super().validate(value)
        if validated.is_signed():
            if not validated.is_zero():
                raise ValueError(f"{type(self).__name__} requires a non-negative Decimal, got {value!r}")
            return validated.copy_abs()
        return validated


class StrEnumSet[E: StrEnum](TypeDecorator[frozenset[E]]):
    impl: TypeEngine[Any] | type[TypeEngine[Any]] = Text()
    cache_ok: bool | None = True

    def __init__(self, enum_type: type[E]) -> None:
        super().__init__()
        self.enum_type = enum_type

    def validate(self, value: object) -> frozenset[E] | None:
        if value is None:
            return None
        if not isinstance(value, frozenset):
            raise ValueError(f"StrEnumSet requires a frozenset, got {value!r}")
        members: set[E] = set()
        for item in value:
            if not isinstance(item, self.enum_type):
                raise ValueError(f"StrEnumSet requires {self.enum_type.__name__} members, got {item!r}")
            members.add(item)
        return frozenset(members)

    @override
    def process_bind_param(self, value: object, dialect: Dialect) -> str | None:
        validated = self.validate(value)
        if validated is None:
            return None
        ordered = [member.value for member in self.enum_type if member in validated]
        return json.dumps(ordered, separators=(",", ":"))

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> frozenset[E] | None:
        if value is None:
            return None
        decoded = json.loads(value)
        if not isinstance(decoded, list):
            raise ValueError(f"StrEnumSet requires a JSON array, got {value!r}")
        members: set[E] = set()
        for item in decoded:
            if not isinstance(item, str):
                raise ValueError(f"StrEnumSet requires string elements, got {item!r}")
            try:
                member = self.enum_type(item)
            except ValueError as error:
                raise ValueError(f"StrEnumSet received unknown {self.enum_type.__name__} value {item!r}") from error
            if member in members:
                raise ValueError(f"StrEnumSet received duplicate {self.enum_type.__name__} value {item!r}")
            members.add(member)
        return frozenset(members)
