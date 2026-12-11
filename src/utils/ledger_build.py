"""
Module: src/utils/ledger_build.py
Purpose: Build one immutable ledger per country from a single all-country
         query, check it against an all-country coverage query, merge the
         official pins, and move each country's LATEST.

Usage:
    gigameter-build-ledger [--country XXX]
    python -m src.utils.ledger_build [--country XXX]
"""

import argparse
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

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
from src.utils.ledger_schema import LedgerContractError, cast_to_ledger_schema
from src.utils.ledger_source import LedgerSource, TrinoSource
from src.utils.ledger_store import LEDGER_DIR_ENV, Build, LedgerNotFoundError, resolve_ledger

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_all.sql"
COVERAGE_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_coverage.sql"
COVERAGE_COUNTS = ("rows_total", "rows_with_coords", "schools_any", "schools_with_coords")
MIN_APP_VERSION = "2.0.2"
VERSION_PREFIX = re.compile(r"^[0-9]+(\.[0-9]+)*")
MANIFEST_VERSION = 1
SORT_KEY = "created_timestamp"
PIN_COLUMNS = ("latitude", "longitude")
REQUIRED_ENVIRONMENT = (
    "TRINO_HOST",
    "TRINO_PORT",
    "TRINO_USER",
    "GIGAMETER_LEDGER_DIR",
    "API_PROFILE_FILE_PATH",
    "API_SHARE_NAME",
    "API_SCHEMA_NAME",
)


@dataclass(frozen=True)
class GitState:
    """The commit the build runs from."""

    commit: str
    short_sha: str


@dataclass(frozen=True)
class RunSummary:
    """Outcome of one build run."""

    build_id: str
    data_as_of: str
    built: Dict[str, Path]
    failed: Dict[str, str]
    skipped: Dict[str, str]
    rows_null_iso3: int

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
                f"rows_null_iso3: {self.rows_null_iso3} rows have a null iso3_code "
                "and belong to no country"
            )
        if not self.built:
            lines.append("No country was built.")
        return "\n".join(lines)


def make_build_id(started: datetime, git: GitState) -> str:
    """Name a build by its UTC start time and the git short sha."""
    return f"{started:%Y%m%dT%H%M%SZ}-{git.short_sha}"


def _utc_text(moment: datetime) -> str:
    """A UTC datetime as the manifest writes it, to the second with a `Z`."""
    return f"{moment:%Y-%m-%dT%H:%M:%SZ}"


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
    when it has no LATEST or its LATEST names a missing build, which is warned.
    """
    try:
        return resolve_ledger(iso3, environ={LEDGER_DIR_ENV: str(ledger_root)})
    except LedgerNotFoundError as exc:
        if (ledger_root / iso3 / "LATEST").is_file():
            logger.warning("%s: no previous build to compare against: %s", iso3, exc)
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
    Changes since the country's previous LATEST, all null on its first build.

    `rows_vs_previous` is this build's row count minus the previous build's,
    so a drop is negative and logged as a warning naming the previous build.
    """
    if previous is None:
        return dict.fromkeys(
            ("rows_vs_previous", "pins_moved", "pins_added", "pins_removed", "previous_build_id")
        )
    rows_vs_previous = row_count - int(previous.manifest["ledger"]["rows"])
    if rows_vs_previous < 0:
        logger.warning(
            "%s: %d fewer rows than the previous LATEST, build %s",
            iso3,
            -rows_vs_previous,
            previous.build_id,
        )
    pin_changes = _count_pin_changes(pd.read_parquet(previous.pins_path), snapshot)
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
    """The country folder each row belongs to."""
    return frame["iso3_code"].str.strip().str.upper()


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
    ledger: pa.Table,
    pins_parquet: bytes,
    manifest: Dict[str, Any],
) -> Path:
    """Write the build to a temporary folder, then rename it into place."""
    country_dir.mkdir(parents=True, exist_ok=True)
    staging = country_dir / f".{build_id}.tmp"
    staging.mkdir()
    pq.write_table(ledger, staging / "ledger.parquet")
    (staging / "pins.parquet").write_bytes(pins_parquet)
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    final = country_dir / build_id
    os.rename(staging, final)
    return final


def _point_latest(country_dir: Path, build_id: str) -> None:
    """Replace LATEST by atomic rename."""
    staging = country_dir / ".LATEST.tmp"
    staging.write_text(build_id + "\n")
    os.replace(staging, country_dir / "LATEST")


