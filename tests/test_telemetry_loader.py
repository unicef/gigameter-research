"""Contract tests for TelemetryLoader. No live database or Delta share."""

import logging
from pathlib import Path

import pandas as pd
import pytest

from src.utils.data_loader import (
    LOCAL_TIME_COLUMNS,
    TelemetryLoader,
    canonicalize_telemetry_columns,
)


def _local_time_fields() -> dict:
    return {
        "tz_name": "Europe/Tirane",
        "local_created_timestamp": "2026-01-01 09:00:00",
        "local_date": "2026-01-01",
        "local_hour": 9,
        "local_day_of_week": "Thursday",
        "is_weekday": True,
        "is_operational_hours": True,
    }


def _telemetry_row(**overrides) -> dict:
    row = {
        "school_id_giga": "S1",
        "device_id": "D1",
        "detected_latitude": 41.0,
        "detected_longitude": 19.0,
        "created_timestamp": "2026-01-01T08:00:00Z",
    }
    row.update(_local_time_fields())
    row.update(overrides)
    return row


def _telemetry(**overrides) -> pd.DataFrame:
    return pd.DataFrame([_telemetry_row(**overrides)])


def test_evidence_namespaces_preserve_raw_hardware_and_allow_no_browser_column() -> None:
    frame = pd.DataFrame(
        [
            _telemetry_row(device_id="browser:one", measurement_id=1),
            _telemetry_row(device_id=None, browser_id="one", measurement_id=2),
            _telemetry_row(device_id="nullrow:4", measurement_id=3),
            _telemetry_row(device_id=pd.NA, measurement_id=4),
        ]
    )
    loader = TelemetryLoader()
    loaded = loader.load(frame)
    assert loaded["evidence_device_key"].tolist() == [
        "hardware:browser:one", "browser:one", "hardware:nullrow:4", "nullrow:4"
    ]
    pd.testing.assert_series_equal(loaded["device_id"], frame["device_id"])
    assert "evidence_device_key" not in frame

    without_browser = loader.load(loaded.drop(columns="browser_id"))
    assert without_browser["evidence_device_key"].iloc[1] == "nullrow:2"
    pd.testing.assert_frame_equal(loader.load(without_browser), without_browser)


def test_evidence_recovery_requires_unique_hardware_in_this_facility_and_slice() -> None:
    frame = pd.DataFrame([
        _telemetry_row(school_id_giga=school, device_id=device, browser_id="shared")
        for school, device in [
            ("QQA-a", None), ("QQA-a", "one"), ("QQA-a", "one"),
            ("QQA-b", "one"), ("QQA-b", "two"), ("QQA-b", None),
            ("QQA-c", None),
        ]
    ])
    loader = TelemetryLoader()
    full = loader.load(frame)
    assert full["evidence_device_key"].tolist() == [
        "hardware:one", "hardware:one", "hardware:one",
        "hardware:one", "hardware:two", "browser:shared", "browser:shared",
    ]
    pd.testing.assert_series_equal(full["device_id"], frame["device_id"])
    pd.testing.assert_frame_equal(loader.load(full), full)

    # A new slice can lose a mapping or disambiguate one.
    sliced = loader.load(full.iloc[[0, 4, 5]])
    assert sliced["evidence_device_key"].tolist() == [
        "browser:shared", "hardware:two", "hardware:two"
    ]
    assert sliced["device_id"].isna().tolist() == [True, False, True]


def test_unidentified_observations_without_measurements_get_stable_isolated_keys() -> None:
    rows = pd.DataFrame([
        _telemetry_row(device_id=None, detected_wifi_bssid=network)
        for network in ("north", "south", "north")
    ])
    loader = TelemetryLoader()
    loaded = loader.load(rows)
    keys = loaded["evidence_device_key"]
    assert keys.nunique() == len(rows)
    assert keys.str.startswith("nullrow:").all()
    pd.testing.assert_frame_equal(loader.load(loaded), loaded)

    reordered = loader.load(rows.iloc[[1, 2, 0]].reset_index(drop=True))
    pairs = ["detected_wifi_bssid", "evidence_device_key"]
    assert sorted(loaded[pairs].itertuples(index=False)) == sorted(
        reordered[pairs].itertuples(index=False)
    )


