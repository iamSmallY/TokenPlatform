from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, override

import pytest
from loguru import logger

from tokenplatform.core import AppPaths
from tokenplatform.core.log import LogConfig, LogManager
from tokenplatform.core.log.context import TraceContext

if TYPE_CHECKING:
    from loguru import Message


class MessageCollector:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def __call__(self, message: Message) -> None:
        self.messages.append(str(message))


class RecordCollector(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    @override
    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


class TraceRecorder:
    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []

    def __call__(self, message: Message) -> None:
        record = message.record
        self.records.append((str(record["message"]), str(record["extra"]["trace_id"])))


class FailingRequest:
    def __init__(self, local_value: str) -> None:
        self._local_value = local_value

    def __call__(self) -> None:
        local_value = self._local_value
        assert local_value
        raise RuntimeError("upstream request failed")


class TestLogManagerLifecycle:
    def test_properties_use_app_paths_and_config_filename(self, tmp_path: Path) -> None:
        manager = LogManager(LogConfig(filename="custom.log", console=False), paths=AppPaths(project_root=tmp_path))
        assert manager.log_path == tmp_path / "logs" / "custom.log"
        manager.close()

    def test_global_logger_records_default_scoped_nested_and_restored_traces(self, tmp_path: Path) -> None:
        recorder = TraceRecorder()
        paths = AppPaths(project_root=tmp_path)
        with LogManager(LogConfig(console=False), paths=paths) as manager:
            logger.add(recorder, level="DEBUG")
            logger.info("default message")
            with TraceContext.scope() as outer_trace_id:
                logger.info("outer message")
                with TraceContext.scope() as inner_trace_id:
                    logger.info("inner message")
                logger.info("outer resumed message")
            logger.info("restored message")
            logger.debug("hidden message")
        content = manager.log_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        assert "hidden message" not in content
        for message in (
            "default message",
            "outer message",
            "inner message",
            "outer resumed message",
            "restored message",
        ):
            assert content.count(message) == 1
        assert ("default message", TraceContext.DEFAULT_TRACE_ID) in recorder.records
        assert ("outer message", outer_trace_id) in recorder.records
        assert ("inner message", inner_trace_id) in recorder.records
        assert ("outer resumed message", outer_trace_id) in recorder.records
        assert ("restored message", TraceContext.DEFAULT_TRACE_ID) in recorder.records
        assert outer_trace_id in next(line for line in lines if "outer message" in line)
        assert inner_trace_id in next(line for line in lines if "inner message" in line)
        assert outer_trace_id in next(line for line in lines if "outer resumed message" in line)

    def test_explicit_set_reset_and_bound_trace_id_take_precedence(self, tmp_path: Path) -> None:
        recorder = TraceRecorder()
        paths = AppPaths(project_root=tmp_path)
        with LogManager(LogConfig(console=False), paths=paths) as manager:
            logger.add(recorder, level="DEBUG")
            token = TraceContext.set("  trace-explicit-123  ")
            try:
                logger.info("explicit message")
            finally:
                TraceContext.reset(token)
            logger.info("reset message")
            with TraceContext.scope() as context_trace_id:
                logger.bind(trace_id="trace-bound-override").info("bound override message")
                logger.bind(trace_id=None).info("bound none message")
                logger.info("context message")
            logger.bind(trace_id="trace-bound-outer").info("bound outer message")
        content = manager.log_path.read_text(encoding="utf-8")
        assert ("explicit message", "trace-explicit-123") in recorder.records
        assert ("reset message", TraceContext.DEFAULT_TRACE_ID) in recorder.records
        assert ("bound override message", "trace-bound-override") in recorder.records
        assert ("bound none message", context_trace_id) in recorder.records
        assert ("context message", context_trace_id) in recorder.records
        assert ("bound outer message", "trace-bound-outer") in recorder.records
        lines = content.splitlines()
        assert "trace-explicit-123" in next(line for line in lines if "explicit message" in line)
        assert "trace-bound-override" in next(line for line in lines if "bound override message" in line)
        assert "trace-bound-outer" in next(line for line in lines if "bound outer message" in line)

    def test_repeated_setup_is_idempotent_and_console_is_not_duplicated(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with LogManager(LogConfig(console=True), paths=AppPaths(project_root=tmp_path)) as manager:
            manager.setup()
            logger.info("first message")
            manager.setup()
            logger.info("second message")
        content = manager.log_path.read_text(encoding="utf-8")
        captured_err = capsys.readouterr().err
        assert content.count("first message") == 1
        assert content.count("second message") == 1
        assert captured_err.count("first message") == 1
        assert captured_err.count("second message") == 1

    def test_console_writes_to_stderr(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        with (
            LogManager(LogConfig(console=True), paths=AppPaths(project_root=tmp_path)) as manager,
            TraceContext.scope() as console_trace_id,
        ):
            logger.info("console message")
        content = manager.log_path.read_text(encoding="utf-8")
        captured_err = capsys.readouterr().err
        assert "console message" in content
        assert console_trace_id in content
        assert captured_err.count("console message") == 1
        assert console_trace_id in captured_err

    def test_console_disabled_writes_only_to_file(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with LogManager(LogConfig(console=False), paths=AppPaths(project_root=tmp_path)) as manager:
            logger.info("file only message")
            logger.debug("disabled console debug")
        content = manager.log_path.read_text(encoding="utf-8")
        captured_err = capsys.readouterr().err
        assert "file only message" in content
        assert "disabled console debug" not in content
        assert captured_err == ""

    def test_context_manager_closes_and_reopens_without_duplicates(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        paths = AppPaths(project_root=tmp_path)
        manager = LogManager(LogConfig(console=True), paths=paths)
        manager.close()
        with manager as entered:
            assert entered is manager
            with TraceContext.scope() as context_trace_id:
                logger.warning("context message")
        logger.info("after close message")
        manager.setup()
        with TraceContext.scope():
            logger.info("reopened message")
        manager.close()
        manager.close()
        content = manager.log_path.read_text(encoding="utf-8")
        captured_err = capsys.readouterr().err
        assert content.count("context message") == 1
        assert content.count("reopened message") == 1
        assert "after close message" not in content
        assert context_trace_id in next(line for line in content.splitlines() if "context message" in line)
        assert captured_err.count("context message") == 1
        assert captured_err.count("reopened message") == 1
        assert "after close message" not in captured_err

    def test_manager_owns_global_sinks_and_stops_logging_after_close(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        pre_startup_collector = MessageCollector()
        logger.add(pre_startup_collector, level="DEBUG", format="{message} | {extra}")
        with LogManager(LogConfig(console=False), paths=paths) as manager:
            post_startup_collector = MessageCollector()
            logger.add(post_startup_collector, level="DEBUG", format="{message} | {extra}")
            with TraceContext.scope() as trace_id:
                logger.bind(request_id="request-123").info("managed sink message")
            logger.info("pre-startup sink ignored message")
            output_before_close = "\n".join(post_startup_collector.messages)
            assert pre_startup_collector.messages == []
            assert "managed sink message" in output_before_close
            assert "request-123" in output_before_close
            assert trace_id in output_before_close
        content_before_close = manager.log_path.read_text(encoding="utf-8")
        logger.info("after manager close message")
        content_after_close = manager.log_path.read_text(encoding="utf-8")
        assert content_after_close == content_before_close
        assert "after manager close message" not in content_after_close
        assert "\n".join(post_startup_collector.messages) == output_before_close
        assert pre_startup_collector.messages == []

    def test_console_when_stderr_is_none_still_writes_to_file(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(sys, "stderr", None)
        with LogManager(LogConfig(console=True), paths=AppPaths(project_root=tmp_path)) as manager:
            logger.info("stderr none message")
        content = manager.log_path.read_text(encoding="utf-8")
        assert "stderr none message" in content

    def test_exception_traceback_is_logged_with_native_details(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        local_value = "local-only-value-789"
        failing = FailingRequest(local_value)
        with LogManager(LogConfig(console=True), paths=AppPaths(project_root=tmp_path)) as manager:
            try:
                failing()
            except RuntimeError:
                logger.exception("request failed")
        content = manager.log_path.read_text(encoding="utf-8")
        captured_err = capsys.readouterr().err
        for output in (content, captured_err):
            assert "RuntimeError" in output
            assert "request failed" in output
            assert "upstream request failed" in output
            assert "Traceback (most recent call last)" in output
            assert local_value not in output

    def test_rotation_and_retention_prune_old_files(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(LogManager, "ROTATION", 256)
        monkeypatch.setattr(LogManager, "RETENTION", 3)
        paths = AppPaths(project_root=tmp_path)
        with (
            LogManager(LogConfig(console=False), paths=paths) as manager,
            TraceContext.scope() as rotation_trace_id,
        ):
            for index in range(60):
                logger.info("rotation message number {:03d} with padding padding padding", index)
        files = list(paths.log_dir.iterdir())
        names = sorted(path.name for path in files)
        rotated_names = [name for name in names if name != manager.log_path.name and name.endswith(".log")]
        assert manager.log_path.name in names
        assert len(rotated_names) == 3
        assert len(names) == 4
        retained_content = "".join(path.read_text(encoding="utf-8") for path in files)
        assert "rotation message number 000" not in retained_content
        active_content = manager.log_path.read_text(encoding="utf-8")
        assert "rotation message number 059" in active_content
        assert rotation_trace_id in active_content


class TestStdlibLoggingInterception:
    def test_stdlib_records_are_intercepted_with_levels_braces_exceptions_and_trace(
        self,
        tmp_path: Path,
    ) -> None:
        stdlib_logger = logging.getLogger("tokenplatform.tests.stdlib.probe")
        failing = FailingRequest("local-only-value-321")
        with (
            LogManager(LogConfig(console=False), paths=AppPaths(project_root=tmp_path)) as manager,
            TraceContext.scope() as trace_id,
        ):
            stdlib_logger.info("stdlib info message")
            stdlib_logger.warning("stdlib warning with {braces} and %s", "formatted")
            try:
                failing()
            except RuntimeError:
                stdlib_logger.exception("stdlib error message")
        content = manager.log_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        info_line = next(line for line in lines if "stdlib info message" in line)
        warning_line = next(line for line in lines if "stdlib warning with {braces} and formatted" in line)
        error_line = next(line for line in lines if "stdlib error message" in line)
        assert "| INFO" in info_line
        assert "| WARNING" in warning_line
        assert "| ERROR" in error_line
        assert trace_id in info_line
        assert trace_id in warning_line
        assert trace_id in error_line
        assert "RuntimeError" in content
        assert "upstream request failed" in content

    def test_stdlib_records_are_not_intercepted_after_close(self, tmp_path: Path) -> None:
        stdlib_logger = logging.getLogger("tokenplatform.tests.stdlib.after_close")
        collector = MessageCollector()
        with LogManager(LogConfig(console=False), paths=AppPaths(project_root=tmp_path)) as manager:
            stdlib_logger.info("captured stdlib message")
        logger.add(collector, level="DEBUG", format="{message}")
        try:
            stdlib_logger.warning("after close stdlib message")
        finally:
            logger.remove()
        content = manager.log_path.read_text(encoding="utf-8")
        assert "captured stdlib message" in content
        assert "after close stdlib message" not in content
        assert collector.messages == []

    def test_close_restores_external_logging_state_and_keeps_handlers(self, tmp_path: Path) -> None:
        root_logger = logging.getLogger()
        stdlib_logger = logging.getLogger("tokenplatform.tests.external")
        original_root_level = root_logger.level
        existing_handler = RecordCollector()
        runtime_handler = RecordCollector()
        root_logger.addHandler(existing_handler)
        try:
            root_logger.setLevel(logging.ERROR)
            config = LogConfig(level="WARNING", third_party_level="INFO", console=False)
            with LogManager(config, paths=AppPaths(project_root=tmp_path)) as manager:
                assert root_logger.level == logging.INFO
                stdlib_logger.info("setup info message")
                root_logger.addHandler(runtime_handler)
                stdlib_logger.warning("runtime warning message")
            assert "setup info message" in existing_handler.messages
            assert "runtime warning message" in existing_handler.messages
            assert "runtime warning message" in runtime_handler.messages
            assert root_logger.level == logging.ERROR
            stdlib_logger.error("after close error message")
            content = manager.log_path.read_text(encoding="utf-8")
            assert "setup info message" in content
            assert "runtime warning message" in content
            assert "after close error message" not in content
            assert "after close error message" in existing_handler.messages
            assert "after close error message" in runtime_handler.messages
        finally:
            root_logger.removeHandler(existing_handler)
            root_logger.removeHandler(runtime_handler)
            existing_handler.close()
            runtime_handler.close()
            root_logger.setLevel(original_root_level)

    def test_close_without_setup_preserves_external_stdlib_state(self, tmp_path: Path) -> None:
        root_logger = logging.getLogger()
        original_root_level = root_logger.level
        handler = RecordCollector()
        root_logger.addHandler(handler)
        try:
            root_logger.setLevel(logging.WARNING)
            manager = LogManager(LogConfig(console=False), paths=AppPaths(project_root=tmp_path))
            manager.close()
            logging.getLogger("thirdparty.after_close").warning("external warning preserved")
            assert root_logger.level == logging.WARNING
            assert "external warning preserved" in handler.messages
        finally:
            root_logger.removeHandler(handler)
            handler.close()
            root_logger.setLevel(original_root_level)

    def test_repeated_setup_records_stdlib_messages_once(self, tmp_path: Path) -> None:
        stdlib_logger = logging.getLogger("tokenplatform.tests.repeated")
        with LogManager(LogConfig(console=False), paths=AppPaths(project_root=tmp_path)) as manager:
            manager.setup()
            stdlib_logger.info("before repeated setup")
            manager.setup()
            stdlib_logger.info("after repeated setup")
        content = manager.log_path.read_text(encoding="utf-8")
        assert content.count("before repeated setup") == 1
        assert content.count("after repeated setup") == 1

    @pytest.mark.parametrize(
        ("config", "native_levels", "stdlib_levels"),
        [
            (LogConfig(level="DEBUG"), ("DEBUG", "INFO", "WARNING"), ("INFO", "WARNING")),
            (
                LogConfig(level="DEBUG", third_party_level="DEBUG"),
                ("DEBUG", "INFO", "WARNING"),
                ("DEBUG", "INFO", "WARNING"),
            ),
            (LogConfig(level="WARNING", third_party_level="DEBUG"), ("WARNING",), ("DEBUG", "INFO", "WARNING")),
            (LogConfig(level="DEBUG", third_party_level="WARNING"), ("DEBUG", "INFO", "WARNING"), ("WARNING",)),
        ],
    )
    def test_application_and_third_party_levels_are_independent(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        config: LogConfig,
        native_levels: tuple[str, ...],
        stdlib_levels: tuple[str, ...],
    ) -> None:
        root_logger = logging.getLogger()
        original_root_level = root_logger.level
        stdlib_logger = logging.getLogger("tokenplatform.tests.probe")
        forced_child = logging.getLogger("tokenplatform.tests.forced")
        original_stdlib_level = stdlib_logger.level
        original_forced_level = forced_child.level
        try:
            stdlib_logger.setLevel(logging.NOTSET)
            forced_child.setLevel(logging.DEBUG)
            with LogManager(config, paths=AppPaths(project_root=tmp_path)) as manager:
                for level_name in ("DEBUG", "INFO", "WARNING"):
                    lowered = level_name.lower()
                    logging_level = logging.getLevelNamesMapping()[level_name]
                    logger.log(level_name, f"native-{lowered}-marker")
                    stdlib_logger.log(logging_level, f"stdlib-{lowered}-marker")
                    forced_child.log(logging_level, f"forced-{lowered}-marker")
            content = manager.log_path.read_text(encoding="utf-8")
            captured_err = capsys.readouterr().err
            for level_name in ("DEBUG", "INFO", "WARNING"):
                lowered = level_name.lower()
                native_marker = f"native-{lowered}-marker"
                native_count = 1 if level_name in native_levels else 0
                assert content.count(native_marker) == native_count
                assert captured_err.count(native_marker) == native_count
                for source in ("stdlib", "forced"):
                    stdlib_marker = f"{source}-{lowered}-marker"
                    stdlib_count = 1 if level_name in stdlib_levels else 0
                    assert content.count(stdlib_marker) == stdlib_count
                    assert captured_err.count(stdlib_marker) == stdlib_count
            assert root_logger.level == original_root_level
        finally:
            root_logger.setLevel(original_root_level)
            stdlib_logger.setLevel(original_stdlib_level)
            forced_child.setLevel(original_forced_level)
