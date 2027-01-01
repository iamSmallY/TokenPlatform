from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid7

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint, inspect, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tokenplatform.core.security import SecretCipher
from tokenplatform.storage.database.base import Identified, Timestamped

if TYPE_CHECKING:
    from tokenplatform.storage.database.models.provider.root import Provider


class Account(Identified, Timestamped):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("provider_id", "name", name="uq_accounts_provider_id_name"),
        CheckConstraint("max_concurrency >= 0", name="max_concurrency_nonnegative"),
        CheckConstraint("api_key GLOB 'enc:v[0-9]*:?*'", name="api_key_encrypted"),
    )

    provider_id: Mapped[UUID] = mapped_column(ForeignKey("providers.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    api_key: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    max_concurrency: Mapped[int] = mapped_column(default=0, server_default="0")

    provider: Mapped[Provider] = relationship(back_populates="accounts", lazy="raise")

    def set_api_key(self, plaintext: str, cipher: SecretCipher) -> None:
        if not plaintext.strip():
            raise ValueError("API key must not be blank.")
        identity = inspect(self).identity
        identifier: UUID | None = identity[0] if identity is not None else getattr(self, "id", None)
        if identifier is None:
            identifier = uuid7()
            self.id = identifier
        self.api_key = cipher.encrypt(plaintext, associated_data=str(identifier))
