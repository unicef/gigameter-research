"""Smoke test: every dashboard tab renders on a synthetic ledger build, with no Delta call."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List

import pandas as pd
import pytest
from ledger_fixtures import coverage_row, ledger_row
from spatial_fixtures import example_a, example_b, example_c

from src.utils.ledger_build import COVERAGE_SQL, GitState, build_ledgers
from src.utils.ledger_source import QueryStats, SourceResult

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from tabs.common import FACILITY_KEY, TAB_AUDIT, TAB_DEVICE, TAB_FACILITY, TAB_KEY  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app.py"
COUNTRY = "QQA"
BUILD_ID = "20261210T171500Z-abc1234"
DATA_AS_OF = "2026-12-10T17:15:00Z"
SNAPSHOT_ONLY_SCHOOL = "SCH_X"


def _examples() -> pd.DataFrame:
    return pd.concat([example_a(), example_b(), example_c()], ignore_index=True)


def _source_rows(examples: pd.DataFrame) -> pd.DataFrame:
    """The examples as ledger query rows: raw facts, no pins and no local time."""
    return pd.DataFrame(
        [
            ledger_row(
                measurement_id,
                COUNTRY,
                example.school_id_giga,
                example.created_timestamp.removesuffix("Z"),
                school_name=example.school_name,
                device_id=example.device_id,
                detected_latitude=example.detected_latitude,
                detected_longitude=example.detected_longitude,
                detected_location_accuracy=example.detected_location_accuracy,
                detected_wifi_ssid=example.detected_wifi_ssid,
                detected_wifi_bssid=example.detected_wifi_bssid,
                bssid_count=int(example.detected_wifi_bssid is not None),
            )
            for measurement_id, example in enumerate(examples.itertuples(), start=1)
        ]
    )


def _coverage(rows: pd.DataFrame) -> pd.DataFrame:
    months = rows["created_timestamp"].dt.strftime("%Y-%m")
    return pd.DataFrame(
        [
            coverage_row(COUNTRY, month, len(group), len(group), group.nunique(), group.nunique())
            for month, group in rows["school_id_giga"].groupby(months)
        ]
    )


def _pins(examples: pd.DataFrame, unpinned: Iterable[str]) -> pd.DataFrame:
    """Delta's table: each example school's pin, minus `unpinned`, plus a school with no rows."""
    pins = (
        examples.drop_duplicates("school_id_giga")[["school_id_giga", "govt_latitude", "govt_longitude"]]
        .rename(columns={"govt_latitude": "latitude", "govt_longitude": "longitude"})
    )
    pins = pins[~pins["school_id_giga"].isin(list(unpinned))]
    snapshot_only = pd.DataFrame({"school_id_giga": [SNAPSHOT_ONLY_SCHOOL], "latitude": [10.5], "longitude": [20.5]})
    return pd.concat([pins, snapshot_only], ignore_index=True)


def _write_build(root: Path, *, unpinned: Iterable[str] = ()) -> None:
    """Write a QQA build and its LATEST under `root` through the ledger build itself."""
    examples = _examples()
    rows = _source_rows(examples)
    coverage = _coverage(rows)
    pins = _pins(examples, unpinned)

    class Source:
        kind = "fake"

        def fetch(self, sql, params, *, build_id):
            frame = coverage if sql == COVERAGE_SQL.read_text() else rows
            return SourceResult(frame=frame.copy(), stats=QueryStats("query-1", 1.0, 0.5))

    class Delta:
        def table_version(self, iso3):
            return 7

        def load_table(self, iso3):
            return pins.copy()

    summary = build_ledgers(
        source=Source(),
        delta_store=Delta(),
        ledger_root=root,
        clock=lambda: datetime(2026, 12, 10, 17, 15, tzinfo=timezone.utc),
        git=GitState(commit="abc1234" + "0" * 33, short_sha="abc1234"),
    )
    assert summary.build_id == BUILD_ID
    assert list(summary.built) == [COUNTRY], summary.failed


@pytest.fixture
def delta_calls(monkeypatch) -> List[tuple]:
    """Every Delta Sharing client construction; each one also raises."""
    calls: List[tuple] = []

    def refuse(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("the dashboard constructed a Delta Sharing client")

    monkeypatch.setattr("gigaspatial.core.io.DeltaSharingDataStore", refuse)
    return calls


def _start(root: Path, monkeypatch) -> AppTest:
    monkeypatch.setenv("GIGAMETER_LEDGER_DIR", str(root))
    monkeypatch.setenv("GIGAMETER_AUTH_DISABLED", "1")
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.run()
    return at


@pytest.fixture
def app(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path)
    return _start(tmp_path, monkeypatch)


def _assert_clean(at: AppTest) -> None:
    assert not at.exception, [e.message for e in at.exception]
    assert not at.error, [e.value for e in at.error]


def _metric_labels(at: AppTest) -> set:
    return {m.label for m in at.metric}


def _metric_value(at: AppTest, label: str) -> str:
    return next(m.value for m in at.metric if m.label == label)


def _sidebar_text(at: AppTest) -> str:
    return "\n".join(c.value for c in at.sidebar.caption)


def _render_every_tab(at: AppTest) -> None:
    _assert_clean(at)
    assert any(COUNTRY in t.value for t in at.title)
    assert "Fix events" in _metric_labels(at)

    at.session_state[TAB_KEY] = TAB_AUDIT
    at.run()
    _assert_clean(at)
    assert {"Submit correction", "Strategy agreement", "Other entity nearby"} <= _metric_labels(at)

    at.session_state[FACILITY_KEY] = "SCH_C"
    at.session_state[TAB_KEY] = TAB_FACILITY
    at.run()
    _assert_clean(at)
    assert any("BSSID spatial split" in w.value for w in at.warning)
    assert "Hardware score" in _metric_labels(at)
    assert _metric_value(at, "Pins") == "entity pins"

    at.session_state[TAB_KEY] = TAB_DEVICE
    at.run()
    _assert_clean(at)
    assert {"Evidence days", "Transitions", "Inside geofence"} <= _metric_labels(at)


def test_every_tab_renders_without_a_delta_client(app, delta_calls):
    _render_every_tab(app)
    assert delta_calls == []


def test_banner_shows_the_build_and_track_3_reads_its_pins_snapshot(app):
    _assert_clean(app)
    banner = _sidebar_text(app)
    assert DATA_AS_OF in banner
    assert BUILD_ID in banner
    assert "Schools without a pin: 0 · rows without a pin: 0" in banner
    assert "Pins snapshot of this build (4 pins)" in banner


def test_schools_without_a_pin_are_counted_in_the_banner_and_every_tab_renders(
    tmp_path, monkeypatch, delta_calls
):
    _write_build(tmp_path, unpinned=["SCH_B"])
    at = _start(tmp_path, monkeypatch)

    banner = _sidebar_text(at)
    assert f"Schools without a pin: 1 · rows without a pin: {len(example_b())}" in banner
    assert "Pins snapshot of this build (3 pins)" in banner
    _render_every_tab(at)
    assert delta_calls == []


def test_no_builds_names_the_variable_and_the_resolved_path(tmp_path, monkeypatch, delta_calls):
    legacy = tmp_path / COUNTRY
    legacy.mkdir()
    examples = _examples()
    examples.to_csv(legacy / f"{COUNTRY}_spatial_confidence_ledger.csv", index=False)

    at = _start(tmp_path, monkeypatch)

    assert not at.exception, [e.message for e in at.exception]
    message = "\n".join(e.value for e in at.error)
    assert "GIGAMETER_LEDGER_DIR" in message
    assert str(tmp_path) in message
    assert not at.tabs
    assert not at.metric


def _device_metric(at: AppTest, label: str) -> str:
    return next(m.proto.help for m in at.metric if m.label == label)


def test_geofence_slider_only_changes_device_audit(app):
    # AppTest does not send the active tab back, so it is set before each run.
    app.session_state[TAB_KEY] = TAB_DEVICE
    app.run()
    assert "within 200 m" in _device_metric(app, "Inside geofence")
    build = [c.value for c in app.sidebar.caption if "Audit built" in c.value]
    assert len(build) == 1

    app.slider[0].set_value(50)
    app.session_state[TAB_KEY] = TAB_DEVICE
    app.run()
    _assert_clean(app)
    assert "within 50 m" in _device_metric(app, "Inside geofence")
    assert [c.value for c in app.sidebar.caption if "Audit built" in c.value] == build


def test_password_gate_fails_closed_when_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGAMETER_AUTH_DISABLED", raising=False)
    monkeypatch.setenv("GIGAMETER_LEDGER_DIR", str(tmp_path))
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.run()

    assert not at.exception, [e.message for e in at.exception]
    assert any("not configured" in e.value.lower() for e in at.error)
    assert not at.tabs
    assert not at.text_input
    assert not at.metric


def test_password_gate_renders_prompt_and_blocks_tabs(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGAMETER_AUTH_DISABLED", raising=False)
    monkeypatch.setenv("GIGAMETER_LEDGER_DIR", str(tmp_path))
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.secrets["password"] = "test-pass"
    at.run()

    _assert_clean(at)
    assert any(ti.label == "Password" for ti in at.text_input)
    assert any(b.label == "Sign in" for b in at.button)
    assert not at.tabs
    assert not at.metric
