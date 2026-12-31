from __future__ import annotations

from pathlib import Path

from dishka import make_async_container
from loguru import logger
from pytest_mock import MockerFixture

from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.security import MasterKeyStore, SecretCipher
from tokenplatform.di.providers.core import CoreProvider


class MemoryKeyring:
    def __init__(self) -> None:
        self._passwords: dict[tuple[str, str], str] = {}
        self.set_calls: list[tuple[str, str]] = []

    def get_password(self, service: str, username: str) -> str | None:
        return self._passwords.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.set_calls.append((service, username))
        self._passwords[(service, username)] = password


class TestCoreProvider:
    async def test_injected_paths_write_logs_and_stop_after_close(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        config = LogConfig(filename="worker.log", level="DEBUG", console=False)
        container = make_async_container(CoreProvider(config), context={AppPaths: paths})
        try:
            manager = await container.get(LogManager)
            assert manager is await container.get(LogManager)
            expected_path = paths.log_dir / config.filename
            assert manager.log_path == expected_path
            assert expected_path.parent.is_dir()
            logger.debug("provider-debug-line")
            await logger.complete()
            assert expected_path.exists()
            assert "provider-debug-line" in expected_path.read_text(encoding="utf-8")
        finally:
            await container.close()
        content_after_close = manager.log_path.read_text(encoding="utf-8")
        logger.info("after-close-line")
        assert manager.log_path.read_text(encoding="utf-8") == content_after_close

    async def test_provides_app_singletons_and_encrypts_round_trip(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        backend = MemoryKeyring()
        mocker.patch("keyring.get_keyring", return_value=backend)
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        container = make_async_container(CoreProvider(LogConfig(console=False)), context={AppPaths: paths})
        try:
            key_store = await container.get(MasterKeyStore)
            cipher = await container.get(SecretCipher)
            assert key_store is await container.get(MasterKeyStore)
            assert cipher is await container.get(SecretCipher)
            async with container() as request_scope:
                assert await request_scope.get(MasterKeyStore) is key_store
                assert await request_scope.get(SecretCipher) is cipher
            encrypted = cipher.encrypt("provider-round-trip", associated_data="provider-round-trip")
            assert encrypted.startswith(SecretCipher.VERSION_PREFIX)
            assert cipher.decrypt(encrypted, associated_data="provider-round-trip") == "provider-round-trip"
        finally:
            await container.close()

    async def test_second_container_decrypts_with_key_from_shared_backend(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
    ) -> None:
        backend = MemoryKeyring()
        mocker.patch("keyring.get_keyring", return_value=backend)
        paths = AppPaths(project_root=tmp_path, app_name="Worker")
        first_container = make_async_container(CoreProvider(LogConfig(console=False)), context={AppPaths: paths})
        second_container = make_async_container(CoreProvider(LogConfig(console=False)), context={AppPaths: paths})
        try:
            first_cipher = await first_container.get(SecretCipher)
            encrypted = first_cipher.encrypt("shared-backend", associated_data="shared-backend")
            second_cipher = await second_container.get(SecretCipher)
            assert second_cipher is not first_cipher
            assert second_cipher.decrypt(encrypted, associated_data="shared-backend") == "shared-backend"
            assert len(backend.set_calls) == 1
        finally:
            await first_container.close()
            await second_container.close()
