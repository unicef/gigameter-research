"""Ledger build tests. Offline: fake source, fake Delta store, synthetic rows."""

import errno
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from jsonschema import Draft202012Validator
from ledger_fixtures import coverage_row, ledger_row

from src.utils.ledger_build import BuildRefusedError, GitState, build_ledgers, main
from src.utils.ledger_manifest import MANIFEST_SCHEMA
from src.utils.ledger_pins import DeltaUnavailableError, PinsTableMissingError
from src.utils.ledger_schema import LEDGER_SCHEMA, schema_sha256
from src.utils.ledger_source import QueryStats, SourceResult
from src.utils.ledger_store import list_countries, resolve_ledger

REPO_ROOT = Path(__file__).resolve().parents[1]
LEDGER_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_all.sql"
COVERAGE_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_coverage.sql"
QUERY_PARAMS = ["2.0.2", "2026-12-10 17:15:00 UTC"]

COUNTRY_A = "QQA"
COUNTRY_B = "QQB"
STARTED = datetime(2026, 12, 10, 17, 15, tzinfo=timezone.utc)
GIT = GitState(commit="abc1234" + "0" * 33, short_sha="abc1234")
BUILD_ID = "20261210T171500Z-abc1234"
DIRTY_GIT = GitState(commit=GIT.commit, short_sha=GIT.short_sha, diff_sha256="d" * 64)
LATER = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
LATER_ID = "20261211T090000Z-abc1234"
BUILD_FILES = {"ledger.parquet", "pins.parquet", "manifest.json"}
FIRST_BUILD_WARNINGS = {
    "schools_without_pin": 0,
    "rows_without_pin": 0,
    "null_device_id_rows": 0,
    "zero_zero_rows": 0,
    "rows_vs_previous": None,
    "pins_moved": None,
    "pins_added": None,
    "pins_removed": None,
    "previous_build_id": None,
    "pins_version_unavailable": False,
}
MANIFEST_VALIDATOR = Draft202012Validator(MANIFEST_SCHEMA)


def _schema_errors(manifest: dict) -> list:
    return [
        f"{'/'.join(map(str, error.absolute_path)) or '(root)'}: {error.message}"
        for error in MANIFEST_VALIDATOR.iter_errors(manifest)
    ]


def _assert_valid_manifests(build_dirs) -> None:
    for build_dir in build_dirs:
        manifest = json.loads((build_dir / "manifest.json").read_text())
        assert _schema_errors(manifest) == [], build_dir


def _ledger_rows(**first_row) -> pd.DataFrame:
    """Two synthetic countries; `first_row` overrides columns of the first QQA row."""
    return pd.DataFrame(
        [
            ledger_row(1, COUNTRY_A, "school-a1", "2026-11-03T08:00:00", **first_row),
            ledger_row(2, COUNTRY_A, "school-a2", "2026-11-01T08:00:00"),
            ledger_row(3, COUNTRY_A, "school-a1", "2026-11-02T08:00:00"),
            ledger_row(4, COUNTRY_B, "school-b1", "2026-10-05T08:00:00"),
            ledger_row(5, COUNTRY_B, "school-b1", "2026-10-04T08:00:00"),
        ]
    )


def _pins(*schools: tuple) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"school_id_giga": school, "latitude": lat, "longitude": lon,
             "school_name": f"School {school}"}
            for school, lat, lon in schools
        ]
    )


def _coverage(*rows: tuple) -> pd.DataFrame:
    return pd.DataFrame([coverage_row(*row) for row in rows])


def _agreeing_coverage() -> pd.DataFrame:
    """Coverage whose with-coordinates counts match `_ledger_rows()`."""
    return _coverage(
        (COUNTRY_A, "2026-11", 5, 3, 3, 2),
        (COUNTRY_B, "2026-10", 2, 2, 1, 1),
    )


class FakeSource:
    """Serves `frame` for the ledger query and `coverage` for the coverage query."""

    kind = "fake"

    def __init__(self, frame: pd.DataFrame, coverage: Optional[pd.DataFrame] = None) -> None:
        self.frame = frame
        self.coverage = _agreeing_coverage() if coverage is None else coverage
        self.calls: list = []

    def fetch(self, sql: str, params, *, build_id: str) -> SourceResult:
        self.calls.append((sql, list(params), build_id))
        if sql == COVERAGE_SQL.read_text():
            return SourceResult(
                frame=self.coverage.copy(),
                stats=QueryStats(query_id="coverage-1", trino_elapsed_s=2.0, download_s=0.1),
            )
        return SourceResult(
            frame=self.frame.copy(),
            stats=QueryStats(query_id="query-1", trino_elapsed_s=1.0, download_s=0.5),
        )


class FakeDelta:
    """
    Stands in for `DeltaPinsStore`. `versions` lists, per table, the versions
    `table_version` reports in turn, repeating the last; `errors` maps a table
    to the exception every call for it raises.
    """

    def __init__(self, tables: dict, versions: dict = None, errors: dict = None) -> None:
        self.tables = tables
        self.versions = {name: list(seq) for name, seq in (versions or {}).items()}
        self.errors = errors or {}
        self.calls: list = []

    def table_version(self, table_name: str):
        if table_name in self.errors:
            raise self.errors[table_name]
        seq = self.versions.get(table_name, [7])
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def load_table(self, table_name: str) -> pd.DataFrame:
        self.calls.append(table_name)
        if table_name in self.errors:
            raise self.errors[table_name]
        return self.tables[table_name].copy()


def _delta() -> FakeDelta:
    return FakeDelta(
        {
            COUNTRY_A: _pins(("school-a1", 10.001, 20.001), ("school-a2", 10.002, 20.002),
                             ("school-a3", 10.003, 20.003)),
            COUNTRY_B: _pins(("school-b1", 11.0, 21.0)),
        }
    )


def _build(
    root: Path,
    *,
    source=None,
    delta=None,
    started=STARTED,
    country=None,
    git=GIT,
    allow_dirty=False,
):
    """Run a build with the fakes and validate every manifest it writes against the schema."""
    summary = build_ledgers(
        source=source or FakeSource(_ledger_rows()),
        delta_store=delta or _delta(),
        ledger_root=root,
        clock=lambda: started,
        git=git,
        country=country,
        allow_dirty=allow_dirty,
    )
    _assert_valid_manifests(summary.built.values())
    return summary


