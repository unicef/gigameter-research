"""
Module: src/utils/ledger_build.py
Purpose: Build one immutable ledger per country from a single all-country
         query, merge the official pins, and move each country's LATEST.

Usage:
    gigameter-build-ledger [--country XXX]
    python -m src.utils.ledger_build [--country XXX]
"""

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.utils.data_loader import prepare_schools_frame
from src.utils.ledger_schema import LedgerContractError, cast_to_ledger_schema
from src.utils.ledger_source import LedgerSource, TrinoSource

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_all.sql"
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

    @property
    def exit_status(self) -> int:
        """1 when any country failed its checks, else 0."""
        return 1 if self.failed else 0

    def report(self) -> str:
        """The run summary as printed by the command, one line per country."""
        lines = [f"build_id {self.build_id}, data_as_of {self.data_as_of}"]
        lines += [f"{iso3}: {path}" for iso3, path in self.built.items()]
        lines += [f"{iso3} failed: {reason}" for iso3, reason in self.failed.items()]
        if not self.built:
            lines.append("No country was built.")
        return "\n".join(lines)


def make_build_id(started: datetime, git: GitState) -> str:
    """Name a build by its UTC start time and the git short sha."""
    return f"{started:%Y%m%dT%H%M%SZ}-{git.short_sha}"


def _snapshot_id_column(raw_pins: pd.DataFrame) -> str:
    """Delta's own name for the school ID column."""
    if "giga_id_school" in raw_pins.columns and "school_id_giga" not in raw_pins.columns:
        return "giga_id_school"
    return "school_id_giga"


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


def _write_build(
    country_dir: Path,
    build_id: str,
    ledger: pa.Table,
    pins: pd.DataFrame,
    manifest: Dict[str, Any],
) -> Path:
    """Write the build to a temporary folder, then rename it into place."""
    country_dir.mkdir(parents=True, exist_ok=True)
    staging = country_dir / f".{build_id}.tmp"
    staging.mkdir()
    pq.write_table(ledger, staging / "ledger.parquet")
    pins.to_parquet(staging / "pins.parquet", index=False)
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
    delta_store: Any,
    ledger_root: Path,
    clock: Callable[[], datetime],
    git: GitState,
    country: Optional[str] = None,
) -> RunSummary:
    """
    Build a ledger, pins snapshot, and manifest for every country in one query.

    Args:
        source: Runs the all-country ledger query.
        delta_store: Delta Sharing client with `load_table(iso3)`.
        ledger_root: Folder holding one `{ISO3}/` folder per country.
        clock: Returns the build start as a UTC datetime.
        git: The commit the build runs from.
        country: Build only this ISO3 code from the all-country result.

    Returns:
        The shared build_id, the data_as_of cutoff, the build folder of every
        country built, and the reason for every country that failed its
        checks. A failed country gets no build folder and keeps its LATEST.
    """
    started = clock().replace(microsecond=0)
    build_id = make_build_id(started, git)
    data_as_of = f"{started:%Y-%m-%dT%H:%M:%SZ}"
    result = source.fetch(
        LEDGER_SQL.read_text(),
        [MIN_APP_VERSION, f"{started:%Y-%m-%d %H:%M:%S} UTC"],
        build_id=build_id,
    )
    frame = result.frame
    if country:
        frame = frame[_country_codes(frame) == country.upper()]

    built: Dict[str, Path] = {}
    failed: Dict[str, str] = {}
    for iso3, rows in frame.groupby(_country_codes(frame), sort=True):
        raw_pins = delta_store.load_table(iso3)
        govt_pins = prepare_schools_frame(raw_pins)
        pins_snapshot = raw_pins[
            [_snapshot_id_column(raw_pins), *PIN_COLUMNS]
        ].reset_index(drop=True)
        try:
            ledger = cast_to_ledger_schema(rows.merge(govt_pins, on="school_id_giga", how="left"))
            _check_ledger(ledger.to_pandas(), iso3=iso3, data_as_of=pd.Timestamp(started))
        except LedgerContractError as exc:
            failed[iso3] = str(exc)
            continue
        ledger = ledger.sort_by(SORT_KEY)
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "build_id": build_id,
            "country_iso3": iso3,
            "data_as_of": data_as_of,
            "min_app_version": MIN_APP_VERSION,
            "ledger": {"rows": ledger.num_rows},
        }
        built[iso3] = _write_build(ledger_root / iso3, build_id, ledger, pins_snapshot, manifest)

    for iso3 in built:
        _point_latest(ledger_root / iso3, build_id)
    return RunSummary(build_id=build_id, data_as_of=data_as_of, built=built, failed=failed)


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


def _delta_store_from_environ(environ: Mapping[str, str]) -> Any:
    from gigaspatial.core.io import DeltaSharingDataStore

    return DeltaSharingDataStore(
        profile_file=environ["API_PROFILE_FILE_PATH"],
        share_name=environ["API_SHARE_NAME"],
        schema_name=environ["API_SCHEMA_NAME"],
    )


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

    summary = build_ledgers(
        source=TrinoSource.from_environ(environ),
        delta_store=_delta_store_from_environ(environ),
        ledger_root=Path(environ["GIGAMETER_LEDGER_DIR"]).expanduser(),
        clock=lambda: datetime.now(timezone.utc),
        git=read_git_state(),
        country=args.country,
    )
    print(summary.report())
    return summary.exit_status


if __name__ == "__main__":
    sys.exit(main())
