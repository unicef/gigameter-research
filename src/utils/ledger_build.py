"""
Module: src/utils/ledger_build.py
Purpose: Build one immutable ledger per country from a single all-country
         query, check it against an all-country coverage query, merge the
         official pins, and move each country's LATEST.

Usage:
    gigameter-build-ledger [--country XXX] [--allow-dirty]
    python -m src.utils.ledger_build [--country XXX] [--allow-dirty]
"""

import argparse
import hashlib
import importlib.metadata
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.spatial_intelligence.geo import haversine_m
from src.utils.data_loader import PIN_MATCH_M, prepare_schools_frame
from src.utils.ledger_pins import (
    DeltaPinsStore,
    DeltaUnavailableError,
    PinsStore,
    PinsTableMissingError,
)
from src.utils.ledger_manifest import COMPARISON_FIELDS, MANIFEST_VERSION, MONTH_UTC_NOTE
from src.utils.ledger_schema import LedgerContractError, cast_to_ledger_schema, schema_sha256
from src.utils.ledger_source import LedgerSource, SourceResult, TrinoSource
from src.utils.ledger_store import (
    LATEST_FILE,
    LEDGER_DIR_ENV,
    LEDGER_FILE,
    MANIFEST_FILE,
    PINS_FILE,
    Build,
    LedgerNotFoundError,
    resolve_ledger,
)

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_all.sql"
COVERAGE_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_coverage.sql"
COVERAGE_COUNTS = ("rows_total", "rows_with_coords", "schools_any", "schools_with_coords")
WATCHED_FOLDERS = ("sql", "src")
MIN_APP_VERSION = "2.0.2"
VERSION_PREFIX = re.compile(r"^[0-9]+(\.[0-9]+)*")
LOCK_FILE = ".build.lock"
SORT_KEY = "created_timestamp"
PIN_COLUMNS = ("latitude", "longitude")
VERSIONED_DISTRIBUTIONS = {
    "pandas": "pandas",
    "pyarrow": "pyarrow",
    "timezonefinder": "timezonefinder",
    "pytz": "pytz",
    "delta_sharing": "delta-sharing",
    "trino": "trino",
}
NOT_INSTALLED = "not installed"
REQUIRED_ENVIRONMENT = (
    "TRINO_HOST",
    "TRINO_PORT",
    "TRINO_USER",
    "GIGAMETER_LEDGER_DIR",
    "API_PROFILE_FILE_PATH",
    "API_SHARE_NAME",
    "API_SCHEMA_NAME",
)


class BuildRefusedError(RuntimeError):
    """The build did not start: nothing was queried, written, or moved."""


@dataclass(frozen=True)
class GitState:
    """
    The commit the build runs from, and a hash of the uncommitted changes
    under `sql/` and `src/`, None when there are none.
    """

    commit: str
    short_sha: str
    diff_sha256: Optional[str] = None

    @property
    def dirty(self) -> bool:
        """Whether `sql/` or `src/` has uncommitted changes."""
        return self.diff_sha256 is not None


@dataclass(frozen=True)
class RunSummary:
    """Outcome of one build run."""

    build_id: str
    data_as_of: str
    built: Dict[str, Path]
    failed: Dict[str, str]
    skipped: Dict[str, str]
    rows_null_iso3: int
    dirty: bool = False

    @property
    def exit_status(self) -> int:
        """1 when any country failed its checks, else 0. A skipped country does not fail the run."""
        return 1 if self.failed else 0

    def report(self) -> str:
        """The run summary as printed by the command, one line per country."""
        lines = [f"build_id {self.build_id}, data_as_of {self.data_as_of}"]
        lines += [f"{iso3}: {path}" for iso3, path in self.built.items()]
        lines += [f"{iso3} failed: {reason}" for iso3, reason in self.failed.items()]
        lines += [f"{iso3} skipped: {reason}" for iso3, reason in self.skipped.items()]
        if self.rows_null_iso3:
            lines.append(
                f"rows_null_iso3: {self.rows_null_iso3} rows have a null or blank "
                "iso3_code and belong to no country"
            )
        if not self.built:
            lines.append("No country was built.")
        elif self.dirty:
            lines.append("Dirty build: no LATEST moved; name these builds by build_id.")
        return "\n".join(lines)


