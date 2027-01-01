from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import ForeignKey, Text, UniqueConstraint, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tokenplatform.provider.enums import AdapterType, EndpointType
from tokenplatform.storage.database.base import Identified, Timestamped

if TYPE_CHECKING:
    from tokenplatform.storage.database.models.provider.model import ProviderEndpointModel
    from tokenplatform.storage.database.models.provider.root import Provider


class ProviderEndpoint(Identified, Timestamped):
    __tablename__ = "provider_endpoints"
    __table_args__ = (
        UniqueConstraint("provider_id", "adapter", name="uq_provider_endpoints_provider_id_adapter"),
        UniqueConstraint("provider_id", "id", name="uq_provider_endpoints_provider_id_id"),
    )
    __mapper_args__: Mapping[str, object] = MappingProxyType(
        {
            "polymorphic_on": "type",
            "polymorphic_abstract": True,
            "passive_deletes": True,
        }
    )

    provider_id: Mapped[UUID] = mapped_column(ForeignKey("providers.id", ondelete="CASCADE"))
    type: Mapped[EndpointType]
    adapter: Mapped[AdapterType]
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())

    provider: Mapped[Provider] = relationship(back_populates="endpoints", lazy="raise")
    model_links: Mapped[list[ProviderEndpointModel]] = relationship(
        back_populates="endpoint",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )


class HttpEndpoint(ProviderEndpoint):
    __tablename__ = "provider_endpoints_http"
    __mapper_args__: Mapping[str, object] = MappingProxyType(
        {
            "polymorphic_identity": EndpointType.HTTP,
            "polymorphic_load": "selectin",
        }
    )

    id: Mapped[UUID] = mapped_column(
        ForeignKey("provider_endpoints.id", ondelete="CASCADE"),
        primary_key=True,
    )
    base_url: Mapped[str] = mapped_column(Text)
