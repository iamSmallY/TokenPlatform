from __future__ import annotations

import base64
import binascii
import os
from typing import ClassVar

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class SecretCipher:
    VERSION_PREFIX: ClassVar[str] = "enc:v1:"
    NONCE_SIZE: ClassVar[int] = 12
    TAG_SIZE: ClassVar[int] = 16
    KEY_SIZE: ClassVar[int] = 32

    def __init__(self, key: bytes) -> None:
        if len(key) != self.KEY_SIZE:
            raise ValueError("Encryption key must be exactly 32 bytes.")
        self._aesgcm = AESGCM(key)

    @staticmethod
    def _encode_associated_data(associated_data: str) -> bytes:
        if not associated_data.strip():
            raise ValueError("Associated data must not be blank.")
        return associated_data.encode("utf-8")

    def encrypt(self, plaintext: str, *, associated_data: str) -> str:
        nonce = os.urandom(self.NONCE_SIZE)
        aad = self._encode_associated_data(associated_data)
        encrypted = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad)
        payload = base64.urlsafe_b64encode(nonce + encrypted).decode("ascii")
        return f"{self.VERSION_PREFIX}{payload}"

    def decrypt(self, ciphertext: str, *, associated_data: str) -> str:
        aad = self._encode_associated_data(associated_data)
        if not ciphertext.startswith(self.VERSION_PREFIX):
            raise ValueError("Ciphertext is missing the supported version prefix.")
        encoded = ciphertext.removeprefix(self.VERSION_PREFIX)
        try:
            payload = base64.urlsafe_b64decode(encoded.encode("ascii"))
        except (UnicodeEncodeError, binascii.Error, ValueError) as error:
            raise ValueError("Ciphertext could not be decrypted.") from error
        if len(payload) < self.NONCE_SIZE + self.TAG_SIZE:
            raise ValueError("Ciphertext could not be decrypted.")
        if base64.urlsafe_b64encode(payload).decode("ascii") != encoded:
            raise ValueError("Ciphertext could not be decrypted.")
        nonce = payload[: self.NONCE_SIZE]
        body = payload[self.NONCE_SIZE :]
        try:
            return self._aesgcm.decrypt(nonce, body, aad).decode("utf-8")
        except (InvalidTag, UnicodeDecodeError) as error:
            raise ValueError("Ciphertext could not be decrypted.") from error
