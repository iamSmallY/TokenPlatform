from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from tokenplatform.core.log.context import TraceContext, TraceScope


class AsyncScopeRecorder:
    async def __call__(self) -> tuple[str, str]:
        with TraceContext.scope() as scoped_trace_id:
            await asyncio.sleep(0)
            return (scoped_trace_id, TraceContext.current())


class ScopedExceptionRaiser:
    def __call__(self) -> None:
        with TraceContext.scope() as scoped_trace_id:
            assert TraceContext.current() == scoped_trace_id
            raise RuntimeError("boom")


class TestTraceContext:
    def test_default_trace_id_is_stable(self) -> None:
        default = TraceContext.current()
        with TraceContext.scope() as trace_id:
            assert TraceContext.current() == trace_id
        assert TraceContext.current() == default

    def test_generate_returns_unique_hex(self) -> None:
        first = TraceContext.generate()
        second = TraceContext.generate()
        assert len(first) == 32
        assert set(first) <= set("0123456789abcdef")
        assert UUID(first).version == 7
        assert UUID(second).version == 7
        assert first != second

    def test_set_and_reset(self) -> None:
        default = TraceContext.current()
        token = TraceContext.set("  trace-abc  ")
        try:
            assert TraceContext.current() == "trace-abc"
        finally:
            TraceContext.reset(token)
        assert TraceContext.current() == default

    def test_set_empty_raises(self) -> None:
        with pytest.raises(ValueError, match="trace_id must not be empty"):
            TraceContext.set("")

    def test_set_whitespace_raises(self) -> None:
        with pytest.raises(ValueError, match="trace_id must not be empty"):
            TraceContext.set("   ")

    def test_scope_factory_returns_trace_scope(self) -> None:
        default = TraceContext.current()
        scope = TraceContext.scope()
        assert isinstance(scope, TraceScope)
        assert len(scope.trace_id) == 32
        assert UUID(scope.trace_id).version == 7
        assert TraceContext.current() == default

    def test_each_scope_generates_distinct_uuid7(self) -> None:
        first = TraceContext.scope()
        second = TraceContext.scope()
        third = TraceScope()
        trace_ids = {first.trace_id, second.trace_id, third.trace_id}
        assert len(trace_ids) == 3
        assert all(len(trace_id) == 32 for trace_id in trace_ids)
        assert all(UUID(trace_id).version == 7 for trace_id in trace_ids)


class TestTraceScope:
    def test_construction_does_not_change_current(self) -> None:
        default = TraceContext.current()
        first = TraceScope()
        second = TraceScope()
        assert TraceContext.current() == default
        assert first.trace_id != second.trace_id

    def test_generated_trace_id_is_applied(self) -> None:
        default = TraceContext.current()
        scope = TraceScope()
        with scope as trace_id:
            assert trace_id == scope.trace_id
            assert len(trace_id) == 32
            assert UUID(trace_id).version == 7
            assert TraceContext.current() == trace_id
        assert TraceContext.current() == default

    def test_nested_scopes_restore_outer_trace_id(self) -> None:
        default = TraceContext.current()
        with TraceContext.scope() as outer_trace_id:
            assert TraceContext.current() == outer_trace_id
            with TraceContext.scope() as inner_trace_id:
                assert inner_trace_id != outer_trace_id
                assert TraceContext.current() == inner_trace_id
            assert TraceContext.current() == outer_trace_id
        assert TraceContext.current() == default

    def test_exception_restores_default_trace_id(self) -> None:
        default = TraceContext.current()
        with pytest.raises(RuntimeError, match="boom"):
            ScopedExceptionRaiser()()
        assert TraceContext.current() == default

    async def test_gather_isolates_trace_ids(self) -> None:
        default = TraceContext.current()
        first, second = await asyncio.gather(
            AsyncScopeRecorder()(),
            AsyncScopeRecorder()(),
        )
        assert first[0] == first[1]
        assert second[0] == second[1]
        assert first[0] != second[0]
        assert UUID(first[0]).version == 7
        assert UUID(second[0]).version == 7
        assert TraceContext.current() == default
