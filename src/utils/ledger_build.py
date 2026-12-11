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
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import pandas as pd

from src.utils.data_loader import prepare_schools_frame
from src.utils.ledger_source import LedgerSource, TrinoSource

REPO_ROOT = Path(__file__).resolve().parents[2]
LEDGER_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_all.sql"
MIN_APP_VERSION = "2.0.2"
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


def make_build_id(started: datetime, git: GitState) -> str:
    """Name a build by its UTC start time and the git short sha."""
    return f"{started:%Y%m%dT%H%M%SZ}-{git.short_sha}"


def _snapshot_id_column(raw_pins: pd.DataFrame) -> str:
    """Delta's own name for the school ID column."""
    if "giga_id_school" in raw_pins.columns and "school_id_giga" not in raw_pins.columns:
        return "giga_id_school"
    return "school_id_giga"


def _write_build(
    country_dir: Path,
    build_id: str,
    ledger: pd.DataFrame,
    pins: pd.DataFrame,
    manifest: Dict[str, Any],
) -> Path:
    """Write the build to a temporary folder, then rename it into place."""
    country_dir.mkdir(parents=True, exist_ok=True)
    staging = country_dir / f".{build_id}.tmp"
    staging.mkdir()
    ledger.to_parquet(staging / "ledger.parquet", index=False)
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
        The shared build_id, the data_as_of cutoff, and the build folder of
        every country built.
    """
    started = clock().replace(microsecond=0)
    build_id = make_build_id(started, git)
    data_as_of = f"{started:%Y-%m-%dT%H:%M:%SZ}"
    result = source.fetch(
        LEDGER_SQL.read_text(),
        [MIN_APP_VERSION, f"{started:%Y-%m-%d %H:%M:%S} UTC"],
    )
    frame = result.frame
    if country:
        frame = frame[frame["iso3_code"] == country.upper()]

    written: Dict[str, Path] = {}
    for iso3, rows in frame.groupby("iso3_code", sort=True):
        raw_pins = delta_store.load_table(iso3)
        pins = prepare_schools_frame(raw_pins)
        snapshot = raw_pins[[_snapshot_id_column(raw_pins), *PIN_COLUMNS]].reset_index(drop=True)
        ledger = (
            rows.merge(pins, on="school_id_giga", how="left")
            .sort_values(SORT_KEY, kind="stable")
            .reset_index(drop=True)
        )
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "build_id": build_id,
            "country_iso3": iso3,
            "data_as_of": data_as_of,
            "min_app_version": MIN_APP_VERSION,
            "ledger": {"rows": len(ledger)},
        }
        written[iso3] = _write_build(ledger_root / iso3, build_id, ledger, snapshot, manifest)

    for iso3 in written:
        _point_latest(ledger_root / iso3, build_id)
    return RunSummary(build_id=build_id, data_as_of=data_as_of, built=written)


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

    git = read_git_state()
    started = datetime.now(timezone.utc).replace(microsecond=0)
    summary = build_ledgers(
        source=TrinoSource.from_environ(environ, build_id=make_build_id(started, git)),
        delta_store=_delta_store_from_environ(environ),
        ledger_root=Path(environ["GIGAMETER_LEDGER_DIR"]).expanduser(),
        clock=lambda: started,
        git=git,
        country=args.country,
    )
    print(f"build_id {summary.build_id}, data_as_of {summary.data_as_of}")
    for iso3, path in summary.built.items():
        print(f"{iso3}: {path}")
    if not summary.built:
        print("No country was built.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
