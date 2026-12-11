"""
Module: src/utils/ledger_source.py
Purpose: Row sources for the ledger build. A source runs one SQL statement
         with bind parameters and returns the rows plus query statistics.
"""

import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence

import pandas as pd

TRINO_SOURCE_NAME = "gigameter-build-ledger"


@dataclass(frozen=True)
class QueryStats:
    """Statistics for one executed query."""

    query_id: str
    trino_elapsed_s: float
    download_s: float


@dataclass(frozen=True)
class SourceResult:
    """Rows returned by a source, with the statistics of the query."""

    frame: pd.DataFrame
    stats: QueryStats


class LedgerSource(Protocol):
    """Runs one SQL statement with positional `?` parameters."""

    def fetch(self, sql: str, params: Sequence[Any]) -> SourceResult:
        ...


def _trino_connect() -> Callable[..., Any]:
    """The Trino DB-API `connect`, from the optional `build` extra."""
    try:
        from trino.dbapi import connect
    except ImportError as exc:
        raise ImportError(
            "The Trino client is not installed. Install the build extra: "
            "pip install -e '.[build]'"
        ) from exc
    return connect


class TrinoSource:
    """
    Runs ledger queries on the shared Trino cluster.

    Every query is tagged with the source name `gigameter-build-ledger` and
    the build_id as a client tag, runs in a UTC session, and is never
    retried: a failed query fails the run.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        build_id: str,
        connect: Optional[Callable[..., Any]] = None,
    ) -> None:
        """
        Args:
            host: Trino host, usually the port-forward.
            port: Trino port.
            user: Trino user.
            build_id: Tag attached to every query of this build.
            connect: DB-API `connect`. Defaults to `trino.dbapi.connect`.
        """
        self.host = host
        self.port = port
        self.user = user
        self.build_id = build_id
        self._connect = connect

    @classmethod
    def from_environ(
        cls,
        environ: Mapping[str, str],
        *,
        build_id: str,
        connect: Optional[Callable[..., Any]] = None,
    ) -> "TrinoSource":
        """Configure from `TRINO_HOST`, `TRINO_PORT`, and `TRINO_USER`."""
        return cls(
            host=environ["TRINO_HOST"],
            port=int(environ["TRINO_PORT"]),
            user=environ["TRINO_USER"],
            build_id=build_id,
            connect=connect,
        )

    def fetch(self, sql: str, params: Sequence[Any]) -> SourceResult:
        """Run `sql` with positional parameters and download every row."""
        connect = self._connect or _trino_connect()
        connection = connect(
            host=self.host,
            port=self.port,
            user=self.user,
            source=TRINO_SOURCE_NAME,
            client_tags=[self.build_id],
            max_attempts=1,
            timezone="UTC",
        )
        try:
            cursor = connection.cursor()
            cursor.execute(sql, list(params))
            download_started = time.monotonic()
            rows = cursor.fetchall()
            download_s = time.monotonic() - download_started
            columns = [column[0] for column in cursor.description]
            stats = QueryStats(
                query_id=cursor.query_id,
                trino_elapsed_s=cursor.stats["elapsedTimeMillis"] / 1000,
                download_s=download_s,
            )
        finally:
            connection.close()
        return SourceResult(frame=pd.DataFrame(rows, columns=columns), stats=stats)