class FakeDB:
    def __init__(self, ok: bool = True, frame: pd.DataFrame | None = None) -> None:
        self.ok = ok
        self.frame = frame if frame is not None else pd.DataFrame()
        self.tested = False
        self.queries: list[str] = []

    def test_connection(self) -> bool:
        self.tested = True
        return self.ok

    def read_sql_to_dataframe(self, query: str, params=None) -> pd.DataFrame:
        self.queries.append(query)
        return self.frame.copy()


class FakeDelta:
    def __init__(self, frame: pd.DataFrame) -> None:
        self.frame = frame
        self.calls: list[str] = []

    def load_table(self, table_name: str) -> pd.DataFrame:
        self.calls.append(table_name)
        return self.frame.copy()


def test_canonicalize_renames_aliases_once() -> None:
    frame = pd.DataFrame(
        [
            {
                "giga_id_school": "S1",
                "device_hardware_id": "D1",
                "detected_bssid": "aa:bb",
                "detected_ssid": "SchoolWiFi",
                "detected_wifi_signal": -40,
                "is_school_hours": True,
                "latitude": 41.2,
                "longitude": 19.2,
            }
        ]
    )

    canonical = canonicalize_telemetry_columns(frame)

    assert list(canonical["school_id_giga"]) == ["S1"]
    assert list(canonical["device_id"]) == ["D1"]
    assert list(canonical["detected_wifi_bssid"]) == ["aa:bb"]
    assert list(canonical["detected_wifi_ssid"]) == ["SchoolWiFi"]
    assert list(canonical["wifi_signal_dbm"]) == [-40]
    assert list(canonical["is_operational_hours"]) == [True]
    assert list(canonical["govt_latitude"]) == [41.2]
    assert list(canonical["govt_longitude"]) == [19.2]
    assert "giga_id_school" not in canonical.columns
    assert "is_school_hours" not in canonical.columns
    assert "latitude" not in canonical.columns


def test_operational_hours_alias_is_kept_when_canonical_flag_exists() -> None:
    frame = pd.DataFrame(
        [{"is_school_hours": False, "is_operational_hours": True}]
    )

    canonical = canonicalize_telemetry_columns(frame)

    assert list(canonical["is_operational_hours"]) == [True]
    assert list(canonical["is_school_hours"]) == [False]


def test_rejects_zero_or_two_sources() -> None:
    db = FakeDB()
    with pytest.raises(ValueError, match="exactly one"):
        TelemetryLoader().load()
    with pytest.raises(ValueError, match="exactly one"):
        TelemetryLoader().load(
            telemetry_df=_telemetry(),
            file_path="ledger.csv",
            db=db,
        )
    assert db.tested is False


def test_schools_df_merge_does_not_call_delta() -> None:
    delta = FakeDelta(
        pd.DataFrame(
            {"school_id_giga": ["S1"], "latitude": [0.0], "longitude": [0.0]}
        )
    )
    schools = pd.DataFrame(
        {
            "giga_id_school": ["S1", "S1"],
            "latitude": [41.3, 41.3],
            "longitude": [19.3, 19.3],
            "school_name": ["One", "One"],
        }
    )
    telemetry = _without_local_time(
        pd.DataFrame(
            [
                _telemetry_row(school_id_giga="S1"),
                _telemetry_row(school_id_giga="S2", device_id="D2"),
            ]
        )
    )

    loaded = TelemetryLoader().load(
        telemetry_df=telemetry,
        schools_df=schools,
        delta_store=delta,
    )

    assert delta.calls == []
    assert loaded.loc[loaded["school_id_giga"] == "S1", "govt_latitude"].iloc[0] == 41.3
    assert pd.isna(
        loaded.loc[loaded["school_id_giga"] == "S2", "govt_latitude"].iloc[0]
    )
    assert "school_name" not in loaded.columns


