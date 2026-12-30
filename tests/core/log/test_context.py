from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from tokenplatform.core.log.context import TraceContext, TraceScope


class ScopeRecorder:
    def __init__(self, trace_id: str, delay: float) -> None:
        self._trace_id = trace_id
        self._delay = delay

    async def __call__(self) -> tuple[str, str]:
        with TraceContext.scope(self._trace_id) as scoped_trace_id:
            await asyncio.sleep(self._delay)
            return (scoped_trace_id, TraceContext.current())


class ScopedExceptionRaiser:
    def __init__(self, trace_id: str) -> None:
        self._trace_id = trace_id

    def __call__(self) -> None:
        with TraceContext.scope(self._trace_id) as scoped_trace_id:
            assert scoped_trace_id == self._trace_id
            assert TraceContext.current() == self._trace_id
            raise RuntimeError("boom")


class TestTraceContext:
    def test_default_trace_id(self) -> None:
        assert TraceContext.DEFAULT_TRACE_ID == "-"
        assert TraceContext.current() == "-"

    def test_generate_returns_unique_hex(self) -> None:
        first = TraceContext.generate()
        second = TraceContext.generate()
        assert len(first) == 32
        assert set(first) <= set("0123456789abcdef")
        assert UUID(first).version == 7
        assert UUID(second).version == 7
        assert first != second

    def test_set_and_reset(self) -> None:
        token = TraceContext.set("  trace-abc  ")
        try:
            assert TraceContext.current() == "trace-abc"
        finally:
            TraceContext.reset(token)
        assert TraceContext.current() == "-"

    def test_set_empty_raises(self) -> None:
        with pytest.raises(ValueError, match="trace_id must not be empty"):
            TraceContext.set("")

    def test_set_whitespace_raises(self) -> None:
        with pytest.raises(ValueError, match="trace_id must not be empty"):
            TraceContext.set("   ")

    def test_scope_factory_returns_trace_scope(self) -> None:
        scope = TraceContext.scope("explicit-trace")
        assert isinstance(scope, TraceScope)
        assert scope.trace_id == "explicit-trace"
        assert TraceContext.current() == "-"

    def test_scope_factory_generates_when_missing_or_blank(self) -> None:
        generated = TraceContext.scope()
        blank = TraceContext.scope("   ")
        assert len(generated.trace_id) == 32
        assert len(blank.trace_id) == 32
        assert UUID(generated.trace_id).version == 7
        assert UUID(blank.trace_id).version == 7
        assert generated.trace_id != blank.trace_id


class TestTraceScope:
    def test_explicit_trace_id_is_stripped(self) -> None:
        with TraceScope("  trace-xyz  ") as trace_id:
            assert trace_id == "trace-xyz"
            assert TraceContext.current() == "trace-xyz"
        assert TraceContext.current() == "-"

    def test_generated_trace_id_is_applied(self) -> None:
        scope = TraceScope()
        with scope as trace_id:
            assert trace_id == scope.trace_id
            assert len(trace_id) == 32
            assert TraceContext.current() == trace_id
        assert TraceContext.current() == "-"

    def test_blank_trace_id_generates_replacement(self) -> None:
        scope = TraceScope("   ")
        assert len(scope.trace_id) == 32

    def test_nested_scopes_restore_outer_trace_id(self) -> None:
        with TraceContext.scope("outer") as outer_trace_id:
            assert TraceContext.current() == outer_trace_id
            with TraceContext.scope("inner") as inner_trace_id:
                assert inner_trace_id == "inner"
                assert TraceContext.current() == "inner"
            assert TraceContext.current() == "outer"
        assert TraceContext.current() == "-"

    def test_exception_restores_default_trace_id(self) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            ScopedExceptionRaiser("trace-exc")()
        assert TraceContext.current() == "-"

    async def test_gather_isolates_trace_ids(self) -> None:
        first, second = await asyncio.gather(
            ScopeRecorder("trace-a", 0.02)(),
            ScopeRecorder("trace-b", 0.01)(),
        )
        assert first == ("trace-a", "trace-a")
        assert second == ("trace-b", "trace-b")
        assert TraceContext.current() == "-"
