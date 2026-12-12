"""
Module: src/utils/dashboard_data.py
Purpose: Data behind the dashboard pages, kept free of Streamlit so it is
         unit-tested: the country index read from each LATEST manifest, and
         slices of one build's ledger by facility-local date and app version.

Usage:
    entries = scan_countries()
    table = index_frame(entries, cached={"XXX"})
    facets = build_facets(ledger_df)
    key = slice_key(facets, (start, end), versions)   # None for the whole build
    sliced = apply_slice(ledger_df, key)
"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import pandas as pd
import pycountry

from src.utils.ledger_store import Build, LedgerNotFoundError, ledger_root, list_countries, resolve_ledger

MISSING_VERSION = "(missing)"
OK_STATUS = "OK"
UNREADABLE_FLAG = "Unreadable"
_COUNTRY_FOLDER = re.compile(r"^[A-Z]{3}$")

SliceKey = Optional[Tuple[date, date, Tuple[str, ...]]]


# -------------------------------------------------------------------
# Country index
# -------------------------------------------------------------------
@dataclass(frozen=True)
class CountryFigures:
    """One build's index figures, all from its manifest. Months are UTC (`month_utc`)."""

    data_as_of: str
    rows_total: int
    rows_with_coords: int
    coverage_pct: Optional[float]
    peak_schools_with_coords: int
    peak_schools_any: int
    latest_month: str
    latest_schools_with_coords: int
    latest_schools_any: int
    first_month: str
    last_month: str
    pins: int
    pin_warnings: int
    schools_without_pin: int
    rows_without_pin: int
    null_device_id_rows: int
    zero_zero_rows: int
    rows_vs_previous: Optional[int]


@dataclass(frozen=True)
class CountryEntry:
    """One country folder: its LATEST build and figures, or the problem that stopped them."""

    iso3: str
    build: Optional[Build]
    figures: Optional[CountryFigures]
    problem: Optional[str]


@dataclass(frozen=True)
class IndexSummary:
    """Totals over the countries whose LATEST build is readable."""

    countries: int
    problems: int
    rows_with_coords: int
    rows_total: int
    coverage_pct: Optional[float]
    pins: int
    data_as_of_min: Optional[str]
    data_as_of_max: Optional[str]


def _pct(part: int, whole: int) -> Optional[float]:
    return 100.0 * part / whole if whole else None


def country_figures(manifest: Mapping[str, Any]) -> CountryFigures:
    """
    Index figures from one manifest.

    Schools are counted per `month_utc`, so a school in two months is in both
    counts and the build-wide distinct count cannot be derived. The figures
    give the peak month and the latest month instead.

    Raises:
        KeyError, TypeError, ValueError: A field is missing or malformed, or
            `coverage_by_month` is empty.
    """
    data_as_of = manifest["data_as_of"]
    months = sorted(manifest["coverage_by_month"], key=lambda month: month["month_utc"])
    if not months:
        raise ValueError("coverage_by_month is empty")
    warnings = manifest["warnings"]
    pin_warnings = manifest["pins"]["warnings"]
    rows_total = sum(int(month["rows_total"]) for month in months)
    rows_with_coords = sum(int(month["rows_with_coords"]) for month in months)
    latest = months[-1]
    return CountryFigures(
        data_as_of=data_as_of,
        rows_total=rows_total,
        rows_with_coords=rows_with_coords,
        coverage_pct=_pct(rows_with_coords, rows_total),
        peak_schools_with_coords=max(int(month["schools_with_coords"]) for month in months),
        peak_schools_any=max(int(month["schools_any"]) for month in months),
        latest_month=latest["month_utc"],
        latest_schools_with_coords=int(latest["schools_with_coords"]),
        latest_schools_any=int(latest["schools_any"]),
        first_month=months[0]["month_utc"],
        last_month=latest["month_utc"],
        pins=int(manifest["pins"]["rows"]),
        pin_warnings=int(pin_warnings["out_of_range"]) + int(pin_warnings["zero_zero"]),
        schools_without_pin=int(warnings["schools_without_pin"]),
        rows_without_pin=int(warnings["rows_without_pin"]),
        null_device_id_rows=int(warnings["null_device_id_rows"]),
        zero_zero_rows=int(warnings["zero_zero_rows"]),
        rows_vs_previous=warnings["rows_vs_previous"],
    )