def make_build_id(started: datetime, git: GitState) -> str:
    """Name a build by its UTC start time and the git short sha, with `-dirty` for a dirty tree."""
    return f"{started:%Y%m%dT%H%M%SZ}-{git.short_sha}" + ("-dirty" if git.dirty else "")


def _git_manifest(git: GitState) -> Dict[str, Any]:
    """The manifest's `git` entry; `diff_sha256` is present only on a dirty build."""
    entry: Dict[str, Any] = {"commit": git.commit, "dirty": git.dirty}
    if git.dirty:
        entry["diff_sha256"] = git.diff_sha256
    return entry


def _utc_text(moment: datetime) -> str:
    """A UTC datetime as the manifest writes it, to the second with a `Z`."""
    return f"{moment:%Y-%m-%dT%H:%M:%SZ}"


def _library_versions() -> Dict[str, str]:
    """
    The manifest's `versions`: Python and each library a build's data or
    local time depends on. A library missing from the environment, such as
    the Trino client when a build runs on another source, is recorded as
    not installed.
    """
    versions = {"python": platform.python_version()}
    for key, distribution in VERSIONED_DISTRIBUTIONS.items():
        try:
            versions[key] = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            versions[key] = NOT_INSTALLED
    return versions


def _query_provenance(path: Path, sql: bytes, result: SourceResult) -> Dict[str, Any]:
    """The SQL file a query ran, its sha256, and the query's Trino ID and elapsed time."""
    return {
        "file": path.relative_to(REPO_ROOT).as_posix(),
        "sha256": hashlib.sha256(sql).hexdigest(),
        "query_id": result.stats.query_id,
        "trino_elapsed_s": result.stats.trino_elapsed_s,
    }


def _parquet_bytes(table: pa.Table) -> bytes:
    """`table` as the bytes of a Parquet file."""
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return sink.getvalue().to_pybytes()


def _snapshot_id_column(raw_pins: pd.DataFrame) -> str:
    """Delta's own name for the school ID column."""
    if "giga_id_school" in raw_pins.columns and "school_id_giga" not in raw_pins.columns:
        return "giga_id_school"
    return "school_id_giga"


@dataclass(frozen=True)
class _Pins:
    """One country's pins, as loaded from Delta and accepted by the pins contract."""

    snapshot: pd.DataFrame
    govt: pd.DataFrame
    delta_table_version: Optional[int]
    pulled_at: str


def _load_pins(delta_store: PinsStore, iso3: str, clock: Callable[[], datetime]) -> _Pins:
    """
    Load a country's pins between two reads of its Delta table version.

    A version that changes during the load gets one retry. A server that
    reports no version gives a null version and a warning.

    Raises:
        DeltaUnavailableError: Delta Sharing is unreachable or refuses the credentials.
        PinsTableMissingError: The share has no table for `iso3`.
        LedgerContractError: The version changed during both loads, or the
            table breaks the pins contract or has duplicate school IDs.
    """
    for _attempt in range(2):
        before = delta_store.table_version(iso3)
        raw_pins = delta_store.load_table(iso3)
        after = delta_store.table_version(iso3)
        if before == after:
            break
    else:
        raise LedgerContractError(
            f"the Delta table version changed during the pins load twice ({before} to {after})"
        )
    if before is None:
        logger.warning("%s: Delta Sharing reports no table version; recording null", iso3)
    try:
        govt = prepare_schools_frame(raw_pins)
    except ValueError as exc:
        raise LedgerContractError(f"pins contract: {exc}") from exc
    id_column = _snapshot_id_column(raw_pins)
    snapshot = raw_pins[[id_column, *PIN_COLUMNS]].reset_index(drop=True)
    duplicated = int(snapshot[id_column].dropna().duplicated(keep=False).sum())
    if duplicated:
        raise LedgerContractError(f"pins.parquet: {duplicated} rows share a {id_column}")
    return _Pins(
        snapshot=snapshot,
        govt=govt,
        delta_table_version=before,
        pulled_at=_utc_text(clock()),
    )


