from __future__ import annotations

import asyncio

from dishka import Provider, Scope, provide
from loguru import logger

from tokenplatform.core.instance import InstanceLock
from tokenplatform.core.log import LogManager
from tokenplatform.di import ContainerConfig, ContainerFactory
from tokenplatform.storage.database import DatabaseManager, DatabaseMigrator


class Application:
    def __init__(
        self,
        log_manager: LogManager,
        database_manager: DatabaseManager,
        migrator: DatabaseMigrator,
    ) -> None:
        self._log_manager = log_manager
        self._database_manager = database_manager
        self._migrator = migrator

    async def run(self) -> None:
        async with self._database_manager.engine.connect() as connection:
            await connection.run_sync(self._migrator)
        logger.info("TokenPlatform started; log_path={}", self._log_manager.log_path)

    @classmethod
    async def launch(cls, config: ContainerConfig) -> None:
        with InstanceLock(config.paths):
            factory = ContainerFactory(config=config, extra_providers=[ApplicationProvider()])
            container = factory.create_async_container()
            try:
                application = await container.get(cls)
                await application.run()
            finally:
                await container.close()


class ApplicationProvider(Provider):
    application = provide(Application, scope=Scope.APP)


def main() -> None:
    asyncio.run(Application.launch(ContainerConfig()))


if __name__ == "__main__":
    main()
