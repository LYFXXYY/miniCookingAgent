"""Request-scoped controls for retrieval experiments.

Context variables keep concurrent KG and Excel requests isolated.  Python copies
the active context into ``asyncio.to_thread`` workers, which is where tools run.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Literal


RetrievalBackend = Literal["kg", "excel_hybrid"]
SUPPORTED_RETRIEVAL_BACKENDS = frozenset(("kg", "excel_hybrid"))

_backend: ContextVar[str | None] = ContextVar("retrieval_backend", default=None)
_allow_web_fallback: ContextVar[bool] = ContextVar(
    "allow_web_fallback",
    # Preserve direct harness/CLI behavior. HTTP requests always set this
    # explicitly from ChatRequest (whose default is false).
    default=True,
)


def validate_retrieval_backend(value: str) -> RetrievalBackend:
    backend = str(value or "").strip().lower()
    if backend not in SUPPORTED_RETRIEVAL_BACKENDS:
        raise ValueError(
            f"unsupported retrieval backend: {backend}; expected kg or excel_hybrid"
        )
    return backend  # type: ignore[return-value]


def current_retrieval_backend(default: str = "kg") -> RetrievalBackend:
    return validate_retrieval_backend(_backend.get() or default)


def is_web_fallback_enabled() -> bool:
    return bool(_allow_web_fallback.get())


@contextmanager
def request_retrieval_context(
    backend: str,
    *,
    allow_web_fallback: bool = False,
) -> Iterator[None]:
    backend_token = _backend.set(validate_retrieval_backend(backend))
    web_token = _allow_web_fallback.set(bool(allow_web_fallback))
    try:
        yield
    finally:
        _allow_web_fallback.reset(web_token)
        _backend.reset(backend_token)
