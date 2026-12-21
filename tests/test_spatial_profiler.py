from datetime import datetime, timedelta

import pandas as pd
import pytest

from src.spatial_intelligence import fix_events
from src.spatial_intelligence.config import (
    DEFAULT_CONFIG,
    STRATEGY_GOVT_PROXIMITY,
    STRATEGY_STATIONARY_FIRST,
    STRATEGY_TELEMETRY_DOMINANCE,
)
from src.spatial_intelligence.mobility_analyzer import MobilityAnalyzer
from src.spatial_intelligence.name_match import distinctive_tokens, ssid_matches_name
from src.spatial_intelligence.spatial_profiler import (
    FALLBACK_NO_CLUSTER_IN_RADIUS,
    RESOLVED_BY_AGREEMENT,
    RESOLVED_BY_NAME_MATCH,
    RESOLVED_BY_UNRESOLVED,
    SpatialProfiler,
    is_locally_administered,
)
from spatial_fixtures import (
    A_SITE,
    B_SCHOOL_BSSID,
    B_SITE,
    C_HOME,
    C_PHONE_BSSID,
    C_SCHOOL,
    C_SCHOOL_BSSID,
    ORIGIN,
    example_a,
    example_b,
    example_c,
    frame,
    offset,
    row,
)


def _summary(df, **kwargs):
    profiler = SpatialProfiler(df)
    summary = profiler.build_facility_spatial_summary(**kwargs)
    return profiler, summary.iloc[0]


def _window_frame(hours: list[int], *, day: int = 6) -> pd.DataFrame:
    rows = []
    for hour in hours:
        when = datetime(2026, 7, day, hour, 10)
        rows.append(
            row(
                school="S1",
                device="D1",
                when=when,
                point=(10.0, 20.0),
                accuracy=15.0,
                bssid="fixture-router",
                ssid="fixture",
                govt=(10.0, 20.0),
                school_name="Fixture",
            )
        )
    return frame(rows)


@pytest.mark.parametrize(("country", "workday"), [("UZB", True), ("QQA", False)])
def test_direct_constructors_resolve_saturday_without_filtering_mobility(country, workday):
    start, end = DEFAULT_CONFIG.operational_hours
    telemetry = _window_frame([start, end + 1], day=11)
    profiler = SpatialProfiler(telemetry, country_iso3=country)
    summary = profiler.build_facility_spatial_summary().iloc[0]
    assert summary["anchor_window_events"] == int(workday)
    assert summary["config_hash"] == DEFAULT_CONFIG.config_hash

    mobility = MobilityAnalyzer(telemetry, country_iso3=country)
    events = mobility.build_device_event_table()
    assert events["is_workday"].tolist() == [workday, workday]
    assert events["is_operational_hours"].tolist() == [True, False]


def test_anchor_counts_evidence_once_per_day_but_distinct_devices_is_hardware_only():
    telemetry = _window_frame([9, 10, 11, 12]).assign(
        device_id=["D1", None, None, None], browser_id=["linked", "linked", "D1", "other"]
    )
    profiler, summary = _summary(telemetry)
    cluster = profiler.facility_clusters.iloc[0]
    assert summary["distinct_devices"] == 1
    assert profiler.build_bssid_profiles().iloc[0]["distinct_devices"] == 1
    assert summary["anchor_support_events"] == 4
    assert summary["facility_device_days"] == summary["anchor_support_device_days"] == 3
    assert summary["anchor_support_devices"] == cluster["devices"] == 3
    assert cluster["name_match_device_days"] == 3
    assert summary["anchor_device_ids"] == cluster["device_ids"] == [
        "browser:D1", "browser:other", "hardware:D1",
    ]
    assert profiler.summarize_governance()["devices"] == 3
    assert profiler.plot_daily_coverage().data[1].y.tolist() == [3]


def test_unidentified_scans_do_not_supply_devices_or_support(monkeypatch):
    telemetry = _window_frame([9, 10]).assign(device_id=None, measurement_id=[1, 2])
    profiler, summary = _summary(telemetry)
    assert summary["total_valid_geo_records"] == 2
    assert summary["facility_device_days"] == summary["anchor_support_device_days"] == 0
    assert summary["anchor_support_devices"] == summary["distinct_devices"] == 0
    assert not summary["anchor_supported"]
    assert not summary["ssid_name_match"]
    assert profiler.summarize_governance()["devices"] == 0
    mobility = MobilityAnalyzer(telemetry, fix_event_rows=profiler.fix_event_rows)
    for table in (mobility.generate_facility_mobility_report(), mobility.build_device_event_table()):
        assert table.empty
        assert {"evidence_device_key", "device_id", "mobility_class"} <= set(table)
    assert "error" in mobility.analyze_device_mobility("nullrow:1")

    # Replay the same slice with the pre-S4 identity-only settings.
    monkeypatch.setattr(fix_events, "_EVENT_FIXES", False)
    reference, old = _summary(telemetry)
    assert old["facility_device_days"] == old["anchor_support_devices"] == 2
    assert old["distinct_devices"] == 0
    assert reference.summarize_governance()["devices"] == 2
    assert len(MobilityAnalyzer(telemetry).generate_facility_mobility_report()) == 2


