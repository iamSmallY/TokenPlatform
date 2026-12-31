from __future__ import annotations

import base64
from pathlib import Path

import pytest
from keyring.core import load_keyring
from keyring.errors import KeyringError, NoKeyringError, PasswordSetError
from pytest_mock import MockerFixture

from tokenplatform.core import AppPaths
from tokenplatform.core.security import MasterKeyStore


class MemoryKeyring:
    def __init__(self) -> None:
        self.passwords: dict[tuple[str, str], str] = {}
        self.get_calls: list[tuple[str, str]] = []
        self.set_calls: list[tuple[str, str, str]] = []

    def get_password(self, service: str, username: str) -> str | None:
        self.get_calls.append((service, username))
        return self.passwords.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.set_calls.append((service, username, password))
        self.passwords[(service, username)] = password


class TestMasterKeyStore:
    @staticmethod
    def build_store(tmp_path: Path) -> MasterKeyStore:
        return MasterKeyStore(paths=AppPaths(project_root=tmp_path, app_name="Worker"))

    def test_backend_resolution_is_lazy_and_errors_propagate(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        mocker.patch("keyring.get_keyring", side_effect=NoKeyringError("no backend configured"))
        store = self.build_store(tmp_path)
        with pytest.raises(NoKeyringError, match="no backend configured"):
            store.load()

    def test_load_returns_none_when_key_is_missing(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        backend = MemoryKeyring()
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        assert store.service_name == "Worker"
        assert store.load() is None
        assert backend.get_calls == [("Worker", "master-key")]
        assert backend.set_calls == []

    def test_get_or_create_generates_persists_and_reuses_key(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        backend = MemoryKeyring()
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        first = store.get_or_create()
        assert len(first) == 32
        stored = backend.passwords.get(("Worker", "master-key"))
        assert stored is not None
        assert base64.urlsafe_b64encode(first).decode("ascii") == stored
        assert base64.urlsafe_b64decode(stored) == first
        assert backend.set_calls == [("Worker", "master-key", stored)]
        assert store.get_or_create() == first
        assert store.load() == first
        assert len(backend.set_calls) == 1

    def test_existing_key_is_loaded_without_overwrite(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        existing_key = bytes(range(32))
        backend = MemoryKeyring()
        backend.passwords[("Worker", "master-key")] = base64.urlsafe_b64encode(existing_key).decode("ascii")
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        assert store.load() == existing_key
        assert store.get_or_create() == existing_key
        assert backend.set_calls == []

    @pytest.mark.parametrize(
        "corrupted_key",
        [
            "corrupted-master-key",
            base64.urlsafe_b64encode(b"short-key").decode("ascii"),
            base64.urlsafe_b64encode(bytes(32)).decode("ascii")[:-2] + "B=",
            "秘密-master-key",
        ],
    )
    def test_corrupted_keyring_key_raises_without_overwriting(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
        corrupted_key: str,
    ) -> None:
        backend = MemoryKeyring()
        backend.passwords[("Worker", "master-key")] = corrupted_key
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        with pytest.raises(ValueError, match="master key"):
            store.get_or_create()
        assert backend.passwords[("Worker", "master-key")] == corrupted_key
        assert backend.set_calls == []

    def test_null_keyring_backend_is_reported_unavailable(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        backend = load_keyring("keyring.backends.null.Keyring")
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        with pytest.raises(NoKeyringError, match="keyring"):
            store.load()
        with pytest.raises(NoKeyringError, match="keyring"):
            store.get_or_create()

    @pytest.mark.parametrize("error_type", [NoKeyringError, KeyringError])
    def test_read_keyring_errors_propagate(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
        error_type: type[KeyringError],
    ) -> None:
        backend = mocker.MagicMock()
        backend.get_password.side_effect = error_type("backend unavailable")
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        with pytest.raises(error_type, match="backend unavailable"):
            store.get_or_create()

    def test_password_set_error_propagates(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        backend = mocker.MagicMock()
        backend.get_password.return_value = None
        backend.set_password.side_effect = PasswordSetError("store rejected")
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        with pytest.raises(PasswordSetError, match="store rejected"):
            store.get_or_create()

    @pytest.mark.parametrize(
        "readback",
        [None, base64.urlsafe_b64encode(bytes(32)).decode("ascii")],
    )
    def test_unpersisted_or_altered_readback_is_rejected(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
        readback: str | None,
    ) -> None:
        backend = mocker.MagicMock()
        backend.get_password.side_effect = [None, readback]
        mocker.patch("keyring.get_keyring", return_value=backend)
        store = self.build_store(tmp_path)
        with pytest.raises(RuntimeError, match="did not persist"):
            store.get_or_create()
        backend.set_password.assert_called_once()