def test_delta_load_when_schools_df_omitted() -> None:
    delta = FakeDelta(
        pd.DataFrame(
            {
                "school_id_giga": ["S1"],
                "latitude": [41.4],
                "longitude": [19.4],
            }
        )
    )

    loaded = TelemetryLoader().load(
        telemetry_df=_without_local_time(),
        country_iso3="XXX",
        delta_store=delta,
    )

    assert delta.calls == ["XXX"]
    assert loaded["govt_latitude"].iloc[0] == 41.4
    assert loaded["govt_longitude"].iloc[0] == 19.4


def test_existing_govt_pins_skip_delta_on_query_path() -> None:
    delta = FakeDelta(
        pd.DataFrame(
            {"school_id_giga": ["S1"], "latitude": [41.5], "longitude": [19.5]}
        )
    )
    db = FakeDB(
        frame=_telemetry(govt_latitude=41.7, govt_longitude=19.7)
    )

    loaded = TelemetryLoader().load(
        query_name="fetch_spatial_confidence_ledger",
        query_params={
            "country_iso3": "XXX",
            "start_date": "2026-01-01",
            "end_date": "2026-08-05",
            "min_app_version": "2.0.2",
        },
        db=db,
        delta_store=delta,
    )

    assert db.tested is True
    assert "XXX" in db.queries[0]
    assert delta.calls == []
    assert loaded["govt_latitude"].iloc[0] == pytest.approx(41.7)


def test_latitude_alias_on_telemetry_skips_delta() -> None:
    delta = FakeDelta(
        pd.DataFrame(
            {"school_id_giga": ["S1"], "latitude": [0.0], "longitude": [0.0]}
        )
    )

    loaded = TelemetryLoader().load(
        telemetry_df=_telemetry(latitude=41.9, longitude=19.9),
        country_iso3="XXX",
        delta_store=delta,
    )

    assert delta.calls == []
    assert loaded["govt_latitude"].iloc[0] == pytest.approx(41.9)
    assert "latitude" not in loaded.columns


def test_query_without_pins_uses_country_from_params() -> None:
    raw = _without_local_time().drop(columns=["govt_latitude"], errors="ignore")
    delta = FakeDelta(
        pd.DataFrame(
            {"school_id_giga": ["S1"], "latitude": [41.6], "longitude": [19.6]}
        )
    )
    db = FakeDB(frame=raw)

    loaded = TelemetryLoader().load(
        query_name="fetch_spatial_confidence_ledger",
        query_params={
            "country_iso3": "XXX",
            "start_date": "2026-01-01",
            "end_date": "2026-08-05",
            "min_app_version": "2.0.2",
        },
        db=db,
        delta_store=delta,
    )

    assert delta.calls == ["XXX"]
    assert loaded["govt_latitude"].iloc[0] == 41.6


def test_skips_clients_when_frame_is_already_enriched() -> None:
    loaded = TelemetryLoader().load(
        telemetry_df=_telemetry(govt_latitude=41.7, govt_longitude=19.7)
    )

    assert loaded["govt_latitude"].iloc[0] == 41.7
    for column in LOCAL_TIME_COLUMNS:
        assert column in loaded.columns


def test_test_connection_failure_raises_before_query() -> None:
    db = FakeDB(ok=False)

    with pytest.raises(ConnectionError, match="connection test failed"):
        TelemetryLoader().load(
            query_name="fetch_spatial_confidence_ledger",
            query_params={"country_iso3": "XXX"},
            db=db,
        )

    assert db.tested is True
    assert db.queries == []


def test_schools_frame_requires_latitude_and_longitude() -> None:
    schools = pd.DataFrame({"school_id_giga": ["S1"], "latitude": [41.0]})

    with pytest.raises(ValueError, match="longitude"):
        TelemetryLoader().load(
            telemetry_df=_telemetry(),
            schools_df=schools,
        )


def test_reads_csv_ledger(tmp_path: Path) -> None:
    path = tmp_path / "XXX_spatial_confidence_ledger.csv"
    _telemetry(govt_latitude=41.8, govt_longitude=19.8).to_csv(path, index=False)

    loaded = TelemetryLoader().load(file_path=path)

    assert loaded["school_id_giga"].iloc[0] == "S1"
    assert loaded["govt_latitude"].iloc[0] == pytest.approx(41.8)


