from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from tokenplatform.provider.enums import ThinkingLevel
from tokenplatform.storage.database.base import Base, Identified, Timestamped
from tokenplatform.storage.database.types import StrEnumSet

if TYPE_CHECKING:
    from tokenplatform.storage.database.models.provider.endpoint import ProviderEndpoint
    from tokenplatform.storage.database.models.provider.price import ModelPrice
    from tokenplatform.storage.database.models.provider.root import Provider


class ProviderModel(Identified, Timestamped):
    __tablename__ = "provider_models"
    __table_args__ = (
        UniqueConstraint("provider_id", "model_id", name="uq_provider_models_provider_id_model_id"),
        UniqueConstraint("provider_id", "id", name="uq_provider_models_provider_id_id"),
        CheckConstraint("context_window > 0", name="context_window_positive"),
        CheckConstraint("max_input_tokens > 0", name="max_input_tokens_positive"),
        CheckConstraint("max_output_tokens > 0", name="max_output_tokens_positive"),
        CheckConstraint(
            "json_valid(thinking_levels) AND json_type(thinking_levels) = 'array'",
            name="thinking_levels_json_array",
        ),
    )

    THINKING_LEVELS_TYPE: ClassVar[StrEnumSet[ThinkingLevel]] = StrEnumSet(ThinkingLevel)

    provider_id: Mapped[UUID] = mapped_column(ForeignKey("providers.id", ondelete="CASCADE"))
    model_id: Mapped[str] = mapped_column(Text)
    context_window: Mapped[int | None]
    max_input_tokens: Mapped[int | None]
    max_output_tokens: Mapped[int | None]
    thinking_levels: Mapped[frozenset[ThinkingLevel] | None] = mapped_column(THINKING_LEVELS_TYPE)

    provider: Mapped[Provider] = relationship(back_populates="models", lazy="raise")
    endpoint_links: Mapped[list[ProviderEndpointModel]] = relationship(
        back_populates="model",
        foreign_keys="[ProviderEndpointModel.model_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    price: Mapped[ModelPrice | None] = relationship(
        back_populates="provider_model",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    @validates("thinking_levels")
    def _validate_thinking_levels(self, _key: str, value: object) -> frozenset[ThinkingLevel] | None:
        return self.THINKING_LEVELS_TYPE.validate(value)


class ProviderEndpointModel(Base):
    __tablename__ = "provider_endpoint_models"
    __table_args__ = (
        ForeignKeyConstraint(
            ["provider_id", "endpoint_id"],
            ["provider_endpoints.provider_id", "provider_endpoints.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["provider_id", "model_id"],
            ["provider_models.provider_id", "provider_models.id"],
            ondelete="CASCADE",
        ),
        Index("ix_provider_endpoint_models_model_id", "model_id"),
    )

    provider_id: Mapped[UUID]
    endpoint_id: Mapped[UUID] = mapped_column(primary_key=True)
    model_id: Mapped[UUID] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())

    endpoint: Mapped[ProviderEndpoint] = relationship(
        back_populates="model_links",
        lazy="raise",
    )
    model: Mapped[ProviderModel] = relationship(
        back_populates="endpoint_links",
        foreign_keys=[model_id],
        lazy="raise",
    )
