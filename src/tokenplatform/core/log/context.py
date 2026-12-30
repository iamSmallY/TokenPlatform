from __future__ import annotations

from contextlib import AbstractContextManager
from contextvars import ContextVar, Token
from types import TracebackType
from typing import ClassVar, override
from uuid import uuid7

from loguru import logger


class TraceContext:
    DEFAULT_TRACE_ID: ClassVar[str] = "-"
    _trace_id_var: ClassVar[ContextVar[str]] = ContextVar("trace_id", default=DEFAULT_TRACE_ID)

    @classmethod
    def current(cls) -> str:
        return cls._trace_id_var.get()

    @classmethod
    def generate(cls) -> str:
        return uuid7().hex

    @classmethod
    def set(cls, trace_id: str) -> Token[str]:
        normalized = trace_id.strip()
        if not normalized:
            raise ValueError("trace_id must not be empty")
        return cls._trace_id_var.set(normalized)

    @classmethod
    def reset(cls, token: Token[str]) -> None:
        cls._trace_id_var.reset(token)

    @classmethod
    def scope(cls, trace_id: str | None = None) -> TraceScope:
        return TraceScope(trace_id)


class TraceScope(AbstractContextManager[str]):
    _token: Token[str]
    _contextualizer: AbstractContextManager[None]

    def __init__(self, trace_id: str | None = None) -> None:
        normalized = trace_id.strip() if trace_id is not None else ""
        self._trace_id = normalized if normalized else TraceContext.generate()

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @override
    def __enter__(self) -> str:
        self._token = TraceContext.set(self._trace_id)
        self._contextualizer = logger.contextualize(trace_id=self._trace_id)
        self._contextualizer.__enter__()
        return self._trace_id

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self._contextualizer.__exit__(exc_type, exc_val, exc_tb)
        TraceContext.reset(self._token)