def _pin_warnings(snapshot: pd.DataFrame) -> Dict[str, int]:
    """Counts of snapshot pins outside ±90 / ±180 and at exactly (0, 0)."""
    latitude = pd.to_numeric(snapshot["latitude"], errors="coerce")
    longitude = pd.to_numeric(snapshot["longitude"], errors="coerce")
    return {
        "out_of_range": int(((latitude.abs() > 90) | (longitude.abs() > 180)).sum()),
        "zero_zero": int(((latitude == 0) & (longitude == 0)).sum()),
    }


def _rows_without_pin(ledger: pd.DataFrame) -> pd.Series:
    """Whether each ledger row lacks a govt latitude or longitude."""
    return ledger["govt_latitude"].isna() | ledger["govt_longitude"].isna()


def _count_pin_gaps(ledger: pd.DataFrame, iso3: str) -> Dict[str, int]:
    """Count the schools and rows of `ledger` without a govt pin, and warn when any."""
    no_pin = _rows_without_pin(ledger)
    gaps = {
        "schools_without_pin": int(ledger.loc[no_pin, "school_id_giga"].nunique()),
        "rows_without_pin": int(no_pin.sum()),
    }
    if gaps["rows_without_pin"]:
        logger.warning(
            "%s: %d schools (%d rows) have no pin and get null govt pins",
            iso3,
            gaps["schools_without_pin"],
            gaps["rows_without_pin"],
        )
    return gaps


def _count_row_warnings(ledger: pd.DataFrame, iso3: str) -> Dict[str, int]:
    """Count the rows with a null device_id and with detected coordinates of exactly (0, 0)."""
    counts = {
        "null_device_id_rows": int(ledger["device_id"].isna().sum()),
        "zero_zero_rows": int(
            ((ledger["detected_latitude"] == 0) & (ledger["detected_longitude"] == 0)).sum()
        ),
    }
    if counts["null_device_id_rows"]:
        logger.warning("%s: %d rows have a null device_id", iso3, counts["null_device_id_rows"])
    if counts["zero_zero_rows"]:
        logger.warning(
            "%s: %d rows have detected coordinates of exactly (0, 0)", iso3, counts["zero_zero_rows"]
        )
    return counts


def _previous_build(ledger_root: Path, iso3: str) -> Optional[Build]:
    """
    The build the country's LATEST names before this run moves it, or None
    when it has no LATEST, or its LATEST or manifest is unreadable or names a
    missing build, which is warned.
    """
    latest = ledger_root / iso3 / LATEST_FILE
    try:
        return resolve_ledger(iso3, environ={LEDGER_DIR_ENV: str(ledger_root)})
    except LedgerNotFoundError as exc:
        if latest.is_file():
            logger.warning("%s: no previous build to compare against: %s", iso3, exc)
    except (OSError, ValueError) as exc:
        logger.warning(
            "%s: the build %s names is unreadable, so nothing is compared against it: %s",
            iso3,
            latest,
            exc,
        )
    return None


def _pins_by_school(snapshot: pd.DataFrame) -> pd.DataFrame:
    """A pins snapshot's govt pins indexed by school ID, without schools lacking an ID."""
    pins = prepare_schools_frame(snapshot)
    return pins.dropna(subset=["school_id_giga"]).set_index("school_id_giga")


def _count_pin_changes(previous: pd.DataFrame, current: pd.DataFrame) -> Dict[str, int]:
    """
    Count the schools in both snapshots whose pin moved more than
    `PIN_MATCH_M`, and the schools added to or removed from the snapshot.
    """
    before, after = _pins_by_school(previous), _pins_by_school(current)
    kept = before.index.intersection(after.index)
    distance = haversine_m(
        before.loc[kept, "govt_latitude"],
        before.loc[kept, "govt_longitude"],
        after.loc[kept, "govt_latitude"],
        after.loc[kept, "govt_longitude"],
    )
    return {
        "pins_moved": int((np.asarray(distance) > PIN_MATCH_M).sum()),
        "pins_added": len(after.index.difference(before.index)),
        "pins_removed": len(before.index.difference(after.index)),
    }