def test_build_writes_a_sorted_build_per_country_and_points_latest_at_it(tmp_path):
    summary = _build(tmp_path)

    assert summary.build_id == BUILD_ID
    assert sorted(summary.built) == [COUNTRY_A, COUNTRY_B]
    for iso3 in (COUNTRY_A, COUNTRY_B):
        country_dir = tmp_path / iso3
        assert {p.name for p in country_dir.iterdir()} == {"LATEST", BUILD_ID}
        assert (country_dir / "LATEST").read_text() == BUILD_ID + "\n"
        assert {p.name for p in (country_dir / BUILD_ID).iterdir()} == BUILD_FILES

    ledger = pd.read_parquet(tmp_path / COUNTRY_A / BUILD_ID / "ledger.parquet")
    assert ledger["measurement_id"].tolist() == [2, 3, 1]
    assert ledger["govt_latitude"].tolist() == [10.002, 10.001, 10.001]
    assert ledger["govt_longitude"].tolist() == [20.002, 20.001, 20.001]
    assert "date" not in ledger.columns

    pins = pd.read_parquet(tmp_path / COUNTRY_A / BUILD_ID / "pins.parquet")
    assert pins.columns.tolist() == ["school_id_giga", "latitude", "longitude"]
    assert pins["school_id_giga"].tolist() == ["school-a1", "school-a2", "school-a3"]

    build_dir = tmp_path / COUNTRY_B / BUILD_ID
    manifest = json.loads((build_dir / "manifest.json").read_text())
    versions = manifest.pop("versions")
    notes = manifest.pop("notes")
    assert manifest == {
        "manifest_version": 1,
        "build_id": BUILD_ID,
        "country_iso3": COUNTRY_B,
        "data_as_of": "2026-12-10T17:15:00Z",
        "min_app_version": "2.0.2",
        "git": {"commit": GIT.commit, "dirty": False},
        "sql": {
            "file": "sql/fetch_spatial_confidence_ledger_all.sql",
            "sha256": _sha256(LEDGER_SQL),
            "params": {"min_app_version": "2.0.2", "data_as_of": "2026-12-10 17:15:00 UTC"},
        },
        "source": {"kind": "fake", "query_id": "query-1", "trino_elapsed_s": 1.0, "download_s": 0.5},
        "coverage_query": {
            "file": "sql/fetch_spatial_confidence_ledger_coverage.sql",
            "sha256": _sha256(COVERAGE_SQL),
            "query_id": "coverage-1",
            "trino_elapsed_s": 2.0,
        },
        "pins": {
            "delta_table_version": 7,
            "pulled_at": "2026-12-10T17:15:00Z",
            "rows": 1,
            "sha256": _sha256(build_dir / "pins.parquet"),
            "warnings": {"out_of_range": 0, "zero_zero": 0},
        },
        "ledger": {
            "rows": 2,
            "sha256": _sha256(build_dir / "ledger.parquet"),
            "schema_sha256": schema_sha256(pq.read_schema(build_dir / "ledger.parquet")),
            "sorted_by": "created_timestamp",
        },
        "coverage_by_month": [
            {"month_utc": "2026-10", "rows_total": 2, "rows_with_coords": 2,
             "schools_any": 1, "schools_with_coords": 1},
        ],
        "warnings": FIRST_BUILD_WARNINGS,
    }
    assert set(versions) == {
        "python", "pandas", "pyarrow", "timezonefinder", "pytz", "delta_sharing", "trino",
    }
    assert set(notes) == {"month_utc"}
    assert "UTC" in notes["month_utc"] and "never an analysis window" in notes["month_utc"]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_manifest_records_the_python_and_library_versions_of_the_build(tmp_path):
    _build(tmp_path)

    versions = _manifest(tmp_path, COUNTRY_A)["versions"]
    assert versions["python"] == platform.python_version()
    assert versions["pandas"] == pd.__version__
    assert versions["pyarrow"] == pa.__version__
    assert all(isinstance(version, str) and version for version in versions.values())


def test_the_schema_hash_follows_column_names_types_nullability_and_order_only():
    declared = schema_sha256(LEDGER_SCHEMA)
    changed = (
        LEDGER_SCHEMA.set(0, pa.field("measurement_id", pa.string())),
        LEDGER_SCHEMA.set(0, pa.field("id", pa.int64())),
        LEDGER_SCHEMA.set(0, pa.field("measurement_id", pa.int64(), nullable=False)),
        pa.schema(list(LEDGER_SCHEMA)[::-1]),
    )

    assert re.fullmatch(r"[0-9a-f]{64}", declared)
    assert schema_sha256(LEDGER_SCHEMA.with_metadata({b"note": b"x"})) == declared
    assert len({declared, *map(schema_sha256, changed)}) == 1 + len(changed)


def test_the_manifest_schema_is_valid_json_schema():
    Draft202012Validator.check_schema(MANIFEST_SCHEMA)


def _parent(manifest: dict, path: str):
    """The container holding the field at the slash-separated `path`, and the field's key."""
    *parents, leaf = path.split("/")
    container = manifest
    for key in parents:
        container = container[int(key)] if isinstance(container, list) else container[key]
    return container, leaf


def _set(path: str, value):
    def change(manifest: dict) -> None:
        container, leaf = _parent(manifest, path)
        container[leaf] = value

    return change


def _drop(path: str):
    def change(manifest: dict) -> None:
        container, leaf = _parent(manifest, path)
        del container[leaf]

    return change


MANIFEST_BREAKS = {
    "null ledger row count": [_set("ledger/rows", None)],
    "null ledger sha256": [_set("ledger/sha256", None)],
    "missing schema hash": [_drop("ledger/schema_sha256")],
    "missing sort key": [_drop("ledger/sorted_by")],
    "extra field": [_set("ledger/extra", 1)],
    "null git commit": [_set("git/commit", None)],
    "missing sql params": [_drop("sql/params")],
    "null data_as_of param": [_set("sql/params/data_as_of", None)],
    "null source kind": [_set("source/kind", None)],
    "null Trino query ID": [_set("source/query_id", None)],
    "negative download time": [_set("source/download_s", -0.1)],
    "null coverage query ID": [_set("coverage_query/query_id", None)],
    "null pins sha256": [_set("pins/sha256", None)],
    "null month_utc": [_set("coverage_by_month/0/month_utc", None)],
    "missing month_utc note": [_drop("notes/month_utc")],
    "null row warning": [_set("warnings/null_device_id_rows", None)],
    "missing library version": [_drop("versions/trino")],
    "null library version": [_set("versions/pytz", None)],
    "library version that is neither a version nor not installed": [
        _set("versions/trino", "unknown"),
    ],
    "diff hash on a clean build": [_set("git/diff_sha256", "d" * 64)],
    "dirty build without a diff hash": [
        _set("git/dirty", True), _set("build_id", BUILD_ID + "-dirty"),
    ],
    "dirty build without a -dirty build_id": [
        _set("git/dirty", True), _set("git/diff_sha256", "d" * 64),
    ],
    "-dirty build_id on a clean build": [_set("build_id", BUILD_ID + "-dirty")],
    "previous build_id without comparisons": [_set("warnings/previous_build_id", BUILD_ID)],
    "a comparison without a previous build_id": [_set("warnings/rows_vs_previous", 0)],
    "null version without its warning": [_set("pins/delta_table_version", None)],
    "version warning with a version": [_set("warnings/pins_version_unavailable", True)],
}


@pytest.mark.parametrize("changes", MANIFEST_BREAKS.values(), ids=MANIFEST_BREAKS.keys())
def test_the_manifest_schema_allows_only_the_documented_nulls_and_absences(tmp_path, changes):
    _build(tmp_path)
    manifest = _manifest(tmp_path, COUNTRY_A)
    for change in changes:
        change(manifest)

    assert _schema_errors(manifest)


def test_build_runs_the_ledger_and_coverage_queries_at_one_cutoff_tagged_with_its_build_id(
    tmp_path,
):
    source = FakeSource(_ledger_rows())

    _build(tmp_path, source=source)

    assert sorted(source.calls) == sorted([
        (LEDGER_SQL.read_text(), QUERY_PARAMS, BUILD_ID),
        (COVERAGE_SQL.read_text(), QUERY_PARAMS, BUILD_ID),
    ])


def _sql_without_comments(path: Path = LEDGER_SQL) -> str:
    return "\n".join(
        line.split("--", 1)[0] for line in path.read_text().splitlines()
    )


def _selected_columns(sql: str) -> set:
    final_select = sql.rsplit("SELECT", 1)[1].split("FROM", 1)[0]
    return {
        re.split(r"\s+AS\s+|\.", item.strip())[-1].strip()
        for item in re.split(r",\s*(?![^()]*\))", final_select)
        if item.strip()
    }