def test_summarize_governance_counts_ambient_and_hotspot_rows() -> None:
    from src.spatial_intelligence.spatial_profiler import SpatialProfiler

    frame = pd.DataFrame(
        [
            _telemetry_row(
                device_id="D1",
                detected_wifi_bssid=None,
                detected_wifi_ssid=None,
                detected_location_accuracy=10.0,
                is_operational_hours=True,
                govt_latitude=41.33,
                govt_longitude=19.82,
            ),
            _telemetry_row(
                device_id="D2",
                detected_wifi_bssid=":".join(f"{n:02x}" for n in range(6)),
                detected_wifi_ssid="iPhone",
                detected_location_accuracy=30.0,
                is_operational_hours=False,
                local_hour=22,
                govt_latitude=41.33,
                govt_longitude=19.82,
            ),
        ]
    )

    summary = SpatialProfiler(frame).summarize_governance()

    assert summary["total_records"] == 2
    assert summary["ambient_scans"] == 1
    assert summary["ambient_pct"] == 50.0
    assert summary["hotspot_scans"] == 1
    assert summary["hotspot_pct"] == 50.0
    assert summary["mean_accuracy_m"] == 20.0
    assert summary["operational_hours_pct"] == 50.0


def test_facility_validator_reuses_spatial_summary() -> None:
    from src.spatial_intelligence.facility_validator import FacilityValidator

    validator = FacilityValidator(
        telemetry_df=_telemetry(
            govt_latitude=41.33,
            govt_longitude=19.82,
            detected_wifi_bssid=":".join(f"{n:02x}" for n in range(6)),
            detected_location_accuracy=20.0,
            school_name="School One",
        )
    )

    assert validator.mobility_analyzer.profiler is None
    assert validator.mobility_analyzer.facility_summary is validator.facility_summary
    assert validator.facility_summary["school_id_giga"].iloc[0] == "S1"

    audit_summary = validator.summarize_national_audit()
    assert audit_summary["total_facilities"] == 1
    assert audit_summary["stationary_facilities"] == 0
    assert audit_summary["stationary_pct"] == 0.0
    assert audit_summary["verified_accurate"] == 0
    assert audit_summary["govt_pin_mismatch"] == 0
    assert audit_summary["campus_dispersion"] == 0
    assert "bssid_spatial_splits" in audit_summary
    assert "hotspot_tethered_facilities" in audit_summary
    assert "mean_hardware_health_score" in audit_summary


def _without_local_time(frame: pd.DataFrame | None = None, **overrides) -> pd.DataFrame:
    raw = frame if frame is not None else _telemetry(**overrides)
    drop = [column for column in (*LOCAL_TIME_COLUMNS, "is_operational_hours") if column in raw.columns]
    return raw.drop(columns=drop)


def test_enriched_frame_is_reused_with_or_without_a_country_code(caplog) -> None:
    delta = FakeDelta(pd.DataFrame({"school_id_giga": ["S1"], "latitude": [0.0], "longitude": [0.0]}))
    telemetry = _telemetry(govt_latitude=41.7, govt_longitude=19.7)
    hour = telemetry["local_hour"].iloc[0]

    with caplog.at_level(logging.INFO, logger="src.utils.data_loader"):
        plain = TelemetryLoader().load(telemetry_df=telemetry, delta_store=delta)
        with_country = TelemetryLoader().load(
            telemetry_df=telemetry,
            country_iso3="XXX",
            delta_store=delta,
        )

    assert delta.calls == []
    assert plain["local_hour"].iloc[0] == hour
    assert with_country["govt_latitude"].iloc[0] == pytest.approx(41.7)
    assert len(caplog.records) == 1
    assert "XXX" not in caplog.records[0].getMessage()