def _compare_with_previous(
    previous: Optional[Build], row_count: int, snapshot: pd.DataFrame, iso3: str
) -> Dict[str, Any]:
    """
    Changes since the country's previous LATEST, all null on its first build
    and when the previous build's row count or pins snapshot is unreadable,
    which is warned.

    `rows_vs_previous` is this build's row count minus the previous build's,
    so a drop is negative and logged as a warning naming the previous build.
    """
    if previous is not None:
        try:
            previous_rows = int(previous.manifest["ledger"]["rows"])
            pin_changes = _count_pin_changes(pd.read_parquet(previous.pins_path), snapshot)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            logger.warning(
                "%s: previous build %s is unreadable, so nothing is compared against it: %s",
                iso3,
                previous.build_id,
                exc,
            )
            previous = None
    if previous is None:
        return dict.fromkeys(COMPARISON_FIELDS)
    rows_vs_previous = row_count - previous_rows
    if rows_vs_previous < 0:
        logger.warning(
            "%s: %d fewer rows than the previous LATEST, build %s",
            iso3,
            -rows_vs_previous,
            previous.build_id,
        )
    if any(pin_changes.values()):
        logger.warning(
            "%s: since build %s, %d pins moved more than %s m, %d were added, and %d removed",
            iso3,
            previous.build_id,
            pin_changes["pins_moved"],
            PIN_MATCH_M,
            pin_changes["pins_added"],
            pin_changes["pins_removed"],
        )
    return {
        "rows_vs_previous": rows_vs_previous,
        **pin_changes,
        "previous_build_id": previous.build_id,
    }


def _version_key(version: Any) -> Optional[Tuple[int, ...]]:
    """The integer array the SQL compares app versions by, or None if unparseable."""
    match = VERSION_PREFIX.match(version) if isinstance(version, str) else None
    return tuple(int(part) for part in match.group(0).split(".")) if match else None


def _country_codes(frame: pd.DataFrame) -> pd.Series:
    """The country folder each row belongs to, null for a null or blank iso3_code."""
    codes = frame["iso3_code"].str.strip().str.upper()
    return codes.mask(codes == "")


def _check_ledger(ledger: pd.DataFrame, *, iso3: str, data_as_of: pd.Timestamp) -> None:
    """
    Raise `LedgerContractError` naming the first ledger check `ledger` fails.

    Args:
        ledger: One country's rows, already cast to the declared schema.
        iso3: The country folder the rows are built into.
        data_as_of: The build's cutoff; every row must be written before it.
    """
    duplicated = int(ledger["measurement_id"].duplicated(keep=False).sum())
    if duplicated:
        raise LedgerContractError(f"{duplicated} rows share a measurement_id")
    for column, limit in (("detected_latitude", 90), ("detected_longitude", 180)):
        nulls = int(ledger[column].isna().sum())
        if nulls:
            raise LedgerContractError(f"{nulls} rows have a null {column}")
        outside = int((ledger[column].abs() > limit).sum())
        if outside:
            raise LedgerContractError(f"{outside} rows have a {column} outside ±{limit}")
    min_version = _version_key(MIN_APP_VERSION)
    versions = [_version_key(version) for version in ledger["app_version"]]
    too_old = sum(version is None or version < min_version for version in versions)
    if too_old:
        raise LedgerContractError(
            f"{too_old} rows have an app_version below {MIN_APP_VERSION} or not parseable"
        )
    created = ledger["created_timestamp"]
    nulls = int(created.isna().sum())
    if nulls:
        raise LedgerContractError(f"{nulls} rows have a null created_timestamp")
    late = int((created >= data_as_of).sum())
    if late:
        raise LedgerContractError(f"{late} rows have a created_timestamp at or after data_as_of")
    foreign = int((ledger["iso3_code"] != iso3).sum())
    if foreign:
        raise LedgerContractError(f"{foreign} rows have an iso3_code other than {iso3}")
    if _rows_without_pin(ledger).all():
        raise LedgerContractError(
            "no row has a govt pin; a ledger is never written with all-null pins"
        )


