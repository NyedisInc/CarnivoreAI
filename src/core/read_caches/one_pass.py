
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Hashable, Iterator, Optional, TypeVar

T = TypeVar("T")

_HELD: ContextVar[Optional[Dict[Hashable, Any]]] = ContextVar("one_pass_answers", default=None)


@contextmanager
def one_pass() -> Iterator[None]:
    if _HELD.get() is not None:
        yield
        return
    token = _HELD.set({})
    try:
        yield
    finally:
        _HELD.reset(token)


def held() -> Optional[Dict[Hashable, Any]]:
    return _HELD.get()


def once(key: Hashable, ask: Callable[[], T]) -> T:
    answers = _HELD.get()
    if answers is None:
        return ask()
    if key not in answers:
        answers[key] = ask()
    return answers[key]