def test_partial_or_null_local_time_raises() -> None:
    partial = _telemetry().drop(columns=["local_hour"])
    with pytest.raises(ValueError, match="partial"):
        TelemetryLoader().load(telemetry_df=partial)

    null_hour = _telemetry()
    null_hour.loc[0, "local_hour"] = None
    with pytest.raises(ValueError, match="local_hour"):
        TelemetryLoader().load(telemetry_df=null_hour)

    null_timestamp = _telemetry()
    null_timestamp.loc[0, "local_created_timestamp"] = pd.NaT
    with pytest.raises(ValueError, match="local_created_timestamp"):
        TelemetryLoader().load(telemetry_df=null_timestamp)


def test_unenriched_frame_with_country_code_merges_pins_then_local_time() -> None:
    delta = FakeDelta(
        pd.DataFrame({"school_id_giga": ["S1"], "latitude": [41.4], "longitude": [19.4]})
    )

    loaded = TelemetryLoader().load(
        telemetry_df=_without_local_time(),
        country_iso3="XXX",
        delta_store=delta,
    )

    assert delta.calls == ["XXX"]
    assert loaded["govt_latitude"].iloc[0] == 41.4
    assert "local_hour" in loaded.columns
    assert "is_operational_hours" not in loaded.columns


def test_missing_pin_source_raises() -> None:
    with pytest.raises(ValueError, match="country_iso3"):
        TelemetryLoader().load(telemetry_df=_without_local_time())


def test_enriched_matching_schools_df_keeps_frame_pins() -> None:
    schools = pd.DataFrame({"school_id_giga": ["S1"], "latitude": [41.7], "longitude": [19.7]})

    loaded = TelemetryLoader().load(
        telemetry_df=_telemetry(govt_latitude=41.7, govt_longitude=19.7),
        schools_df=schools,
    )

    assert loaded["govt_latitude"].iloc[0] == pytest.approx(41.7)


def test_enriched_schools_df_mismatch_raises() -> None:
    schools = pd.DataFrame({"school_id_giga": ["S1"], "latitude": [42.7], "longitude": [19.7]})

    with pytest.raises(ValueError, match="1"):
        TelemetryLoader().load(
            telemetry_df=_telemetry(govt_latitude=41.7, govt_longitude=19.7),
            schools_df=schools,
        )


def test_enriched_null_frame_pin_against_schools_df_raises() -> None:
    schools = pd.DataFrame({"school_id_giga": ["S1"], "latitude": [41.7], "longitude": [19.7]})
    telemetry = _telemetry(govt_latitude=float("nan"), govt_longitude=float("nan"))

    with pytest.raises(ValueError, match="1"):
        TelemetryLoader().load(telemetry_df=telemetry, schools_df=schools)


def test_enriched_subset_schools_df_leaves_other_pins() -> None:
    schools = pd.DataFrame({"school_id_giga": ["S1"], "latitude": [41.7], "longitude": [19.7]})
    telemetry = pd.DataFrame(
        [
            _telemetry_row(school_id_giga="S1", govt_latitude=41.7, govt_longitude=19.7),
            _telemetry_row(school_id_giga="S2", device_id="D2", govt_latitude=42.0, govt_longitude=19.0),
        ]
    )

    loaded = TelemetryLoader().load(telemetry_df=telemetry, schools_df=schools)

    assert loaded.loc[loaded["school_id_giga"] == "S2", "govt_latitude"].iloc[0] == pytest.approx(42.0)


def test_all_null_govt_columns_with_country_code_load_delta() -> None:
    delta = FakeDelta(
        pd.DataFrame({"school_id_giga": ["S1"], "latitude": [41.5], "longitude": [19.5]})
    )
    telemetry = _without_local_time(govt_latitude=float("nan"), govt_longitude=float("nan"))

    loaded = TelemetryLoader().load(
        telemetry_df=telemetry,
        country_iso3="XXX",
        delta_store=delta,
    )

    assert delta.calls == ["XXX"]
    assert loaded["govt_latitude"].iloc[0] == 41.5


def test_rejects_unsupported_file_suffix(tmp_path: Path) -> None:
    path = tmp_path / "ledger.txt"
    path.write_text("not telemetry")

    with pytest.raises(ValueError, match=".csv or .parquet"):
        TelemetryLoader().load(file_path=path)
