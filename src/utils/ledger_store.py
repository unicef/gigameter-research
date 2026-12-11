"""
Module: src/utils/ledger_store.py
Purpose: Find a country's ledger build by LATEST or by an exact build_id.
         Loading stays in `TelemetryLoader`.

Usage:
    build = resolve_ledger("XXX")
    TelemetryLoader(...).load(file_path=build.ledger_path)
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from dotenv import dotenv_values

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER_ROOT = REPO_ROOT / "data" / "spatial_confidence_ledger"
LEDGER_DIR_ENV = "GIGAMETER_LEDGER_DIR"
LEDGER_FILE = "ledger.parquet"
PINS_FILE = "pins.parquet"
MANIFEST_FILE = "manifest.json"
LATEST_FILE = "LATEST"
BUILD_FILES = (LEDGER_FILE, PINS_FILE, MANIFEST_FILE)


class LedgerNotFoundError(FileNotFoundError):
    """No build matches the request under the ledger root."""


@dataclass(frozen=True)
class Build:
    """One country's resolved build: its file paths and parsed manifest."""

    iso3: str
    build_id: str
    ledger_path: Path
    pins_path: Path
    manifest_path: Path
    manifest: Dict[str, Any]


def _configured_dir(environ: Optional[Mapping[str, str]]) -> Optional[str]:
    """`GIGAMETER_LEDGER_DIR` from `environ`, or the process environment then `.env`."""
    if environ is not None:
        return environ.get(LEDGER_DIR_ENV) or None
    return os.environ.get(LEDGER_DIR_ENV) or dotenv_values(REPO_ROOT / ".env").get(LEDGER_DIR_ENV) or None


def _locate(environ: Optional[Mapping[str, str]]) -> Tuple[Path, str]:
    """The ledger root and a label naming where it came from, for error messages."""
    configured = _configured_dir(environ)
    if configured:
        root = Path(configured).expanduser()
        return root, f"{root} (from {LEDGER_DIR_ENV})"
    return DEFAULT_LEDGER_ROOT, f"{DEFAULT_LEDGER_ROOT} ({LEDGER_DIR_ENV} is unset; using the repository default)"


def _require_root(environ: Optional[Mapping[str, str]]) -> Tuple[Path, str]:
    """`_locate`, raising the "no ledgers" error when the root is not a folder."""
    root, root_label = _locate(environ)
    if not root.is_dir():
        raise LedgerNotFoundError(f"No ledgers: {root_label} is not a folder.")
    return root, root_label


def _is_build(build_dir: Path) -> bool:
    """
    Whether `build_dir` holds a ledger, pins snapshot, and manifest. A hidden
    folder is a build still being written and never counts.
    """
    if build_dir.name.startswith("."):
        return False
    return all((build_dir / name).is_file() for name in BUILD_FILES)


def _read_latest(country_dir: Path) -> Optional[str]:
    """The build_id in the country's LATEST, or None when there is no LATEST."""
    latest = country_dir / LATEST_FILE
    return latest.read_text().strip() if latest.is_file() else None


def ledger_root(*, environ: Optional[Mapping[str, str]] = None) -> Path:
    """
    The folder holding one `{ISO3}/` folder per country.

    Args:
        environ: Environment variables. Defaults to the process environment,
            then the repository `.env`.

    Returns:
        `GIGAMETER_LEDGER_DIR`, or `data/spatial_confidence_ledger` under the
        repository root, resolved from the package location, when it is unset
        or empty.
    """
    return _locate(environ)[0]


def list_countries(*, environ: Optional[Mapping[str, str]] = None) -> List[str]:
    """
    Every country whose LATEST points at an existing build.

    Args:
        environ: Environment variables, as for `ledger_root`.

    Returns:
        The ISO3 folder names, sorted.

    Raises:
        LedgerNotFoundError: The root is missing or no country has a valid
            LATEST.
    """
    root, root_label = _require_root(environ)
    countries = []
    for country_dir in sorted(root.iterdir()):
        build_id = _read_latest(country_dir) if country_dir.is_dir() else None
        if build_id and _is_build(country_dir / build_id):
            countries.append(country_dir.name)
    if not countries:
        raise LedgerNotFoundError(f"No ledgers: no country under {root_label} has a valid LATEST.")
    return countries


def resolve_ledger(
    iso3: str,
    build_id: Optional[str] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
) -> Build:
    """
    Find one country's build.

    Args:
        iso3: The country folder name.
        build_id: An exact build to return. Defaults to the build LATEST names.
        environ: Environment variables, as for `ledger_root`.

    Returns:
        The build's ledger, pins, and manifest paths and its parsed manifest.

    Raises:
        LedgerNotFoundError: The root, the country, its LATEST, or the build
            is missing.
    """
    root, root_label = _require_root(environ)
    country_dir = root / iso3
    if not country_dir.is_dir():
        raise LedgerNotFoundError(f"No ledger folder for {iso3} under {root_label}.")
    if build_id is None:
        build_id = _read_latest(country_dir)
        if build_id is None:
            raise LedgerNotFoundError(f"{iso3} has no LATEST under {root_label}.")
        if not build_id or not _is_build(country_dir / build_id):
            raise LedgerNotFoundError(
                f"{iso3} LATEST points at build {build_id!r}, which is missing or incomplete under {root_label}."
            )
    elif not _is_build(country_dir / build_id):
        raise LedgerNotFoundError(f"{iso3} has no build {build_id!r} under {root_label}.")

    build_dir = country_dir / build_id
    manifest_path = build_dir / MANIFEST_FILE
    return Build(
        iso3=iso3,
        build_id=build_id,
        ledger_path=build_dir / LEDGER_FILE,
        pins_path=build_dir / PINS_FILE,
        manifest_path=manifest_path,
        manifest=json.loads(manifest_path.read_text()),
    )