def _coverage_by_country(coverage: pd.DataFrame) -> Dict[str, List[Dict[str, Any]]]:
    """
    The coverage query's rows as manifest `coverage_by_month` entries, per
    country in month order. `month_utc` is a UTC calendar month, for coverage
    and provenance only, never an analysis window.
    """
    ordered = coverage.sort_values("month_utc")
    return {
        iso3: [
            {"month_utc": str(row["month_utc"]), **{name: int(row[name]) for name in COVERAGE_COUNTS}}
            for row in rows.to_dict("records")
        ]
        for iso3, rows in ordered.groupby(_country_codes(ordered), sort=True)
    }


def _ledger_counts_by_month(ledger: pd.DataFrame) -> Dict[str, Tuple[int, int]]:
    """The ledger's rows and distinct schools per month_utc."""
    months = ledger["created_timestamp"].dt.strftime("%Y-%m")
    rows = months.value_counts()
    schools = ledger.groupby(months)["school_id_giga"].nunique()
    return {month: (int(rows[month]), int(schools[month])) for month in rows.index}


def _check_coverage(
    ledger_counts: Mapping[str, Tuple[int, int]], coverage_by_month: List[Dict[str, Any]]
) -> None:
    """
    Raise `LedgerContractError` when the ledger's rows or distinct schools in
    any month_utc differ from the coverage query's `rows_with_coords` or
    `schools_with_coords`.

    Args:
        ledger_counts: The ledger's rows and distinct schools per month_utc;
            empty for a country the ledger query did not return.
        coverage_by_month: The country's manifest `coverage_by_month` entries.
    """
    expected = {
        entry["month_utc"]: (entry["rows_with_coords"], entry["schools_with_coords"])
        for entry in coverage_by_month
    }
    differences = []
    for month in sorted(set(ledger_counts) | set(expected)):
        ledger_rows, ledger_schools = ledger_counts.get(month, (0, 0))
        query_rows, query_schools = expected.get(month, (0, 0))
        if (ledger_rows, ledger_schools) != (query_rows, query_schools):
            differences.append(
                f"{month}: ledger {ledger_rows} rows and {ledger_schools} schools, "
                f"coverage query {query_rows} and {query_schools}"
            )
    if differences:
        raise LedgerContractError(
            "ledger disagrees with the coverage query's rows_with_coords and "
            "schools_with_coords per month_utc (" + "; ".join(differences) + "). "
            "Coordinates backfilled between the two queries can cause this; rerun the build"
        )


def _write_build(
    country_dir: Path,
    build_id: str,
    ledger_parquet: bytes,
    pins_parquet: bytes,
    manifest: Dict[str, Any],
) -> Path:
    """
    Write the build to a hidden temporary folder, then rename it into place.
    A failure removes the temporary folder, so no half-written build remains.
    """
    country_dir.mkdir(parents=True, exist_ok=True)
    staging = country_dir / f".{build_id}.tmp"
    staging.mkdir()
    try:
        (staging / LEDGER_FILE).write_bytes(ledger_parquet)
        (staging / PINS_FILE).write_bytes(pins_parquet)
        (staging / MANIFEST_FILE).write_text(json.dumps(manifest, indent=2) + "\n")
        final = country_dir / build_id
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final


def _point_latest(country_dir: Path, build_id: str) -> None:
    """Replace LATEST by atomic rename."""
    staging = country_dir / f".{LATEST_FILE}.tmp"
    staging.write_text(build_id + "\n")
    os.replace(staging, country_dir / LATEST_FILE)


