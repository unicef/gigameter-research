"""
Module: src/utils/ledger_pins.py
Purpose: The Delta store the ledger build reads official pins through. It
         adds the Delta table version to the gigaspatial store and classifies
         Delta failures into ones that stop the run and ones that skip a
         country.

Usage:
    store = DeltaPinsStore.from_environ(os.environ)
    version = store.table_version("XXX")
    pins = store.load_table("XXX")
"""

from contextlib import contextmanager
from typing import Any, Callable, Iterator, Mapping, Optional, Protocol

import pandas as pd
import requests

VERSION_UNSUPPORTED_STATUSES = (404, 405, 501)


class DeltaUnavailableError(RuntimeError):
    """Delta Sharing is unreachable or refuses the credentials; the run stops."""


class PinsTableMissingError(LookupError):
    """The share has no table for this country; the country is skipped."""


class PinsStore(Protocol):
    """Reads one country's pins table and its Delta table version for a build."""

    def table_version(self, table_name: str) -> Optional[int]:
        ...

    def load_table(self, table_name: str) -> pd.DataFrame:
        ...


def _http_status(exc: Exception) -> Optional[int]:
    """The HTTP status of a `requests` error, or None for any other error."""
    if not isinstance(exc, requests.HTTPError):
        return None
    return getattr(exc.response, "status_code", None)


def _classify_delta_error(exc: Exception, table_name: str) -> Optional[Exception]:
    """The build's error for a Delta failure, or None when it is not a Delta failure."""
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return DeltaUnavailableError(f"Delta Sharing is unreachable: {exc}")
    if not isinstance(exc, requests.HTTPError):
        return None
    status = _http_status(exc)
    if status == 404:
        return PinsTableMissingError(f"no Delta table {table_name}")
    if status in (401, 403):
        return DeltaUnavailableError(f"Delta Sharing refused the credentials (HTTP {status})")
    return DeltaUnavailableError(f"Delta Sharing failed: {exc}")


@contextmanager
def _classified_delta_failures(table_name: str) -> Iterator[None]:
    """Re-raise Delta failures as `DeltaUnavailableError` or `PinsTableMissingError`."""
    try:
        yield
    except Exception as exc:
        classified = _classify_delta_error(exc, table_name)
        if classified is None:
            raise
        raise classified from exc


class DeltaPinsStore:
    """
    Reads each country's pins table and its Delta table version.

    `table_version` wraps `delta_sharing.get_table_version`, which
    gigaspatial's `load_table` does not expose. Every load bypasses the
    gigaspatial cache, so a retried load reads the table again.
    """

    def __init__(
        self,
        store: Any,
        *,
        get_table_version: Optional[Callable[[str], int]] = None,
    ) -> None:
        """
        Args:
            store: A gigaspatial `DeltaSharingDataStore`.
            get_table_version: Returns a table's version from its share URL.
                Defaults to `delta_sharing.get_table_version`.
        """
        if get_table_version is None:
            import delta_sharing

            get_table_version = delta_sharing.get_table_version
        self._store = store
        self._get_table_version = get_table_version

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> "DeltaPinsStore":
        """Configure from `API_PROFILE_FILE_PATH`, `API_SHARE_NAME`, and `API_SCHEMA_NAME`."""
        from gigaspatial.core.io import DeltaSharingDataStore

        return cls(
            DeltaSharingDataStore(
                profile_file=environ["API_PROFILE_FILE_PATH"],
                share_name=environ["API_SHARE_NAME"],
                schema_name=environ["API_SCHEMA_NAME"],
                enable_cache=False,
            )
        )

    def _table_url(self, table_name: str) -> str:
        """The `<profile>#<share>.<schema>.<table>` URL gigaspatial loads the table from."""
        config = self._store.config
        return f"{config.profile_file}#{config.share_name}.{config.schema_name}.{table_name}"

    def table_version(self, table_name: str) -> Optional[int]:
        """
        The table's current Delta version, or None when the server reports none.

        A server reports none when it sends no version header (`delta_sharing`
        raises a plain `LookupError`) or does not serve the version endpoint
        (HTTP 404, 405, or 501). A 404 may also mean the table is missing;
        `load_table` tells the two apart.

        Raises:
            DeltaUnavailableError: Delta Sharing is unreachable or refuses the credentials.
        """
        with _classified_delta_failures(table_name):
            try:
                return int(self._get_table_version(self._table_url(table_name)))
            except (KeyError, IndexError):
                raise
            except LookupError:
                return None
            except requests.HTTPError as exc:
                if _http_status(exc) in VERSION_UNSUPPORTED_STATUSES:
                    return None
                raise

    def load_table(self, table_name: str) -> pd.DataFrame:
        """
        The table as Delta holds it, read afresh.

        Raises:
            DeltaUnavailableError: Delta Sharing is unreachable or refuses the credentials.
            PinsTableMissingError: The share has no such table.
        """
        with _classified_delta_failures(table_name):
            return self._store.load_table(table_name, use_cache=False)