def test_ledger_sql_is_parameterised_and_selects_the_ledger_columns():
    sql = _sql_without_comments()

    assert sql.count("?") == 2
    assert "{" not in sql
    assert not re.search(r"'\d{4}-\d{2}-\d{2}", sql)
    assert set(re.findall(r"'([A-Z]{3})'", sql)) <= {"UTC"}
    assert "detected_latitude IS NOT NULL" in sql
    assert "from_iso8601_timestamp_nanos" in sql
    columns = _selected_columns(sql)
    assert "date" not in columns
    assert {
        "bssid_count",
        "offline_synced",
        "ndt_start_time",
        "backend_device_id",
        "app_instance_id",
        "wifi_unavailable_reason",
        "ssid_source",
    } <= columns


def test_coverage_sql_takes_the_ledger_parameters_and_filters_and_counts_per_month_utc():
    sql = _sql_without_comments(COVERAGE_SQL)
    ledger_sql = _sql_without_comments(LEDGER_SQL)

    assert sql.count("?") == 2
    assert "{" not in sql
    assert not re.search(r"'\d{4}-\d{2}", sql)
    assert set(re.findall(r"'([A-Z]{3})'", sql)) <= {"UTC"}
    shared_filters = [
        line.strip() for line in ledger_sql.splitlines()
        if any(part in line for part in ("?", "TRY(TRANSFORM", "m.source", "school.deleted"))
    ]
    assert len(shared_filters) == 5
    assert all(line in sql for line in shared_filters)
    assert "INNER JOIN school_lookup" in sql
    coordinate_conditions = [
        line for line in sql.splitlines() if "detected_latitude IS NOT NULL" in line
    ]
    assert len(coordinate_conditions) == 1 and "AS has_coords" in coordinate_conditions[0]
    assert _selected_columns(sql) == {
        "iso3_code",
        "month_utc",
        "rows_total",
        "rows_with_coords",
        "schools_any",
        "schools_with_coords",
    }


def test_country_filter_builds_only_that_country(tmp_path):
    delta = _delta()

    summary = _build(tmp_path, delta=delta, country=COUNTRY_B)

    assert sorted(summary.built) == [COUNTRY_B]
    assert delta.calls == [COUNTRY_B]
    assert not (tmp_path / COUNTRY_A).exists()
    assert (tmp_path / COUNTRY_B / "LATEST").read_text() == BUILD_ID + "\n"


def test_rerun_writes_a_new_build_and_keeps_the_previous_one(tmp_path):
    _build(tmp_path)
    first_ledger = (tmp_path / COUNTRY_A / BUILD_ID / "ledger.parquet").read_bytes()

    later = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
    summary = _build(tmp_path, started=later)

    assert summary.build_id == "20261211T090000Z-abc1234"
    country_dir = tmp_path / COUNTRY_A
    assert {p.name for p in country_dir.iterdir()} == {"LATEST", BUILD_ID, summary.build_id}
    assert (country_dir / "LATEST").read_text() == summary.build_id + "\n"
    assert (country_dir / BUILD_ID / "ledger.parquet").read_bytes() == first_ledger


def _rebuild_later_from(root: Path, frame: pd.DataFrame):
    """Build once from good rows, then rebuild at LATER from `frame`."""
    _build(root)
    return _build(root, source=FakeSource(frame), started=LATER)


def _assert_previous_latest_kept(root: Path, iso3: str) -> None:
    country_dir = root / iso3
    assert (country_dir / "LATEST").read_text() == BUILD_ID + "\n"
    assert {p.name for p in country_dir.iterdir()} == {"LATEST", BUILD_ID}


COUNTRY_FAILURES = {
    "cast failure": ({"bssid_count": "many"}, "bssid_count"),
    "text in a float column": ({"detected_location_accuracy": "25.0"}, "detected_location_accuracy"),
    "duplicate measurement_id from two BSSIDs": (
        {"measurement_id": 3, "detected_wifi_bssid": "00:00:5e:00:53:02"},
        "measurement_id",
    ),
    "null detected_latitude": ({"detected_latitude": None}, "detected_latitude"),
    "null detected_longitude": ({"detected_longitude": None}, "detected_longitude"),
    "latitude above 90": ({"detected_latitude": 90.5}, "detected_latitude"),
    "latitude below -90": ({"detected_latitude": -90.5}, "detected_latitude"),
    "longitude above 180": ({"detected_longitude": 180.5}, "detected_longitude"),
    "longitude below -180": ({"detected_longitude": -180.5}, "detected_longitude"),
    "app_version below 2.0.2": ({"app_version": "2.0.1"}, "app_version"),
    "app_version shorter than 2.0.2": ({"app_version": "2.0"}, "app_version"),
    "app_version not parseable": ({"app_version": "beta"}, "app_version"),
    "null app_version": ({"app_version": None}, "app_version"),
    "null created_timestamp": ({"created_timestamp": None}, "created_timestamp"),
    "created_timestamp at data_as_of": (
        {"created_timestamp": pd.Timestamp(LATER)},
        "created_timestamp",
    ),
    "created_timestamp after data_as_of": (
        {"created_timestamp": pd.Timestamp(LATER) + pd.Timedelta(seconds=1)},
        "created_timestamp",
    ),
    "created_timestamp without a time zone": (
        {"created_timestamp": datetime(2026, 11, 3, 8)},
        "time zone",
    ),
    "ndt_start_time without a time zone": (
        {"ndt_start_time": datetime(2026, 11, 3, 7, 59, 37)},
        "ndt_start_time has timestamps without a time zone",
    ),
    "iso3_code differs from the country folder": ({"iso3_code": "qqa"}, "iso3_code"),
}


@pytest.mark.parametrize(
    ("first_row", "reason"), COUNTRY_FAILURES.values(), ids=COUNTRY_FAILURES.keys()
)
def test_a_country_breaking_the_ledger_contract_is_skipped_and_keeps_its_latest(
    tmp_path, first_row, reason
):
    summary = _rebuild_later_from(tmp_path, _ledger_rows(**first_row))

    assert list(summary.failed) == [COUNTRY_A]
    assert reason in summary.failed[COUNTRY_A]
    assert summary.exit_status != 0
    _assert_previous_latest_kept(tmp_path, COUNTRY_A)
    assert sorted(summary.built) == [COUNTRY_B]
    assert (tmp_path / COUNTRY_B / "LATEST").read_text() == LATER_ID + "\n"


WHOLE_FRAME_FAILURES = {
    "missing column": (lambda frame: frame.drop(columns=["ssid_source"]), "ssid_source"),
    "extra column": (
        lambda frame: frame.assign(detected_location_distance=1.0),
        "detected_location_distance",
    ),
    "derived date": (lambda frame: frame.assign(date="2026-11-01"), "derived columns in the ledger: date"),
    "derived tz_name": (lambda frame: frame.assign(tz_name="UTC"), "derived columns in the ledger: tz_name"),
    "derived local_hour": (
        lambda frame: frame.assign(local_hour=8),
        "derived columns in the ledger: local_hour",
    ),
    "derived is_operational_hours": (
        lambda frame: frame.assign(is_operational_hours=True),
        "derived columns in the ledger: is_operational_hours",
    ),
    "text float column": (
        lambda frame: frame.assign(detected_location_accuracy="25.0"),
        "detected_location_accuracy",
    ),
}


@pytest.mark.parametrize(
    ("change", "reason"), WHOLE_FRAME_FAILURES.values(), ids=WHOLE_FRAME_FAILURES.keys()
)
def test_a_frame_wide_contract_break_fails_every_country(tmp_path, change, reason):
    summary = _rebuild_later_from(tmp_path, change(_ledger_rows()))

    assert summary.built == {}
    assert sorted(summary.failed) == [COUNTRY_A, COUNTRY_B]
    assert all(reason in why for why in summary.failed.values())
    assert summary.exit_status != 0
    for iso3 in (COUNTRY_A, COUNTRY_B):
        _assert_previous_latest_kept(tmp_path, iso3)


