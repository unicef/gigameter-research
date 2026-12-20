"""Synthetic ADR 0021 regressions at the row and fix-event boundaries."""

import pandas as pd
import pytest

from src.spatial_intelligence.config import DEFAULT_CONFIG
from src.spatial_intelligence.fix_events import build_fix_event_table, mark_fix_events


def _row(second: int, **overrides) -> dict:
    when = pd.Timestamp("2026-01-03 10:00:00") + pd.Timedelta(seconds=second)
    return {
        "school_id_giga": "QQA-a",
        "device_id": "unit",
        "detected_latitude": 10.0,
        "detected_longitude": 20.0,
        "detected_location_accuracy": 10.0,
        "detected_wifi_bssid": "north",
        "created_timestamp": when.tz_localize("UTC"),
        "local_created_timestamp": when,
        "local_hour": when.hour,
        "local_date": when.date(),
        **overrides,
    }


def test_direct_mark_preserves_legacy_global_order_without_identity_collisions() -> None:
    frame = pd.DataFrame([
        _row(0, device_id="z"),
        _row(1, device_id=None, browser_id="b"),
        _row(2, device_id="a"),
        _row(3, device_id="browser:b"),
        _row(4, device_id=None),
    ])
    frame["measurement_id"] = pd.array([1, 2, 3, 4, 5], dtype="Int64")
    marked = mark_fix_events(frame)
    assert marked["evidence_device_key"].tolist() == [
        "hardware:a", "browser:b", "hardware:browser:b", "nullrow:5", "hardware:z"
    ]
    assert marked["fix_run_id"].nunique() == len(frame)
    assert marked["device_id"].isna().sum() == 2
    events = build_fix_event_table(marked)
    assert events["evidence_device_key"].tolist() == marked["evidence_device_key"].tolist()


def test_school_change_breaks_burst_but_not_browser_run_or_carried_state() -> None:
    rows = pd.DataFrame([
        _row(0),
        _row(1, school_id_giga="QQA-b"),
        _row(2, school_id_giga="QQA-b", detected_wifi_bssid="south"),
        _row(3, school_id_giga="QQA-c", detected_wifi_bssid="south"),
    ]).assign(device_id=None, browser_id="shared")
    saturday = DEFAULT_CONFIG.with_overrides(workdays=(5,))
    marked = mark_fix_events(rows, saturday)
    assert marked["fix_run_id"].nunique() == 1
    assert marked["fix_event_id"].nunique() == 4
    assert marked["fix_origin_bssid"].tolist() == ["north"] * 4
    assert marked["fix_carried"].tolist() == [False, False, True, True]
    assert marked["is_workday"].all()
    assert build_fix_event_table(marked)["school_id_giga"].tolist() == ["QQA-a", "QQA-b"]
    assert not mark_fix_events(rows.iloc[2:])["fix_carried"].any()


@pytest.mark.parametrize("measurements", [None, [2, 1, 3], [1, 1, 1]])
def test_shuffled_ties_produce_the_same_events_and_carried_fixes(measurements) -> None:
    rows = pd.DataFrame([
        _row(0, detected_wifi_bssid="south"),
        _row(0, detected_wifi_bssid="north"),
        _row(1, detected_wifi_bssid="north"),
    ])
    if measurements is not None:
        rows["measurement_id"] = measurements

    marked = mark_fix_events(rows).reset_index(drop=True)
    shuffled = mark_fix_events(rows.iloc[::-1].reset_index(drop=True))
    pd.testing.assert_frame_equal(marked, shuffled.reset_index(drop=True))
    assert marked["fix_carried"].tolist() == [False, True, False]
    assert marked["fix_origin_bssid"].tolist() == ["north"] * 3


@pytest.mark.parametrize("devices", [[None, "unit"], ["unit", None]])
def test_recovery_retains_mixed_provenance_but_not_hardware_in_later_event(devices) -> None:
    rows = pd.DataFrame([
        _row(0, device_id=devices[0]),
        _row(1, device_id=devices[1]),
        _row(2, device_id=None, detected_latitude=11.0),
        _row(3, device_id="unit", detected_latitude=12.0),
    ]).assign(browser_id="shared")
    marked = mark_fix_events(rows)
    pd.testing.assert_series_equal(marked["device_id"], rows["device_id"])
    events = build_fix_event_table(marked)
    assert events["evidence_device_key"].tolist() == ["hardware:unit"] * 3
    assert events["row_count"].tolist() == [2, 1, 1]
    assert events["device_id"].fillna("missing").tolist() == ["unit", "missing", "unit"]
    assert events["has_standin"].tolist() == [True, True, False]


def test_unidentified_events_stay_isolated_and_empty_tables_keep_provenance() -> None:
    rows = pd.DataFrame([
        _row(0, device_id=None, browser_id="alone"),
        _row(1, device_id=None),
        _row(2, device_id=None, detected_wifi_bssid="south"),
    ])
    events = build_fix_event_table(rows, include_carried=True)
    assert events["device_id"].isna().all()
    assert events["evidence_device_key"].nunique() == 3
    assert events["evidence_device_key"].str.startswith("nullrow:").sum() == 2
    assert events["has_standin"].tolist() == [True, False, False]
    assert not events["fix_carried"].any()

    empty = build_fix_event_table(rows.assign(detected_longitude=None))
    assert empty.empty
    assert {"device_id", "evidence_device_key", "has_standin"} <= set(empty.columns)
    assert empty["has_standin"].dtype == bool
