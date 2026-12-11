"""Ledger build tests. Offline: fake source, fake Delta store, synthetic rows."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.utils.ledger_build import GitState, build_ledgers
from src.utils.ledger_source import QueryStats, SourceResult

REPO_ROOT = Path(__file__).resolve().parents[1]
LEDGER_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_all.sql"

COUNTRY_A = "QQA"
COUNTRY_B = "QQB"
STARTED = datetime(2026, 12, 10, 17, 15, tzinfo=timezone.utc)
GIT = GitState(commit="abc1234" + "0" * 33, short_sha="abc1234")
BUILD_ID = "20261210T171500Z-abc1234"
BUILD_FILES = {"ledger.parquet", "pins.parquet", "manifest.json"}


def _row(measurement_id: int, iso3: str, school: str, created: str) -> dict:
    return {
        "measurement_id": measurement_id,
        "school_id_giga": school,
        "school_id_govt": f"govt-{school}",
        "school_name": f"School {school}",
        "country": f"Country {iso3}",
        "iso3_code": iso3,
        "device_id": "device-1",
        "browser_id": "browser-1",
        "created_timestamp": pd.Timestamp(created, tz="UTC"),
        "detected_latitude": 10.0,
        "detected_longitude": 20.0,
        "detected_location_accuracy": 25.0,
        "bssid_count": 1,
        "app_version": "2.0.3",
        "offline_synced": False,
        "backend_device_id": "backend-1",
        "app_instance_id": "instance-1",
        "wifi_unavailable_reason": None,
        "ssid_source": None,
        "detected_wifi_ssid": "SyntheticNet",
        "detected_wifi_bssid": "00:00:5e:00:53:01",
        "wifi_signal_dbm": -60.0,
    }


def _ledger_rows() -> pd.DataFrame:
    return pd.DataFrame(
        [
            _row(1, COUNTRY_A, "school-a1", "2026-11-03T08:00:00"),
            _row(2, COUNTRY_A, "school-a2", "2026-11-01T08:00:00"),
            _row(3, COUNTRY_A, "school-a1", "2026-11-02T08:00:00"),
            _row(4, COUNTRY_B, "school-b1", "2026-10-05T08:00:00"),
            _row(5, COUNTRY_B, "school-b1", "2026-10-04T08:00:00"),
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


class FakeSource:
    def __init__(self, frame: pd.DataFrame) -> None:
        self.frame = frame
        self.calls: list = []

    def fetch(self, sql: str, params, *, build_id: str) -> SourceResult:
        self.calls.append((sql, list(params), build_id))
        return SourceResult(
            frame=self.frame.copy(),
            stats=QueryStats(query_id="query-1", trino_elapsed_s=1.0, download_s=0.5),
        )


class FakeDelta:
    def __init__(self, tables: dict) -> None:
        self.tables = tables
        self.calls: list = []

    def load_table(self, table_name: str) -> pd.DataFrame:
        self.calls.append(table_name)
        return self.tables[table_name].copy()


def _delta() -> FakeDelta:
    return FakeDelta(
        {
            COUNTRY_A: _pins(("school-a1", 10.001, 20.001), ("school-a2", 10.002, 20.002),
                             ("school-a3", 10.003, 20.003)),
            COUNTRY_B: _pins(("school-b1", 11.0, 21.0)),
        }
    )


def _build(root: Path, *, source=None, delta=None, started=STARTED, country=None):
    return build_ledgers(
        source=source or FakeSource(_ledger_rows()),
        delta_store=delta or _delta(),
        ledger_root=root,
        clock=lambda: started,
        git=GIT,
        country=country,
    )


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

    manifest = json.loads((tmp_path / COUNTRY_B / BUILD_ID / "manifest.json").read_text())
    assert manifest == {
        "manifest_version": 1,
        "build_id": BUILD_ID,
        "country_iso3": COUNTRY_B,
        "data_as_of": "2026-12-10T17:15:00Z",
        "min_app_version": "2.0.2",
        "ledger": {"rows": 2},
    }


def test_build_runs_one_query_tagged_with_its_build_id(tmp_path):
    source = FakeSource(_ledger_rows())

    _build(tmp_path, source=source)

    assert source.calls == [
        (LEDGER_SQL.read_text(), ["2.0.2", "2026-12-10 17:15:00 UTC"], BUILD_ID)
    ]


def _sql_without_comments() -> str:
    return "\n".join(
        line.split("--", 1)[0] for line in LEDGER_SQL.read_text().splitlines()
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
    assert not re.search(r"'[A-Z]{3}'", sql)
    assert "detected_latitude IS NOT NULL" in sql
    columns = _selected_columns(sql)
    assert "date" not in columns
    assert {
        "bssid_count",
        "offline_synced",
        "backend_device_id",
        "app_instance_id",
        "wifi_unavailable_reason",
        "ssid_source",
    } <= columns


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
