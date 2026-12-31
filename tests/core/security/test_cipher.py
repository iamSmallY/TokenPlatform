from __future__ import annotations

import base64

import keyring
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from keyring.backend import KeyringBackend

from tokenplatform.core.security import SecretCipher


class UnavailableKeyringResolver:
    def __call__(self) -> KeyringBackend:
        raise RuntimeError("SecretCipher must not resolve the keyring.")


class TestSecretCipher:
    @staticmethod
    def build_cipher() -> SecretCipher:
        return SecretCipher(AESGCM.generate_key(bit_length=256))

    @pytest.mark.parametrize("key", [b"", b"\x00" * 16, b"\x00" * 31, b"\x00" * 33])
    def test_key_must_be_exactly_32_bytes(self, key: bytes) -> None:
        with pytest.raises(ValueError, match="32 bytes"):
            SecretCipher(key)

    def test_construction_uses_supplied_key_without_keyring(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(keyring, "get_keyring", UnavailableKeyringResolver())
        cipher = SecretCipher(b"\x01" * 32)
        ciphertext = cipher.encrypt("standalone-value", associated_data="standalone")
        assert ciphertext.startswith(SecretCipher.VERSION_PREFIX)
        assert cipher.decrypt(ciphertext, associated_data="standalone") == "standalone-value"

    @pytest.mark.parametrize("plaintext", ["plain-ascii", "秘密-токен-🔐", ""])
    def test_round_trip_preserves_plaintext(self, plaintext: str) -> None:
        cipher = self.build_cipher()
        ciphertext = cipher.encrypt(plaintext, associated_data="round-trip")
        assert ciphertext.startswith(SecretCipher.VERSION_PREFIX)
        assert ciphertext != plaintext
        assert cipher.decrypt(ciphertext, associated_data="round-trip") == plaintext

    def test_encryption_is_randomized_per_call(self) -> None:
        cipher = self.build_cipher()
        first = cipher.encrypt("repeatable-value", associated_data="repeatable")
        second = cipher.encrypt("repeatable-value", associated_data="repeatable")
        assert first != second
        assert cipher.decrypt(first, associated_data="repeatable") == "repeatable-value"
        assert cipher.decrypt(second, associated_data="repeatable") == "repeatable-value"

    def test_ciphertext_is_bound_to_its_key(self) -> None:
        first_cipher = self.build_cipher()
        second_cipher = self.build_cipher()
        ciphertext = first_cipher.encrypt("bound-value", associated_data="bound")
        with pytest.raises(ValueError, match="decrypt"):
            second_cipher.decrypt(ciphertext, associated_data="bound")

    @pytest.mark.parametrize("byte_index", [0, SecretCipher.NONCE_SIZE, -1])
    def test_tampered_ciphertext_is_rejected(self, byte_index: int) -> None:
        cipher = self.build_cipher()
        ciphertext = cipher.encrypt("tamper-value", associated_data="tamper")
        token = ciphertext.removeprefix(SecretCipher.VERSION_PREFIX)
        payload = bytearray(base64.urlsafe_b64decode(token))
        payload[byte_index] ^= 1
        tampered_token = base64.urlsafe_b64encode(bytes(payload)).decode("ascii")
        tampered = f"{SecretCipher.VERSION_PREFIX}{tampered_token}"
        assert tampered != ciphertext
        with pytest.raises(ValueError, match="decrypt"):
            cipher.decrypt(tampered, associated_data="tamper")

    def test_associated_data_is_bound_to_ciphertext(self) -> None:
        cipher = self.build_cipher()
        ciphertext = cipher.encrypt("bound-aad-value", associated_data="context-a")
        assert cipher.decrypt(ciphertext, associated_data="context-a") == "bound-aad-value"
        with pytest.raises(ValueError, match="decrypt"):
            cipher.decrypt(ciphertext, associated_data="context-b")

    @pytest.mark.parametrize("associated_data", ["", "   "])
    def test_blank_associated_data_is_rejected(self, associated_data: str) -> None:
        cipher = self.build_cipher()
        with pytest.raises(ValueError, match="Associated data"):
            cipher.encrypt("blank-aad", associated_data=associated_data)
        ciphertext = cipher.encrypt("blank-aad", associated_data="context")
        with pytest.raises(ValueError, match="Associated data"):
            cipher.decrypt(ciphertext, associated_data=associated_data)

    def test_truncated_payload_is_rejected(self) -> None:
        cipher = self.build_cipher()
        ciphertext = cipher.encrypt("truncate-value", associated_data="truncate")
        token = ciphertext.removeprefix(SecretCipher.VERSION_PREFIX)
        payload = base64.urlsafe_b64decode(token)
        truncated = payload[: SecretCipher.NONCE_SIZE + SecretCipher.TAG_SIZE - 1]
        encoded = base64.urlsafe_b64encode(truncated).decode("ascii")
        with pytest.raises(ValueError, match="decrypt"):
            cipher.decrypt(f"{SecretCipher.VERSION_PREFIX}{encoded}", associated_data="truncate")

    def test_missing_or_unknown_version_prefix_is_rejected(self) -> None:
        cipher = self.build_cipher()
        ciphertext = cipher.encrypt("prefix-value", associated_data="prefix")
        token = ciphertext.removeprefix(SecretCipher.VERSION_PREFIX)
        with pytest.raises(ValueError, match="prefix"):
            cipher.decrypt(token, associated_data="prefix")
        with pytest.raises(ValueError, match="prefix"):
            cipher.decrypt(f"enc:v2:{token}", associated_data="prefix")

    def test_non_ascii_ciphertext_is_rejected(self) -> None:
        cipher = self.build_cipher()
        with pytest.raises(ValueError, match="decrypt"):
            cipher.decrypt(f"{SecretCipher.VERSION_PREFIX}秘密", associated_data="non-ascii")