def _is_running(pid: int) -> bool:
    """Whether a process with `pid` runs on this machine."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_refusal(lock: Path) -> str:
    """Why the lock file already at `lock` blocks this build."""
    unreadable = f"{lock} exists but names no PID and build_id; delete it if no build is running"
    try:
        pid_text, held_id = lock.read_text().split()
        pid = int(pid_text)
    except (OSError, ValueError):
        return unreadable
    if pid <= 0:
        return unreadable
    if _is_running(pid):
        return f"another build holds {lock}: PID {pid}, build_id {held_id}; wait for it to finish"
    return (
        f"stale lock {lock}: PID {pid} (build_id {held_id}) is not running on this machine; "
        "delete it if no build is running, then rerun"
    )


@contextmanager
def _build_lock(ledger_root: Path, build_id: str) -> Iterator[None]:
    """
    Hold the lock file at the ledger root, holding this PID and `build_id`,
    for one build. An existing lock refuses the build and is left in place.
    """
    ledger_root.mkdir(parents=True, exist_ok=True)
    lock = ledger_root / LOCK_FILE
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise BuildRefusedError(_lock_refusal(lock)) from None
    with os.fdopen(descriptor, "w") as handle:
        handle.write(f"{os.getpid()}\n{build_id}\n")
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def build_ledgers(
    *,
    source: LedgerSource,
    delta_store: PinsStore,
    ledger_root: Path,
    clock: Callable[[], datetime],
    git: GitState,
    country: Optional[str] = None,
    allow_dirty: bool = False,
) -> RunSummary:
    """
    Build a ledger, pins snapshot, and manifest for every country from one
    ledger query, with coverage by month_utc from one coverage query.

    Args:
        source: Runs the all-country ledger and coverage queries.
        delta_store: Reads each country's pins and Delta table version.
        ledger_root: Folder holding one `{ISO3}/` folder per country.
        clock: Returns the current UTC time; its first reading is the build start.
        git: The commit the build runs from and whether `sql/` or `src/` is dirty.
        country: Build only this ISO3 code from the all-country result.
        allow_dirty: Build from a dirty tree. The build_id ends in `-dirty`
            and no LATEST moves.

    Returns:
        The shared build_id, the data_as_of cutoff, the build folder of every
        country built, the reason for every country that failed its checks
        or had no usable pins table, every coverage-query country with no
        rows with coordinates, and the count of rows with a null or blank
        iso3_code.
        A failed or skipped country gets no build folder and keeps its LATEST.
        Each manifest's warnings compare against the country's previous LATEST.

    Raises:
        BuildRefusedError: `sql/` or `src/` has uncommitted changes and
            `allow_dirty` is false, or another build's lock is at the ledger
            root. Nothing is queried or written, and a lock is never broken.
        DeltaUnavailableError: Delta Sharing is unreachable or refuses the
            credentials. Every country's pins load before any build is
            written, so nothing is written and no LATEST moves.

    Every LATEST moves only after every country's build is in place, so any
    other error while writing leaves every LATEST where it was. The builds
    already renamed into place stay, and no half-written folder remains.
    Each LATEST then moves by its own atomic rename, so a failure among those
    renames leaves some countries on this build and the rest on their previous one.
    """
    if git.dirty and not allow_dirty:
        raise BuildRefusedError(
            "sql/ or src/ has uncommitted changes; commit them, or pass --allow-dirty "
            "for a dirty build that never moves LATEST"
        )
    started = clock().replace(microsecond=0)
    build_id = make_build_id(started, git)
    with _build_lock(ledger_root, build_id):
        return _build_countries(
            source=source,
            delta_store=delta_store,
            ledger_root=ledger_root,
            clock=clock,
            git=git,
            country=country,
            started=started,
            build_id=build_id,
        )


def _build_countries(
    *,
    source: LedgerSource,
    delta_store: PinsStore,
    ledger_root: Path,
    clock: Callable[[], datetime],
    git: GitState,
    country: Optional[str],
    started: datetime,
    build_id: str,
) -> RunSummary:
    """The body of `build_ledgers`, run while holding the build lock."""
    data_as_of = _utc_text(started)
    sql_params = {
        "min_app_version": MIN_APP_VERSION,
        "data_as_of": f"{started:%Y-%m-%d %H:%M:%S} UTC",
    }
    params = [sql_params["min_app_version"], sql_params["data_as_of"]]
    ledger_sql = LEDGER_SQL.read_bytes()
    result = source.fetch(ledger_sql.decode(), params, build_id=build_id)
    coverage_sql = COVERAGE_SQL.read_bytes()
    coverage = source.fetch(coverage_sql.decode(), params, build_id=build_id)
    ledger_query = _query_provenance(LEDGER_SQL, ledger_sql, result)
    run_provenance = {
        "sql": {"file": ledger_query["file"], "sha256": ledger_query["sha256"], "params": sql_params},
        "source": {
            "kind": source.kind,
            "query_id": ledger_query["query_id"],
            "trino_elapsed_s": ledger_query["trino_elapsed_s"],
            "download_s": result.stats.download_s,
        },
        "coverage_query": _query_provenance(COVERAGE_SQL, coverage_sql, coverage),
    }
    versions = _library_versions()
    coverage_by_country = _coverage_by_country(coverage.frame)
    frame = result.frame
    rows_null_iso3 = int(_country_codes(frame).isna().sum())
    if rows_null_iso3:
        logger.warning(
            "%d rows have a null or blank iso3_code and belong to no country", rows_null_iso3
        )
    wanted = country.upper() if country else None
    if wanted:
        frame = frame[_country_codes(frame) == wanted]

    countries = {iso3: rows for iso3, rows in frame.groupby(_country_codes(frame), sort=True)}
    failed: Dict[str, str] = {}
    skipped: Dict[str, str] = {}
    for iso3 in sorted(set(coverage_by_country) - set(countries)):
        if wanted and iso3 != wanted:
            continue
        try:
            _check_coverage({}, coverage_by_country[iso3])
        except LedgerContractError as exc:
            failed[iso3] = str(exc)
        else:
            skipped[iso3] = "no rows with coordinates"

    pins: Dict[str, _Pins] = {}
    for iso3 in countries:
        try:
            pins[iso3] = _load_pins(delta_store, iso3, clock)
        except (PinsTableMissingError, LedgerContractError) as exc:
            failed[iso3] = str(exc)

    built: Dict[str, Path] = {}
    for iso3, country_pins in pins.items():
        try:
            ledger = cast_to_ledger_schema(
                countries[iso3].merge(country_pins.govt, on="school_id_giga", how="left")
            )
            ledger_frame = ledger.to_pandas()
            _check_ledger(ledger_frame, iso3=iso3, data_as_of=pd.Timestamp(started))
            coverage_by_month = coverage_by_country.get(iso3, [])
            _check_coverage(_ledger_counts_by_month(ledger_frame), coverage_by_month)
        except LedgerContractError as exc:
            failed[iso3] = str(exc)
            continue
        pin_gaps = _count_pin_gaps(ledger_frame, iso3)
        ledger = ledger.sort_by(SORT_KEY)
        ledger_parquet = _parquet_bytes(ledger)
        pins_parquet = country_pins.snapshot.to_parquet(index=False)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "build_id": build_id,
            "country_iso3": iso3,
            "data_as_of": data_as_of,
            "min_app_version": MIN_APP_VERSION,
            "git": _git_manifest(git),
            **run_provenance,
            "pins": {
                "delta_table_version": country_pins.delta_table_version,
                "pulled_at": country_pins.pulled_at,
                "rows": len(country_pins.snapshot),
                "sha256": hashlib.sha256(pins_parquet).hexdigest(),
                "warnings": _pin_warnings(country_pins.snapshot),
            },
            "ledger": {
                "rows": ledger.num_rows,
                "sha256": hashlib.sha256(ledger_parquet).hexdigest(),
                "schema_sha256": schema_sha256(),
                "sorted_by": SORT_KEY,
            },
            "coverage_by_month": coverage_by_month,
            "notes": {"month_utc": MONTH_UTC_NOTE},
            "warnings": {
                **pin_gaps,
                **_count_row_warnings(ledger_frame, iso3),
                **_compare_with_previous(
                    _previous_build(ledger_root, iso3),
                    ledger.num_rows,
                    country_pins.snapshot,
                    iso3,
                ),
                "pins_version_unavailable": country_pins.delta_table_version is None,
            },
            "versions": versions,
        }
        built[iso3] = _write_build(
            ledger_root / iso3, build_id, ledger_parquet, pins_parquet, manifest
        )

    if not git.dirty:
        for iso3 in built:
            _point_latest(ledger_root / iso3, build_id)
    return RunSummary(
        build_id=build_id,
        data_as_of=data_as_of,
        built=built,
        failed=failed,
        skipped=skipped,
        rows_null_iso3=rows_null_iso3,
        dirty=git.dirty,
    )


def missing_environment(environ: Mapping[str, str]) -> List[str]:
    """Names of required variables that are unset or empty."""
    return [name for name in REQUIRED_ENVIRONMENT if not environ.get(name)]


def read_git_state(repo_root: Path = REPO_ROOT) -> GitState:
    """
    The commit checked out in `repo_root`, with a sha256 over the diff
    against it and the untracked, non-ignored files under `sql/` and `src/`.
    """

    def run_git(*args: str) -> bytes:
        return subprocess.run(
            ["git", *args], cwd=repo_root, check=True, capture_output=True
        ).stdout

    commit = run_git("rev-parse", "HEAD").decode().strip()
    short_sha = run_git("rev-parse", "--short", "HEAD").decode().strip()
    diff = run_git("diff", "HEAD", "--binary", "--", *WATCHED_FOLDERS)
    untracked = sorted(
        path
        for path in run_git(
            "ls-files", "--others", "--exclude-standard", "-z", "--", *WATCHED_FOLDERS
        ).split(b"\0")
        if path
    )
    if not diff and not untracked:
        return GitState(commit=commit, short_sha=short_sha)
    digest = hashlib.sha256(diff)
    for path in untracked:
        digest.update(b"\0" + path + b"\0" + (repo_root / path.decode()).read_bytes())
    return GitState(commit=commit, short_sha=short_sha, diff_sha256=digest.hexdigest())


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="gigameter-build-ledger",
        description="Build a ledger for every country from one all-country query.",
    )
    parser.add_argument(
        "--country",
        metavar="XXX",
        help="Build only this ISO3 country from the all-country result.",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Build with uncommitted changes under sql/ or src/; the build is "
        "named -dirty and never moves LATEST.",
    )
    return parser.parse_args(argv)


def main(
    argv: Optional[Sequence[str]] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> int:
    """
    Run the ledger build from the command line.

    Args:
        argv: Command-line arguments. Defaults to `sys.argv[1:]`.
        environ: Environment variables. Defaults to the process environment
            after loading the repository `.env`.

    Returns:
        The process exit status.
    """
    args = _parse_args(argv)
    if environ is None:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
        environ = os.environ
    missing = missing_environment(environ)
    if missing:
        print("Missing environment variables: " + ", ".join(missing), file=sys.stderr)
        return 2

    try:
        summary = build_ledgers(
            source=TrinoSource.from_environ(environ),
            delta_store=DeltaPinsStore.from_environ(environ),
            ledger_root=Path(environ["GIGAMETER_LEDGER_DIR"]).expanduser(),
            clock=lambda: datetime.now(timezone.utc),
            git=read_git_state(),
            country=args.country,
            allow_dirty=args.allow_dirty,
        )
    except BuildRefusedError as exc:
        print(f"Build refused: {exc}", file=sys.stderr)
        return 2
    except DeltaUnavailableError as exc:
        print(f"Run failed; nothing was written and no LATEST moved: {exc}", file=sys.stderr)
        return 1
    print(summary.report())
    return summary.exit_status


if __name__ == "__main__":
    sys.exit(main())
