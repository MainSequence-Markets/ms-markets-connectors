"""Short-lived sync measurements and request-local, deduplicated lookups."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic

from .markets import all_together

_active: ContextVar[SyncContext | None] = ContextVar("connector_sync", default=None)


class SyncContext:
    """One authorized operation. Use fixed metric names, never user-supplied values.

    Timings are inclusive wall times. Parallel spans can overlap. The deadline
    limits dispatch of additional work, never finalization of an operation.
    """

    def __init__(self, *, timeout: float | None = None):
        self._start = monotonic()
        self._deadline = None if timeout is None else self._start + timeout
        self._lock = Lock()
        self._lookups: dict[Hashable, Future] = {}
        self._counts: Counter[str] = Counter()
        self._seconds: Counter[str] = Counter()

    @contextmanager
    def activate(self) -> Iterator[SyncContext]:
        token = _active.set(self)
        try:
            yield self
        finally:
            _active.reset(token)

    def remaining(self) -> float | None:
        if self._deadline is None:
            return None
        return max(0.0, self._deadline - monotonic())

    def count(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counts[name] += amount

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        start = monotonic()
        try:
            yield
        finally:
            with self._lock:
                self._seconds[name] += monotonic() - start

    def once[T](self, key: Hashable, read: Callable[[], T]) -> T:
        """Share one in-flight read across workers. Never memoize failed reads."""
        with self._lock:
            pending = self._lookups.get(key)
            if pending is None:
                self._lookups[key] = pending = Future()
                leader = True
            else:
                leader = False
        if not leader:
            self.count("lookup_reuse")
            return pending.result(timeout=self.remaining())
        try:
            if self.remaining() == 0:
                raise TimeoutError("Sync deadline exceeded")
            value = read()
        except BaseException as exc:
            with self._lock:
                del self._lookups[key]
            pending.set_exception(exc)
            raise
        pending.set_result(value)
        return value

    def parallel(self, *reads: Callable) -> list:
        if self.remaining() == 0:
            raise TimeoutError("Sync deadline exceeded")
        return all_together(*reads)

    def metrics(self) -> dict:
        with self._lock:
            return {
                "elapsed_ms": round(1000 * (monotonic() - self._start)),
                "counts": dict(self._counts),
                "durations_ms": {k: round(v * 1000) for k, v in self._seconds.items()},
            }


def current_sync() -> SyncContext | None:
    return _active.get()


def counted[T](name: str, function: Callable[..., T], *args, **kwargs) -> T:
    """Count a logical call even when it fails. SDK retries are counted separately by logs."""
    if ctx := current_sync():
        ctx.count(name)
    return function(*args, **kwargs)