def test_profiler_recomputes_a_missing_operational_hours_flag_from_local_hour():
    start, end = DEFAULT_CONFIG.operational_hours
    profiler = SpatialProfiler(telemetry_df=_window_frame([start, end + 1]))
    profiler.df = profiler.df.drop(columns=["is_operational_hours"])

    governance = profiler.summarize_governance()
    profiles = profiler.build_bssid_profiles()

    assert governance["operational_hours_pct"] == 50.0
    assert int(profiles["operational_hours_obs"].iloc[0]) == 1
    assert int(profiles["out_of_hours_obs"].iloc[0]) == 1


def test_profiler_replaces_a_wrong_operational_hours_stamp_without_changing_local_hour():
    start, _end = DEFAULT_CONFIG.operational_hours
    telemetry = _window_frame([start, start])
    telemetry["local_hour"] = start
    telemetry["is_operational_hours"] = False
    profiler = SpatialProfiler(telemetry_df=telemetry)

    assert profiler.df["local_hour"].tolist() == [start, start]
    assert profiler.summarize_governance()["operational_hours_pct"] == 100.0
    assert int(profiler.build_bssid_profiles()["operational_hours_obs"].iloc[0]) == 2


def test_narrower_operational_hours_drop_anchor_events_and_change_the_hash():
    start, end = DEFAULT_CONFIG.operational_hours
    telemetry = _window_frame([start, end])
    wide = SpatialProfiler(telemetry_df=telemetry).build_facility_spatial_summary()
    narrow_config = DEFAULT_CONFIG.with_overrides(operational_hours=(start, end - 1))
    narrow = SpatialProfiler(telemetry_df=telemetry, config=narrow_config).build_facility_spatial_summary()

    assert int(wide["anchor_window_events"].iloc[0]) == 2
    assert int(narrow["anchor_window_events"].iloc[0]) == 1
    assert narrow_config.config_hash != DEFAULT_CONFIG.config_hash


def test_anchor_window_requires_workday_and_operational_hours_flags():
    profiler = SpatialProfiler(telemetry_df=_window_frame([DEFAULT_CONFIG.operational_hours[0]]))
    original = profiler.fix_events.copy()
    for column in ("is_workday", "is_operational_hours"):
        profiler.fix_events = original.drop(columns=[column])
        with pytest.raises(ValueError, match=column):
            profiler.build_facility_spatial_summary()


def test_example_a_anchor_is_the_router_cluster_far_from_the_pin():
    profiler, s = _summary(example_a())

    assert s["anchor_resolved_by"] == RESOLVED_BY_AGREEMENT
    assert s["strategy_agreement"]
    assert s["anchor_supported"]
    assert s["anchor_support_device_days"] == 3
    assert s["cluster_count"] == 2
    assert s["supported_cluster_count"] == 1
    assert s["empirical_centroid_lat"] == pytest.approx(A_SITE[0], abs=5e-4)
    assert s["govt_displacement_m"] == pytest.approx(15_000, rel=0.02)
    assert FALLBACK_NO_CLUSTER_IN_RADIUS in s["strategy_fallback_reason"]
    assert not s["ssid_name_match"]
    assert s["methodology_version"] == DEFAULT_CONFIG.methodology_version
    assert len(profiler.facility_clusters) == 2


def test_example_b_no_bssid_and_school_ssid_events_form_one_anchor():
    _, s = _summary(example_b())

    assert s["anchor_supported"]
    assert s["supported_cluster_count"] == 1
    assert s["empirical_centroid_lat"] == pytest.approx(B_SITE[0], abs=5e-4)
    assert B_SCHOOL_BSSID in s["anchor_bssids"]
    assert s["ssid_name_match"]
    assert s["split_distance_m"] == 0.0


def test_example_c_strategies_disagree_and_name_match_picks_the_school():
    _, s = _summary(example_c())

    assert s["strategy_candidates"][STRATEGY_GOVT_PROXIMITY] != s["strategy_candidates"][
        STRATEGY_TELEMETRY_DOMINANCE
    ]
    assert not s["strategy_agreement"]
    assert s["anchor_resolved_by"] == RESOLVED_BY_NAME_MATCH
    assert s["empirical_centroid_lat"] == pytest.approx(C_SCHOOL[0], abs=5e-4)
    assert s["empirical_centroid_lon"] == pytest.approx(C_SCHOOL[1], abs=5e-4)
    assert s["govt_displacement_m"] == pytest.approx(307, abs=15)
    assert C_SCHOOL_BSSID in s["anchor_bssids"]
    assert s["split_distance_m"] == pytest.approx(3_200, rel=0.05)
    distances = s["candidate_govt_displacement_m"]
    assert distances[STRATEGY_TELEMETRY_DOMINANCE] > DEFAULT_CONFIG.govt_anchor_radius_m