def test_raw_trino_dtypes_cast_to_the_declared_schema(tmp_path):
    plus3 = timezone(timedelta(hours=3))
    frame = _ledger_rows()
    frame["measurement_id"] = frame["measurement_id"].astype(object)
    frame["bssid_count"] = frame["bssid_count"].astype("int32")
    frame["wifi_signal_dbm"] = pd.Series([Decimal("-60.50")] * len(frame), dtype=object)
    frame["offline_synced"] = pd.Series([None, True, False, False, None], dtype=object)
    frame["created_timestamp"] = pd.Series(
        [ts.to_pydatetime().astimezone(plus3) for ts in frame["created_timestamp"]],
        dtype=object,
    )
    frame["ndt_start_time"] = pd.Series(
        [None if i in (0, 2) else ts.to_pydatetime().astimezone(plus3)
         for i, ts in enumerate(frame["ndt_start_time"])],
        dtype=object,
    )

    summary = _build(tmp_path, source=FakeSource(frame))

    assert summary.failed == {}
    ledger_path = tmp_path / COUNTRY_A / BUILD_ID / "ledger.parquet"
    schema = pq.read_schema(ledger_path)
    assert schema.field("measurement_id").type == pa.int64()
    assert schema.field("bssid_count").type == pa.int64()
    assert schema.field("wifi_signal_dbm").type == pa.float64()
    assert schema.field("offline_synced").type == pa.bool_()
    assert schema.field("created_timestamp").type == pa.timestamp("us", tz="UTC")
    assert schema.field("ndt_start_time").type == pa.timestamp("us", tz="UTC")
    assert schema.field("school_id_giga").type == pa.string()
    ledger = pd.read_parquet(ledger_path)
    assert ledger["measurement_id"].tolist() == [2, 3, 1]
    assert ledger["wifi_signal_dbm"].tolist() == [-60.5, -60.5, -60.5]
    assert ledger["offline_synced"].tolist() == [True, False, None]
    assert ledger["created_timestamp"].tolist() == [
        pd.Timestamp("2026-11-01T08:00:00", tz="UTC"),
        pd.Timestamp("2026-11-02T08:00:00", tz="UTC"),
        pd.Timestamp("2026-11-03T08:00:00", tz="UTC"),
    ]
    assert ledger["ndt_start_time"].isna().tolist() == [False, True, True]
    assert ledger["ndt_start_time"].iloc[0] == pd.Timestamp("2026-11-01T07:59:37", tz="UTC")


def test_an_ndt_start_time_with_an_offset_is_stored_as_the_same_utc_instant(tmp_path):
    parsed = datetime.fromisoformat("2026-11-03T03:59:37.123456-04:00")

    summary = _build(tmp_path, source=FakeSource(_ledger_rows(ndt_start_time=parsed)))

    assert summary.failed == {}
    ledger = pd.read_parquet(tmp_path / COUNTRY_A / BUILD_ID / "ledger.parquet")
    stored = ledger.loc[ledger["measurement_id"] == 1, "ndt_start_time"].item()
    assert stored == pd.Timestamp("2026-11-03T07:59:37.123456", tz="UTC")
    assert str(stored.tz) == "UTC"


def test_the_ledger_sql_parses_only_a_start_time_with_a_utc_offset():
    sql = _sql_without_comments()
    block = sql.split("ConnectionInfo.StartTime'", 1)[1].split("AS ndt_start_time", 1)[0]
    (pattern,) = [text for text in re.findall(r"'([^']*)'", block) if text.endswith("$")]
    offset = re.compile(pattern)

    for raw in ("2026-11-03T07:59:37.123456789Z", "2026-11-03T03:59:37.123456789-04:00",
                "2026-11-03T13:29:37+05:30"):
        assert offset.search(raw), raw
    for raw in ("2026-11-03T07:59:37.123456789", "2026-11-03T13:29:37+0530",
                "2026-11-03T13:29:37+05", ""):
        assert not offset.search(raw), raw


def test_values_on_the_contract_limits_pass(tmp_path):
    frame = pd.DataFrame(
        [
            ledger_row(1, COUNTRY_A, "school-a1", "2026-11-01T08:00:00",
                       detected_latitude=90.0, detected_longitude=-180.0, app_version="2.0.10"),
            ledger_row(2, COUNTRY_A, "school-a2", "2026-11-02T08:00:00",
                       detected_latitude=-90.0, detected_longitude=180.0, app_version="2.0.2"),
            ledger_row(3, COUNTRY_A, "school-a1", "2026-12-10T17:14:59",
                       app_version="2.0.3-beta"),
        ]
    )
    coverage = _coverage((COUNTRY_A, "2026-11", 2, 2, 2, 2), (COUNTRY_A, "2026-12", 1, 1, 1, 1))

    summary = _build(tmp_path, source=FakeSource(frame, coverage))

    assert summary.failed == {}
    assert sorted(summary.built) == [COUNTRY_A]


def test_the_run_report_names_every_failed_country_with_its_reason(tmp_path):
    frame = _ledger_rows(measurement_id=3)
    frame.loc[frame["iso3_code"] == COUNTRY_B, "detected_latitude"] = None

    summary = _rebuild_later_from(tmp_path, frame)

    assert summary.exit_status != 0
    failure_lines = [line for line in summary.report().splitlines() if "failed" in line]
    assert len(failure_lines) == 2
    assert any(COUNTRY_A in line and "measurement_id" in line for line in failure_lines)
    assert any(COUNTRY_B in line and "detected_latitude" in line for line in failure_lines)


def _manifest(root: Path, iso3: str, build_id: str = BUILD_ID) -> dict:
    return json.loads((root / iso3 / build_id / "manifest.json").read_text())


def test_a_version_change_during_the_pins_load_is_retried_once(tmp_path):
    delta = _delta()
    delta.versions = {COUNTRY_A: [41, 42, 42, 42]}

    summary = _build(tmp_path, delta=delta)

    assert summary.failed == {}
    assert delta.calls.count(COUNTRY_A) == 2
    assert _manifest(tmp_path, COUNTRY_A)["pins"]["delta_table_version"] == 42


def test_a_version_that_changes_during_both_pins_loads_fails_the_country(tmp_path):
    _build(tmp_path)
    delta = _delta()
    delta.versions = {COUNTRY_A: [41, 42, 43, 44]}

    summary = _build(tmp_path, delta=delta, started=LATER)

    assert list(summary.failed) == [COUNTRY_A]
    assert "version changed" in summary.failed[COUNTRY_A]
    assert delta.calls.count(COUNTRY_A) == 2
    assert summary.exit_status != 0
    _assert_previous_latest_kept(tmp_path, COUNTRY_A)
    assert (tmp_path / COUNTRY_B / "LATEST").read_text() == LATER_ID + "\n"


def test_a_server_without_versions_records_null_and_warns(tmp_path, caplog):
    delta = _delta()
    delta.versions = {COUNTRY_A: [None]}

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, delta=delta)

    assert summary.failed == {}
    pins = _manifest(tmp_path, COUNTRY_A)["pins"]
    assert pins["delta_table_version"] is None
    assert pins["sha256"] == hashlib.sha256(
        (tmp_path / COUNTRY_A / BUILD_ID / "pins.parquet").read_bytes()
    ).hexdigest()
    assert any(COUNTRY_A in r.message and "version" in r.message for r in caplog.records)
    assert _manifest(tmp_path, COUNTRY_A)["warnings"]["pins_version_unavailable"] is True
    assert _manifest(tmp_path, COUNTRY_B)["pins"]["delta_table_version"] == 7
    assert _manifest(tmp_path, COUNTRY_B)["warnings"]["pins_version_unavailable"] is False


