from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from tokenplatform.core import AppPaths
from tokenplatform.core.security import SecretCipher
from tokenplatform.storage.database import DatabaseConfig, DatabaseManager, DatabaseMigrator
from tokenplatform.storage.database.models import Account, Provider


class TestAccount:
    KEY = b"k" * 32
    API_KEY = "sk-primary"

    @pytest.fixture
    async def manager(self) -> AsyncIterator[DatabaseManager]:
        async with DatabaseManager(DatabaseConfig(url="sqlite+aiosqlite:///:memory:"), AppPaths()) as manager:
            async with manager.engine.begin() as connection:
                await connection.run_sync(DatabaseMigrator())
            yield manager

    @classmethod
    def build_provider(cls, cipher: SecretCipher, name: str = "primary") -> Provider:
        provider = Provider(name=name)
        account = Account(name="account", max_concurrency=12)
        account.set_api_key(cls.API_KEY, cipher)
        provider.accounts.append(account)
        return provider

    async def test_account_persistence_round_trip(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_provider(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        async with manager.session_factory() as session:
            loaded = await session.scalar(
                select(Provider)
                .where(Provider.id == provider.id)
                .options(selectinload(Provider.accounts).selectinload(Account.provider))
            )
            assert loaded is not None
            (account,) = loaded.accounts
            assert account.provider is loaded
            assert account.id == provider.accounts[0].id
            assert account.enabled is True
            assert account.name == "account"
            assert account.max_concurrency == 12
            assert account.api_key != self.API_KEY
            assert cipher.decrypt(account.api_key, associated_data=str(account.id)) == self.API_KEY

    async def test_account_key_reset_after_expire_and_rejects_blank(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_provider(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        account_id = provider.accounts[0].id
        async with manager.session_factory.begin() as session:
            account = await session.get(Account, account_id)
            assert account is not None
            session.expire(account)
            account.set_api_key("sk-rotated", cipher)
            await session.flush()
            await session.refresh(account)
            assert account.id == account_id
            assert cipher.decrypt(account.api_key, associated_data=str(account_id)) == "sk-rotated"
            with pytest.raises(ValueError, match="could not be decrypted"):
                cipher.decrypt(account.api_key, associated_data="different-account-id")
        blank = Account(name="blank")
        blank.set_api_key("sk-existing", cipher)
        existing_id, existing_key = blank.id, blank.api_key
        for plaintext in ("", "   ", "\t\n"):
            with pytest.raises(ValueError, match="must not be blank"):
                blank.set_api_key(plaintext, cipher)
        assert blank.id == existing_id
        assert blank.api_key == existing_key

    async def test_account_constraints_and_unique_name(self, manager: DatabaseManager) -> None:
        cipher = SecretCipher(self.KEY)
        provider = self.build_provider(cipher)
        async with manager.session_factory.begin() as session:
            session.add(provider)
        account_id = provider.accounts[0].id
        checks: tuple[tuple[str, UUID, tuple[object, ...]], ...] = (
            ("UPDATE accounts SET max_concurrency = :value WHERE id = :id", account_id, (-1,)),
            ("UPDATE accounts SET api_key = :value WHERE id = :id", account_id, ("plain-key",)),
        )
        async with manager.engine.connect() as connection:
            for statement, entity_id, values in checks:
                for value in values:
                    with pytest.raises(IntegrityError):
                        await connection.execute(text(statement), {"id": entity_id.hex, "value": value})
                    await connection.rollback()
        duplicate_account = Account(provider_id=provider.id, name="account")
        duplicate_account.set_api_key("sk-duplicate", cipher)
        async with manager.session_factory() as session:
            session.add(duplicate_account)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()
