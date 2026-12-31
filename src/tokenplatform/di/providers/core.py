from __future__ import annotations

import asyncio
from collections.abc import Iterable

from dishka import provide

from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.security import MasterKeyStore, SecretCipher
from tokenplatform.di.providers.base import ConfiguredProvider


class CoreProvider(ConfiguredProvider[LogConfig]):
    @provide
    def provide_log_manager(self, paths: AppPaths) -> Iterable[LogManager]:
        manager = LogManager(self._config, paths=paths)
        with manager:
            yield manager

    @provide
    def provide_master_key_store(self, paths: AppPaths) -> MasterKeyStore:
        return MasterKeyStore(paths)

    @provide
    async def provide_secret_cipher(self, master_keys: MasterKeyStore) -> SecretCipher:
        return SecretCipher(await asyncio.to_thread(master_keys.get_or_create))
