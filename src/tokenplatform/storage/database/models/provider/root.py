from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Text, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tokenplatform.storage.database.base import Identified, Timestamped

if TYPE_CHECKING:
    from tokenplatform.storage.database.models.provider.account import Account
    from tokenplatform.storage.database.models.provider.endpoint import ProviderEndpoint
    from tokenplatform.storage.database.models.provider.model import ProviderModel


class Provider(Identified, Timestamped):
    __tablename__ = "providers"

    name: Mapped[str] = mapped_column(Text, unique=True)
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())

    endpoints: Mapped[list[ProviderEndpoint]] = relationship(
        back_populates="provider",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    accounts: Mapped[list[Account]] = relationship(
        back_populates="provider",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
    models: Mapped[list[ProviderModel]] = relationship(
        back_populates="provider",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )
