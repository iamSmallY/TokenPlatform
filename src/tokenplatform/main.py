from __future__ import annotations

import asyncio

from dishka import Provider, Scope, provide
from loguru import logger

from tokenplatform.core.log import LogManager
from tokenplatform.di import ContainerConfig, ContainerFactory
from tokenplatform.storage.database import DatabaseManager
from tokenplatform.storage.database.migration import DatabaseMigrator


class Application:
    def __init__(self, database_manager: DatabaseManager) -> None:
        self._database_manager = database_manager

    async def run(self) -> None:
        async with self._database_manager.engine.begin() as connection:
            await connection.run_sync(DatabaseMigrator())

    @classmethod
    async def launch(cls, config: ContainerConfig | None) -> None:
        factory = ContainerFactory(config=config, extra_providers=[ApplicationProvider()])
        container = factory.create_async_container()
        try:
            log_manager = await container.get(LogManager)
            application = await container.get(cls)
            await application.run()
            logger.info("TokenPlatform started; log_path={}", log_manager.log_path)
        finally:
            await container.close()


class ApplicationProvider(Provider):
    @provide(scope=Scope.APP)
    def provide_application(self, database_manager: DatabaseManager) -> Application:
        return Application(database_manager=database_manager)


def main(config: ContainerConfig | None = None) -> None:
    asyncio.run(Application.launch(config))


if __name__ == "__main__":
    main()
