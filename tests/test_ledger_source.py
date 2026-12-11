"""TrinoSource tests against a fake DB-API connection. No cluster."""

import pytest

from src.utils.ledger_source import TrinoSource

ENVIRON = {"TRINO_HOST": "localhost", "TRINO_PORT": "8080", "TRINO_USER": "researcher"}


class FakeCursor:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.executed: list = []
        self.description = [("measurement_id",), ("iso3_code",)]
        self.query_id = "query-1"
        self.stats = {"queryId": "query-1", "elapsedTimeMillis": 2500}

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if self.fail:
            raise RuntimeError("query failed")

    def fetchall(self):
        return [[1, "QQA"], [2, "QQB"]]


class FakeConnection:
    def __init__(self, fail: bool) -> None:
        self.cursor_ = FakeCursor(fail)
        self.closed = False

    def cursor(self):
        return self.cursor_

    def close(self):
        self.closed = True


class FakeConnect:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list = []
        self.connections: list = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        connection = FakeConnection(self.fail)
        self.connections.append(connection)
        return connection


def test_trino_source_tags_the_query_and_returns_rows_with_stats():
    connect = FakeConnect()
    source = TrinoSource.from_environ(ENVIRON, connect=connect)

    result = source.fetch("SELECT ?", ["2.0.2"], build_id="20261210T171500Z-abc1234")

    assert len(connect.calls) == 1
    kwargs = connect.calls[0]
    assert kwargs["host"] == "localhost"
    assert kwargs["port"] == 8080
    assert kwargs["user"] == "researcher"
    assert kwargs["source"] == "gigameter-build-ledger"
    assert kwargs["client_tags"] == ["20261210T171500Z-abc1234"]
    assert kwargs["max_attempts"] == 1
    assert kwargs["timezone"] == "UTC"
    assert connect.connections[0].cursor_.executed == [("SELECT ?", ["2.0.2"])]
    assert connect.connections[0].closed
    assert result.frame.to_dict("records") == [
        {"measurement_id": 1, "iso3_code": "QQA"},
        {"measurement_id": 2, "iso3_code": "QQB"},
    ]
    assert result.stats.query_id == "query-1"
    assert result.stats.trino_elapsed_s == 2.5
    assert result.stats.download_s >= 0


@pytest.mark.parametrize(
    ("wall_s", "download_s"), [(4.0, 1.5), (1.0, 0.0)], ids=["transfer overhead", "no overhead"]
)
def test_download_time_is_wall_time_beyond_trino_elapsed_time(wall_s, download_s):
    readings = iter([100.0, 100.0 + wall_s])
    source = TrinoSource(
        host="localhost",
        port=8080,
        user="researcher",
        connect=FakeConnect(),
        monotonic=lambda: next(readings),
    )

    stats = source.fetch("SELECT 1", [], build_id="20261210T171500Z-abc1234").stats

    assert stats.trino_elapsed_s == 2.5
    assert stats.download_s == download_s


def test_trino_source_does_not_retry_a_failed_query():
    connect = FakeConnect(fail=True)
    source = TrinoSource.from_environ(ENVIRON, connect=connect)

    with pytest.raises(RuntimeError, match="query failed"):
        source.fetch("SELECT 1", [], build_id="20261210T171500Z-abc1234")

    assert len(connect.calls) == 1
    assert len(connect.connections[0].cursor_.executed) == 1
    assert connect.connections[0].closed
