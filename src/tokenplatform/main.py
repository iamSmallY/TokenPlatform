from __future__ import annotations

import asyncio

from dishka import Scope, provide
from loguru import logger

from tokenplatform.core.log import LogManager
from tokenplatform.di import ContainerConfig, ContainerFactory
from tokenplatform.di.providers.base import BaseProvider
from tokenplatform.storage.database import DatabaseManager


class Application:
    def __init__(self, log_manager: LogManager, database_manager: DatabaseManager) -> None:
        self._log_manager = log_manager
        self._database_manager = database_manager

    async def run(self) -> None:
        database_connected = await self._database_manager.check_connection()
        logger.info(
            "TokenPlatform started; log_path={}; database_connected={}",
            self._log_manager.log_path,
            database_connected,
        )

    @classmethod
    async def launch(cls, config: ContainerConfig | None) -> None:
        factory = ContainerFactory(config=config, extra_providers=[ApplicationProvider()])
        container = factory.create_async_container()
        try:
            application = await container.get(cls)
            await application.run()
        finally:
            await container.close()


class ApplicationProvider(BaseProvider):
    @provide(scope=Scope.APP)
    def provide_application(self, log_manager: LogManager, database_manager: DatabaseManager) -> Application:
        return Application(log_manager=log_manager, database_manager=database_manager)


def main(config: ContainerConfig | None = None) -> None:
    asyncio.run(Application.launch(config))