def test_unreachable_delta_fails_the_run_before_anything_is_written(tmp_path):
    _build(tmp_path)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    delta = _delta()
    delta.errors = {COUNTRY_B: DeltaUnavailableError("Delta Sharing is unreachable")}

    with pytest.raises(DeltaUnavailableError):
        _build(tmp_path, delta=delta, started=LATER)

    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before
    for iso3 in (COUNTRY_A, COUNTRY_B):
        _assert_previous_latest_kept(tmp_path, iso3)


def _patch_main(monkeypatch, root: Path, *, delta=None, git=GIT) -> dict:
    """Point `main` at the fakes and `git`; return the environment to pass it."""
    import src.utils.ledger_build as ledger_build

    delta = delta or _delta()
    monkeypatch.setattr(ledger_build.TrinoSource, "from_environ",
                        classmethod(lambda cls, environ: FakeSource(_ledger_rows())))
    monkeypatch.setattr(ledger_build.DeltaPinsStore, "from_environ",
                        classmethod(lambda cls, environ: delta))
    monkeypatch.setattr(ledger_build, "read_git_state", lambda: git)
    environ = {name: "set" for name in ledger_build.REQUIRED_ENVIRONMENT}
    environ["GIGAMETER_LEDGER_DIR"] = str(root)
    return environ


def test_main_reports_unavailable_delta_and_exits_non_zero(tmp_path, monkeypatch, capsys):
    delta = _delta()
    delta.errors = {COUNTRY_A: DeltaUnavailableError("Delta Sharing refused the credentials")}
    environ = _patch_main(monkeypatch, tmp_path, delta=delta)

    status = main([], environ=environ)

    assert status != 0
    assert "refused the credentials" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_main_refuses_a_dirty_tree_without_allow_dirty(tmp_path, monkeypatch, capsys):
    environ = _patch_main(monkeypatch, tmp_path, git=DIRTY_GIT)

    status = main([], environ=environ)

    assert status != 0
    assert "--allow-dirty" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_main_with_allow_dirty_writes_a_dirty_build_without_latest(tmp_path, monkeypatch, capsys):
    environ = _patch_main(monkeypatch, tmp_path, git=DIRTY_GIT)

    status = main(["--allow-dirty"], environ=environ)

    assert status == 0
    build_ids = {p.name for p in tmp_path.glob("*/*")}
    assert len(build_ids) == 1
    (build_id,) = build_ids
    assert build_id.endswith("-dirty")
    assert build_id in capsys.readouterr().out
    assert not list(tmp_path.glob("*/LATEST"))
    _assert_valid_manifests(tmp_path.glob("*/*"))


def test_main_reports_a_held_lock_and_exits_non_zero(tmp_path, monkeypatch, capsys):
    environ = _patch_main(monkeypatch, tmp_path)
    lock = tmp_path / ".build.lock"
    lock.write_text(f"{os.getpid()}\n20261211T080000Z-fff0000\n")

    status = main([], environ=environ)

    assert status != 0
    assert str(lock) in capsys.readouterr().err
    assert [p.name for p in tmp_path.iterdir()] == [".build.lock"]


def test_a_country_without_a_delta_table_is_skipped_and_keeps_its_latest(tmp_path):
    _build(tmp_path)
    delta = _delta()
    delta.errors = {COUNTRY_A: PinsTableMissingError(f"no Delta table {COUNTRY_A}")}

    summary = _build(tmp_path, delta=delta, started=LATER)

    assert list(summary.failed) == [COUNTRY_A]
    assert summary.exit_status != 0
    assert any(
        COUNTRY_A in line and "no Delta table" in line for line in summary.report().splitlines()
    )
    _assert_previous_latest_kept(tmp_path, COUNTRY_A)
    assert (tmp_path / COUNTRY_B / "LATEST").read_text() == LATER_ID + "\n"


PINS_FAILURES = {
    "duplicate school IDs": (
        lambda pins: pd.concat([pins, pins.iloc[[0]]], ignore_index=True),
        "school_id_giga",
    ),
    "duplicate school IDs under giga_id_school": (
        lambda pins: pd.concat([pins, pins.iloc[[0]]], ignore_index=True).rename(
            columns={"school_id_giga": "giga_id_school"}
        ),
        "giga_id_school",
    ),
    "no school ID column": (lambda pins: pins.drop(columns=["school_id_giga"]), "school_id_giga"),
    "no latitude column": (lambda pins: pins.drop(columns=["latitude"]), "latitude"),
    "no longitude column": (lambda pins: pins.drop(columns=["longitude"]), "longitude"),
}


@pytest.mark.parametrize(("change", "reason"), PINS_FAILURES.values(), ids=PINS_FAILURES.keys())
def test_a_pins_table_breaking_the_pins_contract_fails_the_country(tmp_path, change, reason):
    _build(tmp_path)
    delta = _delta()
    delta.tables[COUNTRY_A] = change(delta.tables[COUNTRY_A])

    summary = _build(tmp_path, delta=delta, started=LATER)

    assert list(summary.failed) == [COUNTRY_A]
    assert reason in summary.failed[COUNTRY_A]
    assert summary.exit_status != 0
    _assert_previous_latest_kept(tmp_path, COUNTRY_A)
    assert (tmp_path / COUNTRY_B / "LATEST").read_text() == LATER_ID + "\n"


def test_schools_without_an_id_in_the_pins_table_are_not_duplicates(tmp_path):
    delta = _delta()
    delta.tables[COUNTRY_A] = pd.concat(
        [delta.tables[COUNTRY_A], _pins((None, 10.1, 20.1), (None, 10.2, 20.2))],
        ignore_index=True,
    )

    summary = _build(tmp_path, delta=delta)

    assert summary.failed == {}
    assert _manifest(tmp_path, COUNTRY_A)["pins"]["rows"] == 5


def test_a_snapshot_under_giga_id_school_keeps_delta_names(tmp_path):
    delta = _delta()
    delta.tables[COUNTRY_A] = delta.tables[COUNTRY_A].rename(
        columns={"school_id_giga": "giga_id_school"}
    )

    summary = _build(tmp_path, delta=delta)

    assert summary.failed == {}
    pins = pd.read_parquet(tmp_path / COUNTRY_A / BUILD_ID / "pins.parquet")
    assert pins.columns.tolist() == ["giga_id_school", "latitude", "longitude"]
    ledger = pd.read_parquet(tmp_path / COUNTRY_A / BUILD_ID / "ledger.parquet")
    assert ledger["govt_latitude"].notna().all()


@pytest.mark.parametrize(
    "pins",
    [_pins(), _pins(("school-a9", 10.009, 20.009)), _pins(("school-a1", None, None))],
    ids=["empty table", "no ledger school in the table", "null pins only"],
)
def test_a_ledger_whose_pins_would_all_be_null_is_never_written(tmp_path, pins):
    _build(tmp_path)
    delta = _delta()
    delta.tables[COUNTRY_A] = pins.reindex(
        columns=["school_id_giga", "latitude", "longitude", "school_name"]
    )

    summary = _build(tmp_path, delta=delta, started=LATER)

    assert list(summary.failed) == [COUNTRY_A]
    assert "all-null pins" in summary.failed[COUNTRY_A]
    _assert_previous_latest_kept(tmp_path, COUNTRY_A)


