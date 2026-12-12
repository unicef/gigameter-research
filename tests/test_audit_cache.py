"""Audit cache tests: two pools, idle expiry, one build at a time, and a peek that never waits on a build."""

import threading

import pytest

from src.utils.audit_cache import AuditCache, PoolLimits

FULL, SLICE = "full", "slice"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _cache(full=2, slice_=1, ttl=100.0, clock=None) -> AuditCache:
    return AuditCache(
        {FULL: PoolLimits(max_entries=full, idle_ttl_s=ttl), SLICE: PoolLimits(max_entries=slice_, idle_ttl_s=ttl)},
        clock=clock or Clock(),
    )


def _build(cache: AuditCache, key, pool=FULL):
    return cache.get_or_build(key, lambda: f"audit-{key}", pool=pool)


def test_peek_never_builds():
    cache = _cache()

    assert cache.peek("a") is None
    assert _build(cache, "a") == "audit-a"
    assert cache.peek("a") == "audit-a"


def test_a_cached_key_is_returned_without_building_again():
    cache = _cache()
    calls = []

    for _ in range(2):
        cache.get_or_build("a", lambda: calls.append(1) or "audit", pool=FULL)

    assert calls == [1]


def test_each_pool_drops_its_least_recently_used_entry():
    cache = _cache(full=2)
    _build(cache, "a")
    _build(cache, "b")
    cache.peek("a")

    _build(cache, "c")

    assert cache.peek("b") is None
    assert cache.peek("a") == "audit-a"
    assert cache.peek("c") == "audit-c"


def test_a_slice_never_pushes_out_a_full_build_audit():
    cache = _cache(full=1, slice_=1)
    _build(cache, "full")

    _build(cache, "s1", SLICE)
    _build(cache, "s2", SLICE)

    assert cache.peek("full") == "audit-full"
    assert cache.peek("s1") is None
    assert cache.peek("s2") == "audit-s2"


def test_entries_expire_after_their_idle_time_and_a_hit_renews_it():
    clock = Clock()
    cache = _cache(ttl=10.0, clock=clock)
    _build(cache, "a")

    clock.now = 9.0
    assert cache.peek("a") == "audit-a"
    clock.now = 18.0
    assert cache.peek("a") == "audit-a"
    clock.now = 28.0
    assert cache.peek("a") is None


def test_contains_reports_a_live_entry_without_renewing_it():
    clock = Clock()
    cache = _cache(ttl=10.0, clock=clock)
    _build(cache, "a")

    clock.now = 9.0
    assert cache.contains("a")
    assert not cache.contains("b")
    clock.now = 10.0
    assert not cache.contains("a")


def test_an_unknown_pool_is_rejected():
    with pytest.raises(KeyError):
        _build(_cache(), "a", pool="other")


def test_two_sessions_asking_for_one_key_build_it_once():
    cache = _cache()
    started, release = threading.Event(), threading.Event()
    calls, results = [], []

    def builder():
        calls.append(1)
        started.set()
        release.wait(5)
        return "audit"

    def ask():
        results.append(cache.get_or_build("a", builder, pool=FULL))

    first = threading.Thread(target=ask)
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=ask)
    second.start()
    release.set()
    first.join(5)
    second.join(5)

    assert calls == [1]
    assert results == ["audit", "audit"]


def test_a_failed_build_caches_nothing_and_frees_the_build_lock():
    cache = _cache()

    def fail():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        cache.get_or_build("a", fail, pool=FULL)

    assert not cache.building()
    assert cache.peek("a") is None
    assert _build(cache, "a") == "audit-a"


def test_peek_does_not_wait_while_another_audit_builds():
    cache = _cache()
    _build(cache, "warm")
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)
        return "cold"

    builder = threading.Thread(target=lambda: cache.get_or_build("cold", slow, pool=FULL))
    builder.start()
    assert started.wait(5)

    peeked = []
    reader = threading.Thread(target=lambda: peeked.extend([cache.peek("warm"), cache.peek("cold")]))
    reader.start()
    reader.join(1)

    assert not reader.is_alive()
    assert peeked == ["audit-warm", None]
    assert cache.building()
    release.set()
    builder.join(5)
    assert not cache.building()
    assert cache.peek("cold") == "cold"


def test_clear_drops_every_entry():
    cache = _cache()
    _build(cache, "a")
    _build(cache, "s", SLICE)

    cache.clear()

    assert cache.peek("a") is None
    assert cache.peek("s") is None
