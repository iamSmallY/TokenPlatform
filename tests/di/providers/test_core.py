from __future__ import annotations

from pathlib import Path

from dishka import make_async_container
from loguru import logger

from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.di.providers.core import CoreProvider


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