def test_schools_without_a_pin_get_null_govt_pins_and_are_counted(tmp_path, caplog):
    delta = _delta()
    delta.tables[COUNTRY_A] = _pins(("school-a1", 10.001, 20.001), ("school-a3", 10.003, 20.003))

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, delta=delta)

    assert summary.failed == {}
    ledger = pd.read_parquet(tmp_path / COUNTRY_A / BUILD_ID / "ledger.parquet")
    no_pin = ledger[ledger["school_id_giga"] == "school-a2"]
    assert len(no_pin) == 1
    assert no_pin["govt_latitude"].isna().all() and no_pin["govt_longitude"].isna().all()
    warnings = _manifest(tmp_path, COUNTRY_A)["warnings"]
    assert (warnings["schools_without_pin"], warnings["rows_without_pin"]) == (1, 1)
    assert any(COUNTRY_A in r.message and "no pin" in r.message for r in caplog.records)
    warnings = _manifest(tmp_path, COUNTRY_B)["warnings"]
    assert (warnings["schools_without_pin"], warnings["rows_without_pin"]) == (0, 0)


def test_out_of_range_and_zero_zero_pins_are_counted_as_pin_warnings(tmp_path):
    delta = _delta()
    delta.tables[COUNTRY_A] = _pins(
        ("school-a1", 10.001, 20.001),
        ("school-a2", 10.002, 20.002),
        ("school-a4", 90.5, 20.0),
        ("school-a5", 10.0, -180.5),
        ("school-a6", 0.0, 0.0),
        ("school-a7", 0.0, 20.0),
        ("school-a8", 90.0, -180.0),
    )

    summary = _build(tmp_path, delta=delta)

    assert summary.failed == {}
    pins = _manifest(tmp_path, COUNTRY_A)["pins"]
    assert pins["rows"] == 7
    assert pins["warnings"] == {"out_of_range": 2, "zero_zero": 1}


def test_a_clean_run_has_no_failures_and_exits_zero(tmp_path):
    summary = _build(tmp_path)

    assert summary.failed == {}
    assert summary.exit_status == 0


def test_coverage_by_month_takes_every_month_and_count_from_the_coverage_query(tmp_path):
    plus3 = timezone(timedelta(hours=3))
    frame = pd.DataFrame(
        [
            ledger_row(1, COUNTRY_A, "school-a1", "2026-09-02T08:00:00"),
            ledger_row(2, COUNTRY_A, "school-a1", "2026-09-30T23:30:00",
                       created_timestamp=datetime(2026, 10, 1, 2, 30, tzinfo=plus3)),
            ledger_row(3, COUNTRY_A, "school-a1", "2026-11-03T08:00:00"),
            ledger_row(4, COUNTRY_A, "school-a2", "2026-11-04T08:00:00"),
            ledger_row(5, COUNTRY_B, "school-b1", "2026-10-05T08:00:00"),
        ]
    )
    coverage = _coverage(
        (COUNTRY_A, "2026-11", 3, 2, 2, 2),
        (COUNTRY_A, "2026-09", 5, 2, 3, 1),
        (COUNTRY_A, "2026-10", 4, 0, 2, 0),
        (COUNTRY_B, "2026-10", 1, 1, 1, 1),
    )

    summary = _build(tmp_path, source=FakeSource(frame, coverage))

    assert summary.failed == {}
    manifest = _manifest(tmp_path, COUNTRY_A)
    assert manifest["coverage_by_month"] == [
        {"month_utc": "2026-09", "rows_total": 5, "rows_with_coords": 2,
         "schools_any": 3, "schools_with_coords": 1},
        {"month_utc": "2026-10", "rows_total": 4, "rows_with_coords": 0,
         "schools_any": 2, "schools_with_coords": 0},
        {"month_utc": "2026-11", "rows_total": 3, "rows_with_coords": 2,
         "schools_any": 2, "schools_with_coords": 2},
    ]
    assert manifest["coverage_query"] == {
        "file": "sql/fetch_spatial_confidence_ledger_coverage.sql",
        "sha256": hashlib.sha256(COVERAGE_SQL.read_bytes()).hexdigest(),
        "query_id": "coverage-1",
        "trino_elapsed_s": 2.0,
    }


COVERAGE_DISAGREEMENTS = {
    "more rows with coordinates in the query": (
        _coverage((COUNTRY_A, "2026-11", 5, 4, 3, 2), (COUNTRY_B, "2026-10", 2, 2, 1, 1)),
        "2026-11",
    ),
    "more schools with coordinates in the query": (
        _coverage((COUNTRY_A, "2026-11", 5, 3, 3, 3), (COUNTRY_B, "2026-10", 2, 2, 1, 1)),
        "2026-11",
    ),
    "a query month with coordinates the ledger lacks": (
        _coverage((COUNTRY_A, "2026-10", 1, 1, 1, 1), (COUNTRY_A, "2026-11", 5, 3, 3, 2),
                  (COUNTRY_B, "2026-10", 2, 2, 1, 1)),
        "2026-10",
    ),
    "a ledger month the query lacks": (
        _coverage((COUNTRY_A, "2026-12", 5, 3, 3, 2), (COUNTRY_B, "2026-10", 2, 2, 1, 1)),
        "2026-11",
    ),
    "a country the query lacks": (_coverage((COUNTRY_B, "2026-10", 2, 2, 1, 1)), "2026-11"),
}


@pytest.mark.parametrize(
    ("coverage", "month"), COVERAGE_DISAGREEMENTS.values(), ids=COVERAGE_DISAGREEMENTS.keys()
)
def test_a_ledger_disagreeing_with_the_coverage_query_fails_the_country(
    tmp_path, coverage, month
):
    _build(tmp_path)

    summary = _build(tmp_path, source=FakeSource(_ledger_rows(), coverage), started=LATER)

    assert list(summary.failed) == [COUNTRY_A]
    reason = summary.failed[COUNTRY_A]
    assert "coverage query" in reason and month in reason
    assert "backfilled" in reason and "rerun" in reason
    assert summary.exit_status != 0
    _assert_previous_latest_kept(tmp_path, COUNTRY_A)
    assert (tmp_path / COUNTRY_B / "LATEST").read_text() == LATER_ID + "\n"


def test_a_first_build_records_null_comparisons_with_a_previous_build(tmp_path):
    summary = _build(tmp_path)

    assert summary.exit_status == 0
    for iso3 in (COUNTRY_A, COUNTRY_B):
        assert _manifest(tmp_path, iso3)["warnings"] == FIRST_BUILD_WARNINGS


def test_a_latest_naming_a_missing_build_records_null_comparisons_and_warns(tmp_path, caplog):
    country_dir = tmp_path / COUNTRY_A
    country_dir.mkdir()
    (country_dir / "LATEST").write_text("20261201T000000Z-abc1234\n")

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path)

    assert summary.exit_status == 0
    assert _manifest(tmp_path, COUNTRY_A)["warnings"] == FIRST_BUILD_WARNINGS
    assert any(
        COUNTRY_A in r.message and "20261201T000000Z-abc1234" in r.message
        for r in caplog.records
    )


def _drop_ledger_rows(manifest_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text())
    del manifest["ledger"]["rows"]
    manifest_path.write_text(json.dumps(manifest))


PREVIOUS_BUILD_CORRUPTIONS = {
    "manifest without ledger.rows": lambda build_dir: _drop_ledger_rows(build_dir / "manifest.json"),
    "manifest that is not JSON": lambda build_dir: (build_dir / "manifest.json").write_text("{"),
    "unreadable pins.parquet": lambda build_dir: (build_dir / "pins.parquet").write_bytes(b"PAR"),
    "pins.parquet without latitude": lambda build_dir: pd.DataFrame(
        {"school_id_giga": ["school-a1"], "longitude": [20.001]}
    ).to_parquet(build_dir / "pins.parquet"),
    "LATEST that is not text": lambda build_dir: (build_dir.parent / "LATEST").write_bytes(b"\xff\xfe"),
}


