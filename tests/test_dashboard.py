"""Dashboard tests on synthetic ledger builds: the country index, the Run-gated audit, and every tab, with no Delta call."""

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Sequence

import pandas as pd
import pytest
from ledger_fixtures import coverage_row, ledger_row
from spatial_fixtures import example_a, example_b, example_c

from src.utils.ledger_build import COVERAGE_SQL, GitState, build_ledgers
from src.utils.ledger_source import QueryStats, SourceResult

st = pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from tabs.common import DEVICE_KEY, DEVICE_SCHOOL_KEY, FACILITY_KEY, TAB_AUDIT, TAB_DEVICE, TAB_FACILITY, TAB_KEY  # noqa: E402
from tabs.tab_03_facility_truth import DEVICE_IDS_KEY  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app.py"
AUDIT_PAGE = "views/country_audit.py"
COUNTRY = "QQA"
OTHER_COUNTRY = "QQB"
BUILD_ID = "20261210T171500Z-abc1234"
DATA_AS_OF = "2026-12-10T17:15:00Z"
DATA_AS_OF_READABLE = "10 Dec 2026, 17:15 UTC"
SNAPSHOT_ONLY_SCHOOL = "SCH_X"
JUNE = (date(2026, 6, 1), date(2026, 6, 30))


def _examples() -> pd.DataFrame:
    return pd.concat([example_a(), example_b(), example_c()], ignore_index=True)


def _source_rows(examples: pd.DataFrame, countries: Sequence[str], versions: Dict[str, str]) -> pd.DataFrame:
    """The examples as ledger query rows for each country: raw facts, no pins and no local time."""
    rows = []
    for iso3 in countries:
        for example in examples.itertuples():
            rows.append(
                ledger_row(
                    len(rows) + 1,
                    iso3,
                    example.school_id_giga,
                    example.created_timestamp.removesuffix("Z"),
                    school_name=example.school_name,
                    device_id=example.device_id,
                    browser_id=getattr(example, "browser_id", None),
                    detected_latitude=example.detected_latitude,
                    detected_longitude=example.detected_longitude,
                    detected_location_accuracy=example.detected_location_accuracy,
                    detected_wifi_ssid=example.detected_wifi_ssid,
                    detected_wifi_bssid=example.detected_wifi_bssid,
                    bssid_count=int(example.detected_wifi_bssid is not None),
                    app_version=versions.get(example.school_id_giga, "2.0.3"),
                )
            )
    return pd.DataFrame(rows)