def _entry(iso3: str, environ: Optional[Mapping[str, str]]) -> CountryEntry:
    try:
        build = resolve_ledger(iso3, environ=environ)
    except LedgerNotFoundError as exc:
        return CountryEntry(iso3, None, None, str(exc))
    except json.JSONDecodeError as exc:
        return CountryEntry(iso3, None, None, f"{iso3} manifest is not valid JSON: {exc}")
    manifest = build.manifest
    try:
        figures = country_figures(manifest)
    except (KeyError, TypeError, ValueError) as exc:
        return CountryEntry(iso3, build, None, f"{iso3} manifest is missing or has an invalid field: {exc}")
    if manifest.get("country_iso3") != iso3:
        return CountryEntry(iso3, build, None, f"{iso3} manifest names country {manifest.get('country_iso3')!r}.")
    if manifest.get("build_id") != build.build_id:
        return CountryEntry(
            iso3, build, None, f"{iso3} manifest names build {manifest.get('build_id')!r}, not {build.build_id!r}."
        )
    return CountryEntry(iso3, build, figures, None)


def scan_countries(*, environ: Optional[Mapping[str, str]] = None) -> List[CountryEntry]:
    """
    Every `{ISO3}/` folder under the ledger root, read from manifests only.

    A folder whose LATEST, build, or manifest is unusable becomes an entry
    with a `problem` and no figures; it never hides the other countries.

    Args:
        environ: Environment variables, as for `ledger_store.ledger_root`.

    Returns:
        One entry per three-letter upper-case folder, sorted by ISO3.

    Raises:
        LedgerNotFoundError: The root is missing or no country has a valid
            LATEST, as `list_countries` raises.
    """
    list_countries(environ=environ)
    root = ledger_root(environ=environ)
    return [
        _entry(folder.name, environ)
        for folder in sorted(root.iterdir())
        if folder.is_dir() and _COUNTRY_FOLDER.match(folder.name)
    ]


def warning_flags(figures: CountryFigures) -> List[str]:
    """The kinds of manifest warning a build has, each named once, in a fixed order."""
    kinds = [
        ("Missing pins", figures.schools_without_pin > 0),
        ("(0, 0) rows", figures.zero_zero_rows > 0),
        ("Pin warnings", figures.pin_warnings > 0),
        ("Row drop", (figures.rows_vs_previous or 0) < 0),
    ]
    return [name for name, present in kinds if present]


def _flags(entry: "CountryEntry") -> str:
    if entry.figures is None:
        return UNREADABLE_FLAG
    count = len(warning_flags(entry.figures))
    return "" if count == 0 else f"{count} warning" + ("s" if count > 1 else "")


def _span(figures: CountryFigures) -> str:
    if figures.first_month == figures.last_month:
        return figures.first_month
    return f"{figures.first_month} to {figures.last_month}"


def format_data_as_of(earliest: Optional[str], latest: Optional[str]) -> str:
    """`data_as_of` as `10 Dec 2026, 17:15 UTC`, or a range when builds differ."""
    if earliest is None or latest is None:
        return "n/a"

    def readable(value: str) -> str:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        return f"{moment.day} {moment:%b %Y, %H:%M} UTC"

    return readable(earliest) if earliest == latest else f"{readable(earliest)} to {readable(latest)}"


def country_label(iso3: str, *, cached: bool) -> str:
    """The ISO3, its English name when pycountry knows the code, and a cached marker."""
    country = pycountry.countries.get(alpha_3=iso3)
    label = f"{iso3} · {country.name}" if country is not None else iso3
    return f"{label} · cached" if cached else label


def index_frame(entries: Sequence[CountryEntry], cached: Collection[str] = ()) -> pd.DataFrame:
    """
    The index table: one row per country, broken countries first, then by rows with coordinates.

    Besides the manifest figures, it holds `pins_with_coords_pct` (schools
    with coordinates in the latest UTC month over the pins snapshot),
    `span_utc`, and `flags` (blank, a warning count, or UNREADABLE_FLAG).

    Args:
        entries: From `scan_countries`.
        cached: ISO3 codes whose full-build audit is already cached.
    """
    rows = []
    for entry in entries:
        row: Dict[str, Any] = {
            "iso3": entry.iso3,
            "status": entry.problem or OK_STATUS,
            "build_id": entry.build.build_id if entry.build else None,
            "audit_cached": entry.iso3 in cached,
            "flags": _flags(entry),
            "span_utc": None,
            "pins_with_coords_pct": None,
        }
        if entry.figures is not None:
            row.update(vars(entry.figures))
            row["span_utc"] = _span(entry.figures)
            row["pins_with_coords_pct"] = _pct(entry.figures.latest_schools_with_coords, entry.figures.pins)
        rows.append(row)
    frame = pd.DataFrame(rows)
    for column in CountryFigures.__dataclass_fields__:
        if column not in frame.columns:
            frame[column] = None
    frame["_broken"] = frame["status"] != OK_STATUS
    frame = frame.sort_values(["_broken", "rows_with_coords"], ascending=[False, False], na_position="first")
    return frame.drop(columns="_broken").reset_index(drop=True)


