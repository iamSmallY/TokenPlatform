from __future__ import annotations

import base64
import binascii
from functools import cached_property
from typing import ClassVar

import keyring
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from keyring.backend import KeyringBackend
from keyring.backends.null import Keyring as NullKeyring
from keyring.errors import NoKeyringError

from tokenplatform.core.paths import AppPaths


class MasterKeyStore:
    KEY_SIZE: ClassVar[int] = 32
    ACCOUNT_NAME: ClassVar[str] = "master-key"

    def __init__(self, paths: AppPaths) -> None:
        self._paths = paths

    @property
    def service_name(self) -> str:
        return self._paths.app_name

    @cached_property
    def _backend(self) -> KeyringBackend:
        backend = keyring.get_keyring()
        if isinstance(backend, NullKeyring):
            raise NoKeyringError(f"No usable system keyring backend is available for service '{self.service_name}'.")
        return backend

    def load(self) -> bytes | None:
        encoded = self._backend.get_password(self.service_name, self.ACCOUNT_NAME)
        if encoded is None:
            return None
        return self._decode(encoded)

    def get_or_create(self) -> bytes:
        existing = self.load()
        if existing is not None:
            return existing
        generated = AESGCM.generate_key(bit_length=self.KEY_SIZE * 8)
        encoded = base64.urlsafe_b64encode(generated).decode("ascii")
        self._backend.set_password(self.service_name, self.ACCOUNT_NAME, encoded)
        if self._backend.get_password(self.service_name, self.ACCOUNT_NAME) != encoded:
            raise RuntimeError(f"The system keyring for service '{self.service_name}' did not persist the master key.")
        return generated

    @classmethod
    def _decode(cls, encoded: str) -> bytes:
        try:
            raw = base64.urlsafe_b64decode(encoded.encode("ascii"))
        except (UnicodeEncodeError, binascii.Error, ValueError) as error:
            raise ValueError("Stored master key is not a valid 256-bit URL-safe base64 key.") from error
        if len(raw) != cls.KEY_SIZE or base64.urlsafe_b64encode(raw).decode("ascii") != encoded:
            raise ValueError("Stored master key is not a valid 256-bit URL-safe base64 key.")
        return raw