@pytest.mark.parametrize(
    "corrupt", PREVIOUS_BUILD_CORRUPTIONS.values(), ids=PREVIOUS_BUILD_CORRUPTIONS.keys()
)
def test_a_corrupt_previous_build_records_null_comparisons_for_that_country_only(
    tmp_path, caplog, corrupt
):
    _build(tmp_path)
    corrupt(tmp_path / COUNTRY_A / BUILD_ID)

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, started=LATER)

    assert summary.exit_status == 0
    assert sorted(summary.built) == [COUNTRY_A, COUNTRY_B]
    assert _manifest(tmp_path, COUNTRY_A, LATER_ID)["warnings"] == FIRST_BUILD_WARNINGS
    assert (tmp_path / COUNTRY_A / "LATEST").read_text() == LATER_ID + "\n"
    assert any(COUNTRY_A in r.message and "unreadable" in r.message for r in caplog.records)
    assert _manifest(tmp_path, COUNTRY_B, LATER_ID)["warnings"]["previous_build_id"] == BUILD_ID


def test_rows_with_a_null_device_id_or_zero_zero_coordinates_are_counted(tmp_path, caplog):
    frame = pd.DataFrame(
        [
            ledger_row(1, COUNTRY_A, "school-a1", "2026-11-01T08:00:00", device_id=None),
            ledger_row(2, COUNTRY_A, "school-a2", "2026-11-02T08:00:00", device_id=None,
                       detected_latitude=0.0, detected_longitude=0.0),
            ledger_row(3, COUNTRY_A, "school-a1", "2026-11-03T08:00:00",
                       detected_latitude=0.0, detected_longitude=20.0),
            ledger_row(4, COUNTRY_B, "school-b1", "2026-10-04T08:00:00"),
            ledger_row(5, COUNTRY_B, "school-b1", "2026-10-05T08:00:00"),
        ]
    )

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, source=FakeSource(frame))

    assert summary.exit_status == 0
    warnings = _manifest(tmp_path, COUNTRY_A)["warnings"]
    assert (warnings["null_device_id_rows"], warnings["zero_zero_rows"]) == (2, 1)
    assert any(COUNTRY_A in r.message and "device_id" in r.message for r in caplog.records)
    assert any(COUNTRY_A in r.message and "(0, 0)" in r.message for r in caplog.records)
    warnings = _manifest(tmp_path, COUNTRY_B)["warnings"]
    assert (warnings["null_device_id_rows"], warnings["zero_zero_rows"]) == (0, 0)


def test_a_drop_in_rows_against_the_previous_latest_is_recorded_and_warned(tmp_path, caplog):
    _build(tmp_path)
    frame = _ledger_rows()
    frame = frame[frame["measurement_id"] != 1]
    coverage = _coverage((COUNTRY_A, "2026-11", 4, 2, 3, 2), (COUNTRY_B, "2026-10", 2, 2, 1, 1))

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, source=FakeSource(frame, coverage), started=LATER)

    assert summary.exit_status == 0
    warnings = _manifest(tmp_path, COUNTRY_A, LATER_ID)["warnings"]
    assert (warnings["rows_vs_previous"], warnings["previous_build_id"]) == (-1, BUILD_ID)
    assert any(
        COUNTRY_A in r.message and BUILD_ID in r.message and "fewer rows" in r.message
        for r in caplog.records
    )
    warnings = _manifest(tmp_path, COUNTRY_B, LATER_ID)["warnings"]
    assert (warnings["rows_vs_previous"], warnings["previous_build_id"]) == (0, BUILD_ID)
    assert not any(COUNTRY_B in r.message and "fewer rows" in r.message for r in caplog.records)


def test_pins_moved_added_and_removed_since_the_previous_build_are_counted(tmp_path, caplog):
    _build(tmp_path)
    delta = _delta()
    delta.tables[COUNTRY_A] = _pins(
        ("school-a1", 10.011, 20.001),
        ("school-a2", 10.0020001, 20.002),
        ("school-a4", 10.004, 20.004),
        ("school-a5", 10.005, 20.005),
    )
    delta.tables[COUNTRY_B] = delta.tables[COUNTRY_B].rename(
        columns={"school_id_giga": "giga_id_school"}
    )

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, delta=delta, started=LATER)

    assert summary.exit_status == 0
    warnings = _manifest(tmp_path, COUNTRY_A, LATER_ID)["warnings"]
    assert (warnings["pins_moved"], warnings["pins_added"], warnings["pins_removed"]) == (1, 2, 1)
    assert warnings["previous_build_id"] == BUILD_ID
    assert any(COUNTRY_A in r.message and "pins" in r.message for r in caplog.records)
    warnings = _manifest(tmp_path, COUNTRY_B, LATER_ID)["warnings"]
    assert (warnings["pins_moved"], warnings["pins_added"], warnings["pins_removed"]) == (0, 0, 0)


def _country_a_rows() -> pd.DataFrame:
    frame = _ledger_rows()
    return frame[frame["iso3_code"] == COUNTRY_A]


def test_a_country_without_rows_with_coordinates_is_skipped_without_a_folder(tmp_path):
    coverage = _coverage(
        (COUNTRY_A, "2026-11", 5, 3, 3, 2),
        (COUNTRY_B, "2026-09", 4, 0, 2, 0),
        (COUNTRY_B, "2026-10", 1, 0, 1, 0),
    )

    summary = _build(tmp_path, source=FakeSource(_country_a_rows(), coverage))

    assert summary.skipped == {COUNTRY_B: "no rows with coordinates"}
    assert summary.failed == {}
    assert summary.exit_status == 0
    assert sorted(summary.built) == [COUNTRY_A]
    assert not (tmp_path / COUNTRY_B).exists()
    assert any(
        COUNTRY_B in line and "skipped" in line and "no rows with coordinates" in line
        for line in summary.report().splitlines()
    )


def test_the_country_filter_skips_no_other_country(tmp_path):
    coverage = _coverage((COUNTRY_A, "2026-11", 5, 3, 3, 2), (COUNTRY_B, "2026-10", 1, 0, 1, 0))

    summary = _build(tmp_path, source=FakeSource(_country_a_rows(), coverage), country=COUNTRY_A)

    assert summary.skipped == {}
    assert sorted(summary.built) == [COUNTRY_A]


def test_a_coverage_country_with_coordinates_missing_from_the_ledger_fails_check_9(tmp_path):
    _build(tmp_path)

    summary = _build(tmp_path, source=FakeSource(_country_a_rows()), started=LATER)

    assert list(summary.failed) == [COUNTRY_B]
    reason = summary.failed[COUNTRY_B]
    assert "coverage query" in reason and "2026-10" in reason and "rerun" in reason
    assert summary.skipped == {}
    assert summary.exit_status != 0
    _assert_previous_latest_kept(tmp_path, COUNTRY_B)
    assert (tmp_path / COUNTRY_A / "LATEST").read_text() == LATER_ID + "\n"


def test_rows_with_a_null_iso3_code_are_counted_and_warned_in_the_run_summary(tmp_path, caplog):
    frame = pd.concat(
        [
            _ledger_rows(),
            pd.DataFrame([
                ledger_row(6, COUNTRY_A, "school-x1", "2026-11-05T08:00:00", iso3_code=None),
                ledger_row(7, COUNTRY_A, "school-x2", "2026-11-06T08:00:00", iso3_code=None),
            ]),
        ],
        ignore_index=True,
    )

    with caplog.at_level("WARNING"):
        summary = _build(tmp_path, source=FakeSource(frame))

    assert summary.rows_null_iso3 == 2
    assert summary.exit_status == 0
    assert sorted(summary.built) == [COUNTRY_A, COUNTRY_B]
    assert any("rows_null_iso3" in line and "2" in line for line in summary.report().splitlines())
    assert any("iso3_code" in r.message for r in caplog.records)


