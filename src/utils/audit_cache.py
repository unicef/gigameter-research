"""
Module: src/utils/audit_cache.py
Purpose: The dashboard's shared store of built audits. Free of Streamlit so
         its locking and eviction are unit-tested.

An uncached audit of a large build takes minutes, so audits live in named
pools, each with its own entry limit and idle expiry: a slice evicts only
other slices, never a full-build audit. One build runs at a time across the
process, and `peek` never waits on it.

Usage:
    cache = AuditCache({"full": PoolLimits(4, 12 * 3600), "slice": PoolLimits(2, 2 * 3600)})
    audit = cache.peek(key)                                   # never builds
    audit = cache.get_or_build(key, build_audit, pool="full")
"""

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, Hashable, Mapping, Optional, Tuple, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class PoolLimits:
    """A pool's entry limit, and how long an entry may go unused before it expires."""

    max_entries: int
    idle_ttl_s: float


class AuditCache:
    """
    Built audits in least-recently-used pools.

    The build lock serialises builds. The state lock guards the pools and is
    held only for dictionary reads and writes, never during a build, so a
    rerun on a cached audit does not wait for another session's build. Locks
    are taken in the order build lock, then state lock.
    """

    def __init__(self, pools: Mapping[str, PoolLimits], *, clock: Callable[[], float] = time.monotonic) -> None:
        self._limits = dict(pools)
        self._pools: Dict[str, "OrderedDict[Hashable, Tuple[Any, float]]"] = {name: OrderedDict() for name in pools}
        self._clock = clock
        self._build_lock = threading.Lock()
        self._state_lock = threading.Lock()

    def peek(self, key: Hashable) -> Optional[Any]:
        """The cached audit for `key`, renewing its idle time, or None. Never builds."""
        with self._state_lock:
            now = self._clock()
            for name, pool in self._pools.items():
                if key not in pool:
                    continue
                audit, last_used = pool[key]
                if now - last_used >= self._limits[name].idle_ttl_s:
                    del pool[key]
                    return None
                pool[key] = (audit, now)
                pool.move_to_end(key)
                return audit
        return None

    def contains(self, key: Hashable) -> bool:
        """Whether `key` has a live audit, without renewing its idle time."""
        with self._state_lock:
            now = self._clock()
            return any(
                key in pool and now - pool[key][1] < self._limits[name].idle_ttl_s
                for name, pool in self._pools.items()
            )

    def get_or_build(self, key: Hashable, builder: Callable[[], T], *, pool: str) -> T:
        """
        The cached audit for `key`, or the result of `builder` stored in `pool`.

        A session that waited for the build lock looks again before building,
        so two sessions asking for one key build it once. A builder that
        raises stores nothing.

        Raises:
            KeyError: `pool` is not one of the configured pools.
        """
        limits = self._limits[pool]
        cached = self.peek(key)
        if cached is not None:
            return cached
        with self._build_lock:
            cached = self.peek(key)
            if cached is not None:
                return cached
            audit = builder()
            with self._state_lock:
                entries = self._pools[pool]
                entries[key] = (audit, self._clock())
                entries.move_to_end(key)
                while len(entries) > limits.max_entries:
                    entries.popitem(last=False)
            return audit

    def building(self) -> bool:
        """Whether an audit is being built now."""
        return self._build_lock.locked()

    def clear(self) -> None:
        """Drop every cached audit."""
        with self._state_lock:
            for entries in self._pools.values():
                entries.clear()