def _coverage(rows: pd.DataFrame) -> pd.DataFrame:
    months = rows["created_timestamp"].dt.strftime("%Y-%m")
    return pd.DataFrame(
        [
            coverage_row(iso3, month, len(group), len(group), group.nunique(), group.nunique())
            for (iso3, month), group in rows["school_id_giga"].groupby([rows["iso3_code"], months])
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


def _write_build(
    root: Path,
    *,
    countries: Sequence[str] = (COUNTRY,),
    unpinned: Iterable[str] = (),
    versions: Dict[str, str] | None = None,
    examples: pd.DataFrame | None = None,
) -> None:
    """Write a build and LATEST per country under `root` through the ledger build itself."""
    if examples is None:
        examples = _examples()
    rows = _source_rows(examples, countries, versions or {})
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
    assert sorted(summary.built) == sorted(countries), summary.failed


@pytest.fixture(autouse=True)
def _fresh_caches():
    """The audit cache and loaders are process-wide, so each test starts cold."""
    st.cache_resource.clear()
    st.cache_data.clear()
    yield
    st.cache_resource.clear()
    st.cache_data.clear()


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


def _open_audit(at: AppTest, country: str = COUNTRY) -> AppTest:
    at.query_params["country"] = country
    at.switch_page(AUDIT_PAGE)
    at.run()
    return at


def _button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


def _run(at: AppTest) -> AppTest:
    _button(at, "Run").click()
    at.run()
    return at


@pytest.fixture
def audit(tmp_path, monkeypatch, delta_calls):
    """The QQA audit page after Run."""
    _write_build(tmp_path)
    return _run(_open_audit(_start(tmp_path, monkeypatch)))


def _assert_clean(at: AppTest) -> None:
    assert not at.exception, [e.message for e in at.exception]
    assert not at.error, [e.value for e in at.error]


def _metric_labels(at: AppTest) -> set:
    return {m.label for m in at.metric}


def _metric_value(at: AppTest, label: str) -> str:
    return next(m.value for m in at.metric if m.label == label)


def _sidebar_text(at: AppTest) -> str:
    return "\n".join([c.value for c in at.sidebar.caption] + [m.value for m in at.sidebar.markdown])


def _main_markdown(at: AppTest) -> str:
    return "\n".join(m.value for m in at.main.markdown)


ACTION_CARDS = ["Submit correction", "Field verify", "Await data", "No action"]


def _render_every_tab(at: AppTest) -> None:
    _assert_clean(at)
    assert any(COUNTRY in t.value for t in at.title)
    assert "Fix events" in _metric_labels(at)
    assert {"**Scale**", "**Signal quality**"} <= {c.value for c in at.main.caption}

    at.session_state[TAB_KEY] = TAB_AUDIT
    at.run()
    _assert_clean(at)
    assert [m.label for m in at.metric] == ACTION_CARDS
    assert all("of facilities" in (m.delta or "") for m in at.metric)
    headers = _main_markdown(at)
    for text in ("Track 1: location truth", "Track 2: hardware integrity", "Track 3: entity attribution"):
        assert text in headers, text
    panel_rows = {row[0]: row[1] for table in at.dataframe[:5] for row in table.value.itertuples(index=False)}
    for label in ("Verified", "High", "Medium", "Low", "Strategy agreement", "Resolved by name match",
                  "Stationary-anchored", "Coherence penalty", "BSSID spatial split", "Hotspot-tethered",
                  "Commuter in anchor", "Relocated device", "Consistent", "Other entity nearby", "Unresolved"):
        assert label in panel_rows, label
    assert len(panel_rows) == 21
    assert "HIGH confidence" not in panel_rows
    facilities = at.dataframe[-1].value
    assert set(facilities["country_iso3"]) == {COUNTRY}
    assert facilities["entity_pins_verified"].all()
    assert {
        "real_device_count", "evidence_device_count", "support_basis", "action_hold_reason",
        "action_hold_reasons", "g2_priority", "pin_offset_advisory", "effective_workdays",
    } <= set(facilities)
    assert "evidence_device_key" not in facilities

    at.session_state[FACILITY_KEY] = "SCH_C"
    at.session_state[TAB_KEY] = TAB_FACILITY
    at.run()
    _assert_clean(at)
    assert any("BSSID spatial split" in w.value for w in at.warning)
    assert "Hardware score" in _metric_labels(at)
    assert "Pins" not in _metric_labels(at)
    assert any("Pin layer: entity pins" in c.value for c in at.main.caption)
    assert not any(" 1 devices" in c.value for c in at.main.caption)

    at.session_state[TAB_KEY] = TAB_DEVICE
    at.run()
    _assert_clean(at)
    assert {"Evidence days", "Transitions", "Inside geofence"} <= _metric_labels(at)
    assert _metric_value(at, "Noise share").count(".") == 1
    assert _metric_value(at, "Inside geofence").count(".") == 1
    device = at.selectbox(key="selected_device")
    assert all(" days · " in label or " day · " in label for label in device.options)
    assert not device.options[0].startswith("DEV_")


# -------------------------------------------------------------------
# Country coverage index
# -------------------------------------------------------------------
OVERVIEW_COLUMNS = [
    "iso3",
    "audit_cached",
    "coverage_pct",
    "rows_with_coords",
    "latest_schools_with_coords",
    "pins",
    "pins_with_coords_pct",
    "span_utc",
    "flags",
]


def _index(at: AppTest) -> pd.DataFrame:
    (table,) = at.dataframe
    return table.value


def _show_view(at: AppTest, view: str) -> pd.DataFrame:
    at.segmented_control(key="index_view").set_value(view)
    at.run()
    _assert_clean(at)
    return _index(at)


def test_the_index_lists_every_country_from_its_manifest(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, countries=(COUNTRY, OTHER_COUNTRY))

    at = _start(tmp_path, monkeypatch)

    _assert_clean(at)
    assert any("Country coverage index" in t.value for t in at.title)
    table = _index(at)
    assert list(table.columns) == OVERVIEW_COLUMNS
    assert sorted(table["iso3"]) == [COUNTRY, OTHER_COUNTRY]
    assert set(table["flags"]) == {""}
    assert [m.label for m in at.metric] == ["Countries", "Rows with coords", "Coord coverage", "Pins", "Audits cached"]
    assert all(m.help for m in at.metric)
    assert _metric_value(at, "Countries") == "2"
    assert _metric_value(at, "Audits cached") == "0 / 4"
    assert any("Data as of 10 Dec 2026, 17:15 UTC" in c.value for c in at.caption)
    assert not at.tabs
    assert delta_calls == []


def test_the_data_health_and_provenance_views_switch_columns(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, countries=(COUNTRY, OTHER_COUNTRY))
    at = _start(tmp_path, monkeypatch)

    health = _show_view(at, "Data health")
    assert list(health.columns) == [
        "iso3",
        "status",
        "null_device_id_rows",
        "schools_without_pin",
        "rows_without_pin",
        "zero_zero_rows",
        "pin_warnings",
    ]
    provenance = _show_view(at, "Provenance")
    assert list(provenance.columns) == [
        "iso3",
        "rows_total",
        "peak_schools_with_coords",
        "peak_schools_any",
        "latest_schools_any",
        "rows_vs_previous",
        "data_as_of",
        "build_id",
    ]
    assert set(provenance["build_id"]) == {BUILD_ID}
    assert list(_show_view(at, "Overview").columns) == OVERVIEW_COLUMNS


def test_a_broken_latest_is_a_row_warning_and_the_index_still_renders(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, countries=(COUNTRY, OTHER_COUNTRY))
    (tmp_path / OTHER_COUNTRY / "LATEST").write_text("20261201T090000Z-abc1234\n")

    at = _start(tmp_path, monkeypatch)

    _assert_clean(at)
    assert any(OTHER_COUNTRY in w.value for w in at.warning)
    assert _index(at)["iso3"].tolist() == [OTHER_COUNTRY, COUNTRY]
    assert _index(at)["flags"].tolist() == ["Unreadable", ""]
    assert _metric_value(at, "Countries") == "1"
    assert at.selectbox(key="index_launcher").options == [COUNTRY]
    statuses = dict(zip(*_show_view(at, "Data health")[["iso3", "status"]].T.values))
    assert statuses[COUNTRY] == "OK"
    assert "20261201T090000Z-abc1234" in statuses[OTHER_COUNTRY]


def test_the_launcher_opens_the_chosen_country(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, countries=(COUNTRY, OTHER_COUNTRY))
    at = _start(tmp_path, monkeypatch)
    assert _button(at, "Open audit").disabled

    at.selectbox(key="index_launcher").set_value(OTHER_COUNTRY)
    at.run()
    _button(at, "Open audit").click()
    at.run()

    _assert_clean(at)
    assert any(f"{OTHER_COUNTRY} spatial audit" in t.value for t in at.title)
    assert at.query_params["country"] == OTHER_COUNTRY


def test_the_audit_page_without_a_country_shows_the_picker(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, countries=(COUNTRY, OTHER_COUNTRY))
    at = _start(tmp_path, monkeypatch)

    at.switch_page(AUDIT_PAGE)
    at.run()

    _assert_clean(at)
    picker = at.selectbox(key="country")
    assert picker.options == [COUNTRY, OTHER_COUNTRY]
    assert any(f"{picker.value} spatial audit" in t.value for t in at.title)


def test_no_builds_names_the_variable_and_the_resolved_path(tmp_path, monkeypatch, delta_calls):
    legacy = tmp_path / COUNTRY
    legacy.mkdir()
    _examples().to_csv(legacy / f"{COUNTRY}_spatial_confidence_ledger.csv", index=False)

    at = _start(tmp_path, monkeypatch)

    assert not at.exception, [e.message for e in at.exception]
    message = "\n".join(e.value for e in at.error)
    assert "GIGAMETER_LEDGER_DIR" in message
    assert str(tmp_path) in message
    assert not at.tabs
    assert not at.metric


# -------------------------------------------------------------------
# Country audit
# -------------------------------------------------------------------
def test_opening_a_country_shows_the_build_and_waits_for_run(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path)

    at = _open_audit(_start(tmp_path, monkeypatch))

    _assert_clean(at)
    assert any(COUNTRY in t.value for t in at.title)
    assert not at.tabs
    assert any("not run" in i.value.lower() for i in at.info)
    banner = _sidebar_text(at)
    assert DATA_AS_OF_READABLE in banner
    assert BUILD_ID in banner
    assert "Not run yet" in banner
    assert "Facility inspector and Device mobility" in banner


def test_every_tab_renders_after_run_without_a_delta_client(audit, delta_calls):
    _render_every_tab(audit)
    assert delta_calls == []


def _browser_examples() -> pd.DataFrame:
    return pd.concat([
        example_a().assign(device_id=None, browser_id=f"synthetic-browser-{i}") for i in range(2)
    ] + [example_b()], ignore_index=True)


def test_browser_only_rows_are_individually_navigable(tmp_path, monkeypatch, delta_calls):
    from tabs import tab_03_facility_truth as inspector

    _write_build(tmp_path, examples=_browser_examples())
    at = _run(_open_audit(_start(tmp_path, monkeypatch)))
    at.session_state[TAB_KEY] = TAB_FACILITY
    at.session_state[FACILITY_KEY] = "SCH_A"
    at.run()
    _assert_clean(at)
    keys = at.session_state[DEVICE_IDS_KEY]
    assert set(keys) == {f"browser:synthetic-browser-{i}" for i in range(2)}
    # AppTest cannot click a grid row. Run the callback with a simulated second-row click.
    with monkeypatch.context() as patch:
        patch.setattr(st, "session_state", at.session_state)
        patch.setattr(inspector, "selected_row", lambda key: 1)
        inspector._open_selected_device("SCH_A")
    assert at.session_state[TAB_KEY] == TAB_DEVICE
    assert at.session_state[DEVICE_SCHOOL_KEY] == "SCH_A"
    at.run()
    _assert_clean(at)
    picker = at.selectbox(key=DEVICE_KEY)
    assert picker.value == keys[1]
    assert picker.label and len(set(picker.options)) == 2
    assert all("browser" in label.lower() and "synthetic-browser-" not in label for label in picker.options)
    assert not any(key in _main_markdown(at) for key in keys)
    assert "Evidence days" in _metric_labels(at)
    assert len(at.get("plotly_chart")) == 4
    assert all(chart.proto.alt for chart in at.get("plotly_chart"))
    assert delta_calls == []


def test_banner_shows_the_build_and_track_3_reads_its_pins_snapshot(audit):
    _assert_clean(audit)
    banner = _sidebar_text(audit)
    assert DATA_AS_OF_READABLE in banner
    assert DATA_AS_OF not in banner
    assert BUILD_ID in banner
    assert "Audited:" not in banner
    assert "Without a pin (whole build): schools 0 · rows 0" in banner
    assert "Pins snapshot of this build (4 pins)" in banner
    assert "Filtered slice" not in _main_markdown(audit)


def test_schools_without_a_pin_are_counted_in_the_banner_and_every_tab_renders(
    tmp_path, monkeypatch, delta_calls
):
    _write_build(tmp_path, unpinned=["SCH_B"])
    at = _run(_open_audit(_start(tmp_path, monkeypatch)))

    banner = _sidebar_text(at)
    assert f"Without a pin (whole build): schools 1 · rows {len(example_b())}" in banner
    assert "Pins snapshot of this build (3 pins)" in banner
    _render_every_tab(at)
    assert delta_calls == []


def test_a_staged_change_shows_pending_until_run(audit):
    audit.date_input(key="staged_dates").set_value(JUNE)
    audit.run()

    _assert_clean(audit)
    assert "Pending changes" in _sidebar_text(audit)
    assert "Filtered slice" not in _main_markdown(audit)
    assert audit.tabs


def test_a_narrowed_run_shows_the_filtered_slice_badge(audit):
    whole = next(c.value for c in audit.sidebar.caption if c.value.startswith("Build:"))

    audit.date_input(key="staged_dates").set_value(JUNE)
    audit.run()
    _run(audit)

    _assert_clean(audit)
    assert "Filtered slice" in _main_markdown(audit)
    assert "Pending changes" not in _sidebar_text(audit)
    sliced = next(c.value for c in audit.sidebar.caption if c.value.startswith("Audited:"))
    assert sliced.split("Audited: ")[1].split(" rows")[0] != whole.split("Build: ")[1].split(" rows")[0]
    _render_every_tab(audit)


def test_an_empty_slice_disables_run(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, versions={"SCH_A": "2.0.4"})
    at = _open_audit(_start(tmp_path, monkeypatch))

    at.multiselect(key="staged_versions").set_value(["2.0.4"])
    at.date_input(key="staged_dates").set_value(JUNE)
    at.run()

    _assert_clean(at)
    assert _button(at, "Run").disabled
    assert any("No rows" in w.value for w in at.sidebar.warning)


def test_a_second_session_shows_a_cached_audit_without_run(audit, tmp_path, monkeypatch):
    other = _open_audit(_start(tmp_path, monkeypatch))

    _assert_clean(other)
    assert other.tabs
    assert "Fix events" in _metric_labels(other)


def test_the_index_marks_a_cached_audit(audit, tmp_path, monkeypatch):
    at = _start(tmp_path, monkeypatch)

    assert dict(zip(_index(at)["iso3"], _index(at)["audit_cached"])) == {COUNTRY: True}
    assert _metric_value(at, "Audits cached") == "1 / 4"
    assert at.selectbox(key="index_launcher").options == [f"{COUNTRY} · cached"]


def _device_metric(at: AppTest, label: str) -> str:
    return next(m.proto.help for m in at.metric if m.label == label)


def test_geofence_slider_only_changes_device_audit(audit):
    # AppTest does not send the active tab back, so it is set before each run.
    audit.session_state[TAB_KEY] = TAB_DEVICE
    audit.run()
    assert "within 200 m" in _device_metric(audit, "Inside geofence")
    build = [c.value for c in audit.sidebar.caption if "Audit built" in c.value]
    assert len(build) == 1

    audit.slider(key="geofence_radius").set_value(50)
    audit.session_state[TAB_KEY] = TAB_DEVICE
    audit.run()
    _assert_clean(audit)
    assert "within 50 m" in _device_metric(audit, "Inside geofence")
    assert [c.value for c in audit.sidebar.caption if "Audit built" in c.value] == build


# -------------------------------------------------------------------
# Display helpers
# -------------------------------------------------------------------
def test_plural_counts_one_and_many():
    from tabs.common import plural

    assert plural(1, "device") == "1 device"
    assert plural(2, "device") == "2 devices"
    assert plural(1_200, "device-day") == "1,200 device-days"


def test_short_ids_lengthen_only_until_unique():
    from tabs.common import short_ids

    assert short_ids(["abcdef0123", "99999999zz"]) == {"abcdef0123": "abcdef01", "99999999zz": "99999999"}
    assert short_ids(["abcdefgh-1", "abcdefgh-2"]) == {"abcdefgh-1": "abcdefgh-1", "abcdefgh-2": "abcdefgh-2"}
    assert short_ids(["short"]) == {"short": "short"}


def test_category_label_is_sentence_case():
    from tabs.common import category_label

    assert category_label("HIGH_MOBILITY") == "High mobility"
    assert category_label("HIGH") == "High"


def test_accuracy_ecdf_labels_sit_inside_the_plot_with_metre_ticks():
    import plotly.express as px

    from src.spatial_intelligence.plot_utils import add_log_x_vline
    from tabs.common import style_accuracy_ecdf

    fig = px.ecdf(pd.DataFrame({"accuracy_m": [10.0, 20.0, 80.0, 300.0]}), x="accuracy_m", log_x=True)
    add_log_x_vline(fig, 10, "full points (10 m)")
    add_log_x_vline(fig, 100, "zero points (100 m)")

    style_accuracy_ecdf(fig)

    assert all(a.y < 1 and a.yanchor == "top" for a in fig.layout.annotations)
    assert [a.text for a in fig.layout.annotations] == ["full points (10 m)", "zero points (100 m)"]
    ticks = dict(zip(fig.layout.xaxis.tickvals, fig.layout.xaxis.ticktext))
    assert {10: "10 m", 20: "20 m", 50: "50 m", 100: "100 m", 200: "200 m"}.items() <= ticks.items()


def test_daily_coverage_devices_axis_starts_at_zero_with_whole_ticks():
    import plotly.graph_objects as go

    from tabs.common import style_daily_coverage

    fig = go.Figure([go.Bar(name="Fix events", y=[5, 9]), go.Scatter(name="Active devices", y=[1, 3], yaxis="y2")])
    fig.update_layout(yaxis2=dict(overlaying="y", side="right"))

    style_daily_coverage(fig)

    axis = fig.layout.yaxis2
    assert axis.rangemode == "tozero"
    assert axis.tick0 == 0 and axis.dtick >= 1 and float(axis.dtick).is_integer()
    assert fig.layout.yaxis.rangemode == "tozero"
    assert fig.data[1].line.color != fig.data[0].marker.color


def test_cluster_traces_give_noise_and_the_dominant_cluster_their_own_colours():
    import plotly.graph_objects as go

    from src.spatial_intelligence.palette import NOISE_COLOR
    from tabs.common import style_cluster_traces

    def figure(*names):
        fig = go.Figure([go.Scatter(name=name) for name in names])
        fig.update_layout(legend_title_text="cluster_label")
        return style_cluster_traces(fig)

    fig = figure("Cluster 0 (dominant)", "Noise / Outlier", "Cluster 1", "Cluster 2 (unsupported)")
    dominant, noise, one, two = (trace.marker.color for trace in fig.data)
    assert noise == NOISE_COLOR
    assert len({dominant, noise, one, two}) == 4
    assert fig.layout.legend.title.text == ""
    reordered = figure("Cluster 2 (unsupported)", "Cluster 1")
    assert [t.marker.color for t in reordered.data] == [two, one]


def test_facility_map_view_fits_the_anchor_pin_and_ring():
    import plotly.graph_objects as go

    from tabs.common import fit_facility_map

    def figure(pin_lat):
        return go.Figure(
            [
                go.Scattermap(name="Facility anchor", lat=[10.0], lon=[20.0]),
                go.Scattermap(name="Official pin", lat=[pin_lat], lon=[20.0]),
                go.Scattermap(name="Geofence (200 m)", lat=[9.998, 10.002], lon=[19.998, 20.002]),
                go.Scattermap(name="Cluster 0", lat=[12.0], lon=[22.0]),
            ]
        )

    near, far = fit_facility_map(figure(10.001)), fit_facility_map(figure(10.1))

    assert near.layout.map.center.lat == pytest.approx(10.0, abs=0.001)
    assert far.layout.map.center.lat == pytest.approx((9.998 + 10.1) / 2)
    assert near.layout.map.zoom > far.layout.map.zoom
    assert near.layout.legend.orientation == "h"


# -------------------------------------------------------------------
# Password gate
# -------------------------------------------------------------------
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
    assert not at.dataframe


def test_password_gate_renders_prompt_and_blocks_every_page(tmp_path, monkeypatch):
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
    assert not at.dataframe


def test_a_deep_link_reaches_its_country_after_sign_in(tmp_path, monkeypatch, delta_calls):
    _write_build(tmp_path, countries=(COUNTRY, OTHER_COUNTRY))
    monkeypatch.delenv("GIGAMETER_AUTH_DISABLED", raising=False)
    monkeypatch.setenv("GIGAMETER_LEDGER_DIR", str(tmp_path))
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.secrets["password"] = "test-pass"
    at.run()
    at.query_params["country"] = OTHER_COUNTRY
    at.switch_page(AUDIT_PAGE)
    at.run()
    assert not at.title or not any(OTHER_COUNTRY in t.value for t in at.title)

    at.text_input[0].input("test-pass")
    _button(at, "Sign in").click()
    at.run()

    _assert_clean(at)
    assert any(f"{OTHER_COUNTRY} spatial audit" in t.value for t in at.title)