def build_ledgers(
    *,
    source: LedgerSource,
    delta_store: PinsStore,
    ledger_root: Path,
    clock: Callable[[], datetime],
    git: GitState,
    country: Optional[str] = None,
) -> RunSummary:
    """
    Build a ledger, pins snapshot, and manifest for every country from one
    ledger query, with coverage by month_utc from one coverage query.

    Args:
        source: Runs the all-country ledger and coverage queries.
        delta_store: Reads each country's pins and Delta table version.
        ledger_root: Folder holding one `{ISO3}/` folder per country.
        clock: Returns the current UTC time; its first reading is the build start.
        git: The commit the build runs from.
        country: Build only this ISO3 code from the all-country result.

    Returns:
        The shared build_id, the data_as_of cutoff, the build folder of every
        country built, the reason for every country that failed its checks
        or had no usable pins table, every coverage-query country with no
        rows with coordinates, and the count of rows with a null iso3_code.
        A failed or skipped country gets no build folder and keeps its LATEST.
        Each manifest's warnings compare against the country's previous LATEST.

    Raises:
        DeltaUnavailableError: Delta Sharing is unreachable or refuses the
            credentials. Every country's pins load before any build is
            written, so nothing is written and no LATEST moves.
    """
    started = clock().replace(microsecond=0)
    build_id = make_build_id(started, git)
    data_as_of = _utc_text(started)
    params = [MIN_APP_VERSION, f"{started:%Y-%m-%d %H:%M:%S} UTC"]
    result = source.fetch(LEDGER_SQL.read_text(), params, build_id=build_id)
    coverage_sql = COVERAGE_SQL.read_bytes()
    coverage = source.fetch(coverage_sql.decode(), params, build_id=build_id)
    coverage_query = {
        "file": COVERAGE_SQL.relative_to(REPO_ROOT).as_posix(),
        "sha256": hashlib.sha256(coverage_sql).hexdigest(),
        "query_id": coverage.stats.query_id,
        "trino_elapsed_s": coverage.stats.trino_elapsed_s,
    }
    coverage_by_country = _coverage_by_country(coverage.frame)
    frame = result.frame
    rows_null_iso3 = int(frame["iso3_code"].isna().sum())
    if rows_null_iso3:
        logger.warning("%d rows have a null iso3_code and belong to no country", rows_null_iso3)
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
        pins_parquet = country_pins.snapshot.to_parquet(index=False)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "build_id": build_id,
            "country_iso3": iso3,
            "data_as_of": data_as_of,
            "min_app_version": MIN_APP_VERSION,
            "coverage_query": coverage_query,
            "pins": {
                "delta_table_version": country_pins.delta_table_version,
                "pulled_at": country_pins.pulled_at,
                "rows": len(country_pins.snapshot),
                "sha256": hashlib.sha256(pins_parquet).hexdigest(),
                "warnings": _pin_warnings(country_pins.snapshot),
            },
            "ledger": {"rows": ledger.num_rows},
            "coverage_by_month": coverage_by_month,
            "warnings": {
                **pin_gaps,
                **_count_row_warnings(ledger_frame, iso3),
                **_compare_with_previous(
                    _previous_build(ledger_root, iso3),
                    ledger.num_rows,
                    country_pins.snapshot,
                    iso3,
                ),
            },
        }
        built[iso3] = _write_build(ledger_root / iso3, build_id, ledger, pins_parquet, manifest)

    for iso3 in built:
        _point_latest(ledger_root / iso3, build_id)
    return RunSummary(
        build_id=build_id,
        data_as_of=data_as_of,
        built=built,
        failed=failed,
        skipped=skipped,
        rows_null_iso3=rows_null_iso3,
    )


def missing_environment(environ: Mapping[str, str]) -> List[str]:
    """Names of required variables that are unset or empty."""
    return [name for name in REQUIRED_ENVIRONMENT if not environ.get(name)]


def read_git_state(repo_root: Path = REPO_ROOT) -> GitState:
    """The commit checked out in `repo_root`."""

    def rev_parse(*args: str) -> str:
        return subprocess.run(
            ["git", "rev-parse", *args, "HEAD"],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    return GitState(commit=rev_parse(), short_sha=rev_parse("--short"))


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
        )
    except DeltaUnavailableError as exc:
        print(f"Run failed; nothing was written and no LATEST moved: {exc}", file=sys.stderr)
        return 1
    print(summary.report())
    return summary.exit_status


if __name__ == "__main__":
    sys.exit(main())
