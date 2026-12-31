from __future__ import annotations

from contextlib import AbstractContextManager
from contextvars import ContextVar, Token
from types import TracebackType
from typing import TYPE_CHECKING, ClassVar, override
from uuid import uuid7

if TYPE_CHECKING:
    from loguru import Record


class TraceContext:
    DEFAULT_TRACE_ID: ClassVar[str] = "-"
    _TRACE_ID_KEY: ClassVar[str] = "trace_id"
    _trace_id_var: ClassVar[ContextVar[str]] = ContextVar(_TRACE_ID_KEY, default=DEFAULT_TRACE_ID)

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
    def scope(cls) -> TraceScope:
        return TraceScope()

    def __call__(self, record: Record) -> None:
        extra = record["extra"]
        if extra.get(self._TRACE_ID_KEY) is None:
            extra[self._TRACE_ID_KEY] = TraceContext.current()


class TraceScope(AbstractContextManager[str]):
    _token: Token[str]

    def __init__(self) -> None:
        self._trace_id = TraceContext.generate()

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @override
    def __enter__(self) -> str:
        self._token = TraceContext.set(self._trace_id)
        return self._trace_id

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        TraceContext.reset(self._token)