def test_one_stray_school_ssid_reading_at_home_does_not_count_as_a_name_match():
    df = example_c()
    stray = row(school="SCH_C", device="DEV_C", when=datetime(2026, 6, 3, 12, 0),
                point=offset(C_HOME, 2, 2), accuracy=18.0, bssid=C_SCHOOL_BSSID,
                ssid="Shkolla Delta Epsilon 2.4G", govt=tuple(df[["govt_latitude", "govt_longitude"]].iloc[0]),
                school_name=df["school_name"].iloc[0])
    _, s = _summary(pd.concat([df, frame([stray])], ignore_index=True))

    assert s["anchor_resolved_by"] == RESOLVED_BY_NAME_MATCH
    assert s["empirical_centroid_lat"] == pytest.approx(C_SCHOOL[0], abs=5e-4)


def test_disagreement_without_name_match_leaves_anchor_unresolved():
    df = example_c()
    df["detected_wifi_ssid"] = df["detected_wifi_ssid"].replace(
        "Shkolla Delta Epsilon 2.4G", "Office-Net"
    )
    _, s = _summary(df)

    assert s["anchor_resolved_by"] == RESOLVED_BY_UNRESOLVED
    assert s["anchor_cluster_id"] is None
    assert pd.isna(s["empirical_centroid_lat"])
    assert set(s["candidate_govt_displacement_m"]) == {
        STRATEGY_GOVT_PROXIMITY,
        STRATEGY_TELEMETRY_DOMINANCE,
    }


def test_stationary_first_follows_the_commuters_dominant_cluster():
    df = example_c()
    cfg = DEFAULT_CONFIG.with_overrides(strategies=(STRATEGY_STATIONARY_FIRST,))
    profiler = SpatialProfiler(df, config=cfg)
    device_events = MobilityAnalyzer(
        telemetry_df=df, fix_event_rows=profiler.fix_event_rows
    ).build_device_event_table()
    s = profiler.build_facility_spatial_summary(device_events=device_events).iloc[0]

    assert s["empirical_centroid_lat"] == pytest.approx(C_HOME[0], abs=1e-3)

    no_classes = profiler.build_facility_spatial_summary().iloc[0]
    assert "no_device_classes" in no_classes["strategy_fallback_reason"]


def test_carried_fixes_do_not_make_the_school_router_mobile():
    profiler = SpatialProfiler(example_c())

    assert C_SCHOOL_BSSID not in profiler.mobile_bssids
    rows = profiler.df
    assert rows.loc[rows["detected_wifi_bssid"] == C_PHONE_BSSID, "is_laa_bssid"].all()
    assert not rows.loc[rows["detected_wifi_bssid"] == C_SCHOOL_BSSID, "is_laa_bssid"].any()
    assert rows.loc[rows["detected_wifi_ssid"] == "iPhone", "is_mobile_hotspot"].all()


def test_router_seen_at_two_places_on_several_days_is_mobile():
    start = datetime(2026, 3, 2)
    rows = []
    for day in range(6):
        place = ORIGIN if day < 3 else offset(ORIGIN, 3_000, 0)
        when = start + timedelta(days=day)
        for hour in (9, 14):
            rows.append(
                row(school="SCH_M", device="DEV_M", when=when.replace(hour=hour),
                    point=offset(place, hour, day), accuracy=30.0, bssid="moving-router",
                    ssid="Router", govt=ORIGIN, school_name="School M")
            )
    profiler = SpatialProfiler(frame(rows))

    assert "moving-router" in profiler.mobile_bssids
    assert profiler.df["is_mobile_hotspot"].all()


def test_bssid_profiles_report_fix_events_and_carried_rows():
    profiles = SpatialProfiler(example_c()).build_bssid_profiles()
    school = profiles[profiles["detected_wifi_bssid"] == C_SCHOOL_BSSID].iloc[0]

    assert school["carried_observations"] > 0
    assert school["fix_events"] < school["total_observations"]
    assert not school["is_mobile_bssid"]


def test_locally_administered_bit():
    assert is_locally_administered(C_PHONE_BSSID)
    assert not is_locally_administered(C_SCHOOL_BSSID)
    assert not is_locally_administered(None)
    assert not is_locally_administered("zz")


@pytest.mark.parametrize(
    ("ssid", "name", "expected"),
    [
        ("Shkolla Gamma", "Shkolla 9-vjeçare Gamma", True),
        ("Shkolla Delta Epsilon 2.4G", "Shkolla 9-vjeçare Delta Epsilon", True),
        ("Delta-5G", "Shkolla 9-vjeçare Delta Epsilon", False),
        ("Home-XXXX-5G", "Shkolla e Bashkuar Alfa Beta", False),
        ("Shkolla", "Shkolla 9-vjeçare", False),
        ("School 12 Main", "School 12 Main", True),
        (None, "Shkolla Gamma", False),
    ],
)
def test_ssid_name_match(ssid, name, expected):
    assert ssid_matches_name([ssid], name) is expected


def test_distinctive_tokens_strip_diacritics_and_grade_labels():
    assert distinctive_tokens("Shkolla 9-vjeçare Example School A") == {"example", "a"}
