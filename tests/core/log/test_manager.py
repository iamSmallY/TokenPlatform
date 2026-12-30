from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from loguru import logger
from platformdirs import user_log_dir

from tokenplatform.core.log import LogManager
from tokenplatform.core.log.context import TraceContext
from tokenplatform.core.log.manager import LogPathResolver


class FixedUserLogDirectory:
    def __init__(self, base: Path) -> None:
        self._base = base

    def __call__(self, appname: str, appauthor: bool | str | None = None) -> str:
        return (self._base / appname).as_posix()


class TestLogPathResolver:
    def test_development_default_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        resolver = LogPathResolver()
        expected_dir = Path(__file__).resolve().parents[3] / "logs"
        assert resolver.is_packaged is False
        assert resolver.log_dir == expected_dir
        assert resolver.log_path == expected_dir / "tokenplatform.log"

    def test_development_custom_project_root(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        resolver = LogPathResolver(project_root=tmp_path)
        assert resolver.is_packaged is False
        assert resolver.log_dir == tmp_path / "logs"
        assert resolver.log_path == tmp_path / "logs" / "tokenplatform.log"

    def test_development_custom_filename(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        resolver = LogPathResolver(project_root=tmp_path, filename="worker.log")
        assert resolver.log_dir == tmp_path / "logs"
        assert resolver.log_path == tmp_path / "logs" / "worker.log"

    def test_packaged_default_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        resolver = LogPathResolver()
        expected_dir = Path(user_log_dir("TokenPlatform", appauthor=False))
        assert resolver.is_packaged is True
        assert resolver.log_dir == expected_dir
        assert resolver.log_path == expected_dir / "tokenplatform.log"

    def test_packaged_custom_app_name_and_filename(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr("tokenplatform.core.log.manager.user_log_dir", FixedUserLogDirectory(tmp_path))
        resolver = LogPathResolver(app_name="CustomApp", filename="custom.log")
        assert resolver.is_packaged is True
        assert resolver.log_dir == tmp_path / "CustomApp"
        assert resolver.log_path == tmp_path / "CustomApp" / "custom.log"


class TestLogManagerConstants:
    def test_rotation_constants(self) -> None:
        assert LogManager.ROTATION == "10 MB"
        assert LogManager.RETENTION == 10
        assert LogManager.LOG_FORMAT == (
            "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | {extra[trace_id]} | {name}:{function}:{line} | {message}"
        )


class TestLogManager:
    def test_properties(self, tmp_path: Path) -> None:
        resolver = LogPathResolver(project_root=tmp_path, filename="custom.log")
        manager = LogManager(path_resolver=resolver, console=False)
        assert manager.path_resolver is resolver
        assert manager.log_path == tmp_path / "logs" / "custom.log"

    def test_setup_creates_directory_and_writes_formatted_logs(self, tmp_path: Path) -> None:
        resolver = LogPathResolver(project_root=tmp_path)
        manager = LogManager(path_resolver=resolver, console=False)
        try:
            manager.setup()
            assert resolver.log_dir.is_dir()
            assert manager.log_path.exists()
            assert len(manager._sink_ids) == 1
            logger.info("default message")
            with TraceContext.scope("outer"):
                logger.info("outer message")
                with TraceContext.scope("inner"):
                    logger.info("inner message")
                logger.info("outer resumed message")
            logger.info("restored message")
            logger.debug("hidden message")
        finally:
            manager.close()
        content = manager.log_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        assert len(lines) == 5
        assert "hidden message" not in content
        parts_list = [line.split(" | ") for line in lines]
        assert [parts[2] for parts in parts_list] == ["-", "outer", "inner", "outer", "-"]
        assert [parts[4] for parts in parts_list] == [
            "default message",
            "outer message",
            "inner message",
            "outer resumed message",
            "restored message",
        ]
        default_parts = parts_list[0]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}", default_parts[0])
        assert default_parts[1].strip() == "INFO"
        location = default_parts[3].split(":")
        assert len(location) == 3
        assert location[1] == "test_setup_creates_directory_and_writes_formatted_logs"
        assert parts_list[1][1].strip() == "INFO"
        assert parts_list[4][1].strip() == "INFO"

    def test_repeated_setup_is_idempotent(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=True)
        try:
            manager.setup()
            assert len(manager._sink_ids) == 2
            logger.info("first message")
            manager.setup()
            assert len(manager._sink_ids) == 2
            logger.info("second message")
        finally:
            manager.close()
        content = manager.log_path.read_text(encoding="utf-8")
        assert content.count("first message") == 1
        assert content.count("second message") == 1
        captured = capsys.readouterr()
        assert captured.err.count("first message") == 1
        assert captured.err.count("second message") == 1

    def test_console_writes_to_stderr(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=True)
        try:
            manager.setup()
            with TraceContext.scope("trace-console"):
                logger.info("console message")
            captured = capsys.readouterr()
        finally:
            manager.close()
        assert "console message" in captured.err
        assert "trace-console" in captured.err

    def test_console_disabled_writes_only_to_file(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=False)
        try:
            manager.setup()
            assert len(manager._sink_ids) == 1
            logger.info("file only message")
        finally:
            manager.close()
        captured = capsys.readouterr()
        assert "file only message" not in captured.err
        assert "file only message" in manager.log_path.read_text(encoding="utf-8")

    def test_context_manager_lifecycle(self, tmp_path: Path) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=False)
        with manager as entered:
            assert entered is manager
            assert len(manager._sink_ids) == 1
            with TraceContext.scope("trace-context"):
                logger.warning("context message")
        assert manager._sink_ids == []
        content = manager.log_path.read_text(encoding="utf-8")
        assert "trace-context" in content
        assert "context message" in content
        logger.info("after close message")
        assert "after close message" not in manager.log_path.read_text(encoding="utf-8")

    def test_scope_restores_log_context_after_exception(self, tmp_path: Path) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=False)
        try:
            manager.setup()
            with pytest.raises(RuntimeError, match="boom"), TraceContext.scope("trace-boom"):
                raise RuntimeError("boom")
            logger.info("after exception")
        finally:
            manager.close()
        assert TraceContext.current() == "-"
        lines = manager.log_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        parts = lines[0].split(" | ")
        assert parts[2] == "-"
        assert parts[4] == "after exception"

    def test_close_is_idempotent(self, tmp_path: Path) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=True)
        manager.close()
        manager.setup()
        assert len(manager._sink_ids) == 2
        manager.close()
        manager.close()
        assert manager._sink_ids == []

    def test_close_tolerates_already_removed_sinks(self, tmp_path: Path) -> None:
        manager = LogManager(path_resolver=LogPathResolver(project_root=tmp_path), console=True)
        manager.setup()
        logger.remove()
        manager.close()
        assert manager._sink_ids == []

    def test_rotation_and_retention_prune_old_files(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(LogManager, "ROTATION", 256)
        monkeypatch.setattr(LogManager, "RETENTION", 3)
        resolver = LogPathResolver(project_root=tmp_path)
        manager = LogManager(path_resolver=resolver, console=False)
        try:
            manager.setup()
            with TraceContext.scope("trace-rotation"):
                for index in range(60):
                    logger.info("rotation message number {:03d} with padding padding padding", index)
        finally:
            manager.close()
        paths = list(resolver.log_dir.iterdir())
        names = sorted(path.name for path in paths)
        rotated_names = [name for name in names if name != "tokenplatform.log" and name.endswith(".log")]
        assert "tokenplatform.log" in names
        assert len(rotated_names) == 3
        assert len(names) == 4
        retained_content = "".join(path.read_text(encoding="utf-8") for path in paths)
        assert "rotation message number 000" not in retained_content
        assert "rotation message number 059" in manager.log_path.read_text(encoding="utf-8")