def test_blank_iso3_codes_count_as_null_and_never_write_into_the_ledger_root(tmp_path):
    frame = pd.concat(
        [
            _ledger_rows(),
            pd.DataFrame([
                ledger_row(6, COUNTRY_A, "school-x1", "2026-11-05T08:00:00", iso3_code=""),
                ledger_row(7, COUNTRY_A, "school-x2", "2026-11-06T08:00:00", iso3_code="   "),
                ledger_row(8, COUNTRY_A, "school-x3", "2026-11-07T08:00:00", iso3_code=None),
            ]),
        ],
        ignore_index=True,
    )
    coverage = pd.concat(
        [_agreeing_coverage(), _coverage(("", "2026-11", 2, 2, 2, 2), (" ", "2026-11", 1, 1, 1, 1))],
        ignore_index=True,
    )

    summary = _build(tmp_path, source=FakeSource(frame, coverage))

    assert summary.rows_null_iso3 == 3
    assert sorted(summary.built) == [COUNTRY_A, COUNTRY_B]
    assert summary.failed == {} and summary.skipped == {}
    assert sorted(p.name for p in tmp_path.iterdir()) == [COUNTRY_A, COUNTRY_B]


def test_a_run_without_null_iso3_codes_counts_zero(tmp_path):
    summary = _build(tmp_path)

    assert summary.rows_null_iso3 == 0
    assert "rows_null_iso3" not in summary.report()


def test_a_dirty_tree_is_refused_before_any_query_without_allow_dirty(tmp_path):
    source = FakeSource(_ledger_rows())
    delta = _delta()

    with pytest.raises(BuildRefusedError, match="--allow-dirty"):
        _build(tmp_path, source=source, delta=delta, git=DIRTY_GIT)

    assert source.calls == []
    assert delta.calls == []
    assert list(tmp_path.iterdir()) == []


def test_an_allowed_dirty_build_is_named_and_marked_dirty_and_never_moves_latest(tmp_path):
    _build(tmp_path)
    dirty_id = LATER_ID + "-dirty"

    summary = _build(tmp_path, started=LATER, git=DIRTY_GIT, allow_dirty=True)

    assert summary.build_id == dirty_id
    assert summary.exit_status == 0
    assert sorted(summary.built) == [COUNTRY_A, COUNTRY_B]
    for iso3 in (COUNTRY_A, COUNTRY_B):
        country_dir = tmp_path / iso3
        assert (country_dir / "LATEST").read_text() == BUILD_ID + "\n"
        assert {p.name for p in (country_dir / dirty_id).iterdir()} == BUILD_FILES
        manifest = _manifest(tmp_path, iso3, dirty_id)
        assert manifest["build_id"] == dirty_id
        assert manifest["git"] == {"commit": GIT.commit, "dirty": True, "diff_sha256": "d" * 64}
    assert "LATEST" in summary.report() and "dirty" in summary.report()


def test_a_first_dirty_build_writes_no_latest(tmp_path):
    summary = _build(tmp_path, git=DIRTY_GIT, allow_dirty=True)

    assert sorted(summary.built) == [COUNTRY_A, COUNTRY_B]
    for iso3 in (COUNTRY_A, COUNTRY_B):
        assert {p.name for p in (tmp_path / iso3).iterdir()} == {BUILD_ID + "-dirty"}


def test_allow_dirty_on_a_clean_tree_is_a_clean_build(tmp_path):
    summary = _build(tmp_path, allow_dirty=True)

    assert summary.build_id == BUILD_ID
    assert (tmp_path / COUNTRY_A / "LATEST").read_text() == BUILD_ID + "\n"
    assert _manifest(tmp_path, COUNTRY_A)["git"] == {"commit": GIT.commit, "dirty": False}


class LockWitness(FakeSource):
    """A fake source that records the build lock's contents when each query runs."""

    def __init__(self, root: Path) -> None:
        super().__init__(_ledger_rows())
        self.lock = root / ".build.lock"
        self.seen: list = []

    def fetch(self, sql: str, params, *, build_id: str) -> SourceResult:
        self.seen.append(self.lock.read_text() if self.lock.exists() else None)
        return super().fetch(sql, params, build_id=build_id)


def test_a_build_holds_a_lock_with_its_pid_and_build_id_and_releases_it(tmp_path):
    source = LockWitness(tmp_path)

    _build(tmp_path, source=source)

    assert set(source.seen) == {f"{os.getpid()}\n{BUILD_ID}\n"}
    assert not source.lock.exists()


def test_a_run_that_fails_releases_its_lock(tmp_path):
    delta = _delta()
    delta.errors = {COUNTRY_A: DeltaUnavailableError("Delta Sharing is unreachable")}

    with pytest.raises(DeltaUnavailableError):
        _build(tmp_path, delta=delta)

    assert not (tmp_path / ".build.lock").exists()


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


@pytest.mark.parametrize(
    ("holder", "reason"),
    [(os.getpid, "another build"), (_dead_pid, "stale")],
    ids=["running holder", "stale lock"],
)
def test_a_lock_blocks_a_second_build_and_is_never_broken(tmp_path, holder, reason):
    _build(tmp_path)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    lock = tmp_path / ".build.lock"
    held = f"{holder()}\n20261211T080000Z-fff0000\n"
    lock.write_text(held)
    source = FakeSource(_ledger_rows())

    with pytest.raises(BuildRefusedError) as error:
        _build(tmp_path, source=source, started=LATER)

    message = str(error.value)
    assert reason in message
    assert held.split()[0] in message and "20261211T080000Z-fff0000" in message
    assert str(lock) in message
    assert lock.read_text() == held
    assert source.calls == []
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p != lock) == before
    for iso3 in (COUNTRY_A, COUNTRY_B):
        _assert_previous_latest_kept(tmp_path, iso3)


def test_a_failure_after_some_countries_are_written_leaves_consumers_where_they_were(
    tmp_path, monkeypatch
):
    _build(tmp_path)
    previous = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    write_text = Path.write_text

    def disk_full_on_the_second_manifest(path, *args, **kwargs):
        if path.name == "manifest.json" and COUNTRY_B in path.parts:
            raise OSError(errno.ENOSPC, "No space left on device")
        return write_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", disk_full_on_the_second_manifest)

    with pytest.raises(OSError, match="No space left"):
        _build(tmp_path, started=LATER)

    monkeypatch.undo()
    assert {p: (tmp_path / p).read_bytes() for p in previous} == previous
    environ = {"GIGAMETER_LEDGER_DIR": str(tmp_path)}
    assert list_countries(environ=environ) == [COUNTRY_A, COUNTRY_B]
    for iso3 in (COUNTRY_A, COUNTRY_B):
        assert resolve_ledger(iso3, environ=environ).build_id == BUILD_ID
    assert [p for p in tmp_path.rglob(".*")] == []
    for build_dir in (p for p in tmp_path.glob("*/*") if p.is_dir()):
        assert {p.name for p in build_dir.iterdir()} == BUILD_FILES


def test_an_unreadable_lock_is_reported_and_kept(tmp_path):
    lock = tmp_path / ".build.lock"
    lock.write_text("not a pid\n")

    with pytest.raises(BuildRefusedError, match="delete it"):
        _build(tmp_path)

    assert lock.read_text() == "not a pid\n"
    assert [p.name for p in tmp_path.iterdir()] == [".build.lock"]
