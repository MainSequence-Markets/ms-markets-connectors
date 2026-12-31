"""Bounded reuse of verified public instrument identities within one Markets runtime."""

from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from threading import RLock
from time import monotonic

from .sync_context import current_sync


class InstrumentResolver[T]:
    """Own one per provider and environment. Scope keys by network and identifier.

    Only immutable, verified catalog data belongs here. Version keys must cover
    the current venue terms and configuration. Reads do not extend lifetimes.
    The database still owns uniqueness and conflicting write detection.
    """

    def __init__(self, *, capacity: int = 1024, ttl: float = 60, clock=monotonic):
        if capacity < 1 or not 0 < ttl < float("inf"):
            raise ValueError("Invalid catalog cache bounds")
        self._capacity = capacity
        self._ttl = ttl
        self._clock = clock
        self._cache: OrderedDict[str, tuple[Hashable, float, T]] = OrderedDict()
        self._guard = RLock()
        self._locks: dict[str, tuple[RLock, int]] = {}

    @contextmanager
    def guard(self, identifiers) -> Iterator[None]:
        """Serialize overlapping registrations in deterministic order."""
        keys = sorted(set(identifiers))
        with self._guard:
            locks = []
            for key in keys:
                lock, users = self._locks.get(key, (RLock(), 0))
                self._locks[key] = (lock, users + 1)
                locks.append(lock)
        try:
            with ExitStack() as stack:
                for lock in locks:
                    stack.enter_context(lock)
                yield
        finally:
            with self._guard:
                for key in keys:
                    lock, users = self._locks[key]
                    if users == 1:
                        del self._locks[key]
                    else:
                        self._locks[key] = (lock, users - 1)

    def invalidate(self, identifiers) -> None:
        identifiers = tuple(identifiers)
        with self.guard(identifiers), self._guard:
            for key in identifiers:
                self._cache.pop(key, None)

    def resolve(
        self,
        versions: Mapping[str, Hashable],
        *,
        load_verified: Callable[[list[str]], Mapping[str, T]],
        check_cached: Callable[[Mapping[str, T]], None] | None = None,
        refresh: bool = False,
    ) -> dict[str, T]:
        """Fetch all misses together. Evict on disagreement, never return a partial set."""
        result: dict[str, T] = {}
        with self.guard(versions):
            with self._guard:
                now = self._clock()
                for key, version in versions.items():
                    entry = self._cache.get(key)
                    if entry and not refresh and entry[0] == version and now < entry[1]:
                        result[key] = entry[2]
                        self._cache.move_to_end(key)
                    else:
                        self._cache.pop(key, None)
            missing = [key for key in versions if key not in result]
            if ctx := current_sync():
                ctx.count("instrument_hits", len(result))
                ctx.count("instrument_misses", len(missing))
            try:
                if result and check_cached:
                    check_cached(result.copy())
                loaded = dict(load_verified(missing)) if missing else {}
                if loaded.keys() != set(missing) or any(row is None for row in loaded.values()):
                    raise ValueError("Incomplete instrument resolution")
            except Exception:
                self.invalidate(versions)
                raise
            with self._guard:
                expires = self._clock() + self._ttl
                for key, row in loaded.items():
                    self._cache[key] = (versions[key], expires, row)
                while len(self._cache) > self._capacity:
                    self._cache.popitem(last=False)
            result.update(loaded)
            return result