def index_summary(entries: Sequence[CountryEntry]) -> IndexSummary:
    """Totals over the readable countries, and the number of broken ones."""
    figures = [entry.figures for entry in entries if entry.figures is not None]
    rows_with_coords = sum(f.rows_with_coords for f in figures)
    rows_total = sum(f.rows_total for f in figures)
    data_as_of = [f.data_as_of for f in figures]
    return IndexSummary(
        countries=len(figures),
        problems=len(entries) - len(figures),
        rows_with_coords=rows_with_coords,
        rows_total=rows_total,
        coverage_pct=_pct(rows_with_coords, rows_total),
        pins=sum(f.pins for f in figures),
        data_as_of_min=min(data_as_of, default=None),
        data_as_of_max=max(data_as_of, default=None),
    )


def selected_country(rows: Sequence[int], iso3s: Sequence[str]) -> Optional[str]:
    """The ISO3 at the first selected table row position, or None."""
    if not rows or not 0 <= rows[0] < len(iso3s):
        return None
    return iso3s[rows[0]]


# -------------------------------------------------------------------
# Ledger slices
# -------------------------------------------------------------------
@dataclass(frozen=True)
class BuildFacets:
    """What a slice can choose from in one build, and its row counts by local date and app version."""

    counts: pd.DataFrame
    rows: int
    schools: int
    devices: int
    min_date: date
    max_date: date
    versions: Tuple[str, ...]
    version_rows: Dict[str, int]


def _version_sort_key(version: str) -> Tuple:
    if version == MISSING_VERSION:
        return (2,)
    if re.fullmatch(r"[0-9]+(\.[0-9]+)*", version):
        return (0, tuple(int(part) for part in version.split(".")))
    return (1, version)


def sort_versions(versions: Iterable[str]) -> List[str]:
    """App versions in numeric order (2.0.10 after 2.0.9), unparseable ones next, MISSING_VERSION last."""
    return sorted(versions, key=_version_sort_key)


def _versions(df: pd.DataFrame) -> pd.Series:
    return df["app_version"].astype("object").where(df["app_version"].notna(), MISSING_VERSION).astype(str)


def build_facets(ledger_df: pd.DataFrame) -> BuildFacets:
    """Facets of a loaded ledger with `local_date`; a null `app_version` counts as MISSING_VERSION."""
    counts = (
        pd.DataFrame({"local_date": ledger_df["local_date"], "app_version": _versions(ledger_df)})
        .groupby(["local_date", "app_version"], dropna=False)
        .size()
        .rename("rows")
        .reset_index()
    )
    by_version = counts.groupby("app_version")["rows"].sum()
    versions = tuple(sort_versions(by_version.index))
    dates = ledger_df["local_date"].dropna()
    return BuildFacets(
        counts=counts,
        rows=len(ledger_df),
        schools=int(ledger_df["school_id_giga"].nunique()),
        devices=int(ledger_df["device_id"].nunique()),
        min_date=dates.min(),
        max_date=dates.max(),
        versions=versions,
        version_rows={version: int(by_version[version]) for version in versions},
    )


def slice_rows(facets: BuildFacets, dates: Sequence[date], versions: Iterable[str]) -> int:
    """Rows between the two local dates, both included, with one of `versions`."""
    start, end = dates
    counts = facets.counts
    keep = (counts["local_date"] >= start) & (counts["local_date"] <= end) & counts["app_version"].isin(list(versions))
    return int(counts.loc[keep, "rows"].sum())


def slice_problem(facets: BuildFacets, dates: Sequence[date], versions: Iterable[str]) -> Optional[str]:
    """Why a staged choice cannot run, or None when it can."""
    versions = list(versions)
    if len(dates) != 2:
        return "Pick an end date for the date range."
    if not versions:
        return "Select at least one app version."
    if slice_rows(facets, dates, versions) == 0:
        return "No rows match these local dates and app versions."
    return None


def slice_key(facets: BuildFacets, dates: Sequence[date], versions: Iterable[str]) -> SliceKey:
    """
    The canonical key of a valid choice: None when it covers the whole build,
    else `(start, end, versions)` with versions in numeric order.
    """
    start, end = dates
    chosen = tuple(sort_versions(set(versions)))
    if start <= facets.min_date and end >= facets.max_date and set(chosen) == set(facets.versions):
        return None
    return (start, end, chosen)


def apply_slice(ledger_df: pd.DataFrame, key: SliceKey) -> pd.DataFrame:
    """The ledger rows in the slice, re-indexed; the frame itself when `key` is None."""
    if key is None:
        return ledger_df
    start, end, versions = key
    local_date = ledger_df["local_date"]
    keep = (local_date >= start) & (local_date <= end) & _versions(ledger_df).isin(list(versions))
    return ledger_df.loc[keep].reset_index(drop=True)
