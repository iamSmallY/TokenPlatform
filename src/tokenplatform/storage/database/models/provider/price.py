from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from tokenplatform.provider.enums import PriceType
from tokenplatform.storage.database.base import Identified, Timestamped
from tokenplatform.storage.database.types import NonNegativeDecimal

if TYPE_CHECKING:
    from tokenplatform.storage.database.models.provider.model import ProviderModel


class ModelPrice(Identified, Timestamped):
    __tablename__ = "model_prices"
    __mapper_args__: Mapping[str, object] = MappingProxyType(
        {
            "polymorphic_on": "type",
            "polymorphic_abstract": True,
            "passive_deletes": True,
        }
    )

    provider_model_id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_models.id", ondelete="CASCADE"),
        unique=True,
    )
    type: Mapped[PriceType]

    provider_model: Mapped[ProviderModel] = relationship(back_populates="price", lazy="raise")


class ReferencePrice(ModelPrice):
    __tablename__ = "model_prices_reference"
    __mapper_args__: Mapping[str, object] = MappingProxyType(
        {
            "polymorphic_identity": PriceType.REFERENCE,
            "polymorphic_load": "selectin",
        }
    )

    id: Mapped[UUID] = mapped_column(
        ForeignKey("model_prices.id", ondelete="CASCADE"),
        primary_key=True,
    )
    provider_ref: Mapped[str] = mapped_column(Text)
    model_ref: Mapped[str] = mapped_column(Text)


class CustomPrice(ModelPrice):
    __tablename__ = "model_prices_custom"
    __table_args__ = tuple(
        CheckConstraint(
            f"json_valid({field}) AND substr({field}, 1, 1) GLOB '[0-9]'",
            name=f"{field}_nonnegative",
        )
        for field in ("input_price", "output_price", "cache_read_price", "cache_write_price")
    )
    __mapper_args__: Mapping[str, object] = MappingProxyType(
        {
            "polymorphic_identity": PriceType.CUSTOM,
            "polymorphic_load": "selectin",
        }
    )

    PRICE_TYPE: ClassVar[NonNegativeDecimal] = NonNegativeDecimal()

    id: Mapped[UUID] = mapped_column(
        ForeignKey("model_prices.id", ondelete="CASCADE"),
        primary_key=True,
    )
    input_price: Mapped[Decimal] = mapped_column(PRICE_TYPE)
    output_price: Mapped[Decimal] = mapped_column(PRICE_TYPE)
    cache_read_price: Mapped[Decimal] = mapped_column(PRICE_TYPE)
    cache_write_price: Mapped[Decimal] = mapped_column(PRICE_TYPE)

    @validates("input_price", "output_price", "cache_read_price", "cache_write_price")
    def _validate_price(self, _key: str, value: object) -> Decimal:
        return self.PRICE_TYPE.validate(value)
