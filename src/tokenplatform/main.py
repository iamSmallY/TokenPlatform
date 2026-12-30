from __future__ import annotations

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

    def run(self) -> None:
        database_connected = self._database_manager.check_connection()
        logger.info(
            "TokenPlatform started; log_path={}; database_connected={}",
            self._log_manager.log_path,
            database_connected,
        )


class ApplicationProvider(BaseProvider):
    @provide(scope=Scope.APP)
    def provide_application(self, log_manager: LogManager, database_manager: DatabaseManager) -> Application:
        return Application(log_manager=log_manager, database_manager=database_manager)


def main(config: ContainerConfig | None = None) -> None:
    factory = ContainerFactory(config=config, extra_providers=[ApplicationProvider()])
    container = factory.create_container()
    try:
        container.get(Application).run()
    finally:
        container.close()


__all__ = ["Application", "ApplicationProvider", "main"]
