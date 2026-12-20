"""Synthetic comparisons at the private gate trace boundary."""

from datetime import datetime
from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from scripts import v04_trace as trace


def test_compare_outer_join_exact_numbers_nulls_and_stage_four_action_exception():
    audit = pd.DataFrame({
        "school_id_giga": ["QQA", "QQB"],
        "score_depth": [1.0, 0.0],
        "nearest_other_entity_id": [None, None],
        "recommended_action": ["SUBMIT_CORRECTION", "AWAIT_DATA"],
    })
    after = audit.iloc[::-1].reset_index(drop=True)
    after["nearest_other_entity_id"] = [pd.NA, np.nan]
    assert trace.compare({"analysis": audit}, {"analysis": after}) == {}
    after.loc[1, "score_depth"] = np.nextafter(1.0, 2.0)
    after.loc[1, "nearest_other_entity_id"] = ""
    after.loc[1, "recommended_action"] = "FIELD_VERIFY"
    after.loc[0, "school_id_giga"] = "QQC"
    diff = trace.compare({"analysis": audit}, {"analysis": after})["analysis"]
    assert set(diff.loc[diff.school_id_giga == "QQA", "field"]) == {
        "score_depth", "nearest_other_entity_id", "recommended_action",
    }
    assert set(diff.loc[diff.field == "__row__", "school_id_giga"]) == {"QQB", "QQC"}
    analytical = trace.compare({"analysis": audit}, {"analysis": after}, allow_actions=True)
    assert set(analytical["analysis"].field) == {"__row__", "score_depth", "nearest_other_entity_id"}
    assert diff.to_parquet()


@pytest.mark.parametrize("bad", [[1, 1], [None, 1]])
def test_compare_rejects_duplicate_or_missing_measurement_keys(bad):
    measurements = pd.DataFrame({"school_id_giga": ["QQA", "QQB"], "measurement_id": bad})
    with pytest.raises(ValueError, match="measurement_id"):
        trace.compare({"measurements": measurements}, {"measurements": measurements})


def _slice(*, reference=False):
    # Two identities with the same suffix. DBSCAN labels are local to an
    # identity. An event includes two measurements beyond float precision.
    labels = [10, 20, 30] if reference else [3, 1, 2]
    anchor = 12 if reference else 0
    device = 9 if reference else 1
    event = pd.DataFrame({
        "school_id_giga": "QQA",
        "fix_event_id": labels,
        "device_id": ["same", "same", "browser:same" if reference else None],
        "detected_wifi_bssid": ["synthetic-a", "synthetic-b", None],
        "detected_wifi_ssid": ["one", "two", None],
        "row_count": [2, 1, 1],
        "fix_carried": False,
    })
    if not reference:
        event["evidence_device_key"] = ["hardware:same", "hardware:same", "browser:same"]
    marked = event.iloc[[0, 0, 1, 2]].reset_index(drop=True).assign(
        measurement_id=[2**55 + 1, 2**55 + 2, 2**55 + 3, 2**55 + 4],
        fix_run_id=[labels[0], labels[0], labels[0], labels[2]],
        fix_origin_bssid=["synthetic-a"] * 3 + [None],
    )
    mobility = event.iloc[[0, 2]].assign(
        dominant_cluster_id=[device, None],
        mobility_class=["STATIONARY", "INSUFFICIENT_EVIDENCE"],
    )
    members = event.assign(
        cluster_id=[device, device, -1], is_dominant_cluster=[True, True, False],
        is_supported_cluster=[True, True, False],
    )
    networks = ["synthetic-a", "synthetic-b"] if reference else ["synthetic-b", "synthetic-a"]
    summary = pd.DataFrame({
        "school_id_giga": ["QQA"],
        "anchor_cluster_id": [anchor],
        "strategy_candidates": [{"telemetry_dominance": anchor}],
        "anchor_bssids": [networks],
        "distinct_devices": [2 if reference else 1],
        "empirical_centroid_lat": [1.0],
    })
    audit = summary.assign(
        score_cluster_id=anchor, score_precision=9.0, score_stability=30.0, score_depth=3.0,
        score_consensus=12.5, score_bssid=20.0, location_confidence_score=74.5,
        location_confidence_level="HIGH", location_verification_flag="GOVT_PIN_MISMATCH",
        entity_attribution_flag="UNRESOLVED", hardware_anomaly_tags="NONE",
        recommended_action="SUBMIT_CORRECTION" if reference else "FIELD_VERIFY",
    )
    if reference:
        audit = audit.assign(anchor_support_hardware_devices=1, anchor_support_standin_devices=1,
                             action_hardware="FIELD_VERIFY")
    else:
        audit = audit.assign(real_device_count=1, evidence_device_count=2)
    validator = SimpleNamespace(
        spatial_profiler=SimpleNamespace(fix_event_rows=marked, fix_events=event),
        mobility_analyzer=SimpleNamespace(
            generate_facility_mobility_report=lambda: mobility,
            build_device_event_table=lambda: members,
        ),
        facility_events=event.assign(facility_cluster_id=anchor, is_anchor_cluster=True),
        facility_clusters=pd.DataFrame({
            "school_id_giga": ["QQA"], "facility_cluster_id": [anchor], "bssids": [networks],
            "centroid_lat": [1.0], "is_anchor_cluster": [True],
        }),
        facility_summary=summary,
    )
    return validator, audit


def test_capture_matches_frozen_substitution_despite_permutations_and_numeric_labels():
    reference = trace.capture(*_slice(reference=True), reference=True)
    validator, audit = _slice()
    profiler = validator.spatial_profiler
    profiler.fix_event_rows = profiler.fix_event_rows.iloc[::-1]
    profiler.fix_events = profiler.fix_events.iloc[::-1]
    validator.facility_events = validator.facility_events.iloc[::-1]
    candidate = trace.capture(validator, audit)
    reloaded = {name: pd.read_parquet(BytesIO(frame.to_parquet()))
                for name, frame in reference.items()}
    assert trace.compare(reloaded, candidate) == {}
    assert len(candidate["measurements"]) == 4
    assert len(candidate["events"]) == 3
    assert len(candidate["mobility"]) == 2
    assert candidate["analysis"]["evidence_device_count"].item() == 2
    assert candidate["analysis"]["real_device_count"].item() == 1
    assert candidate["analysis"]["recommended_action"].item() == "FIELD_VERIFY"
    assert min(candidate["events"].measurement_id) == 2**55 + 1
    assert all("same" not in t.to_string() and "synthetic-a" not in t.to_string()
               for t in candidate.values())


def test_membership_changes_are_visible_even_when_the_original_representative_stays():
    before = trace.capture(*_slice())
    validator, audit = _slice()
    marked = validator.spatial_profiler.fix_event_rows
    marked.loc[1, ["fix_run_id", "fix_event_id", "fix_carried"]] = [80, 90, True]
    movement = validator.mobility_analyzer.build_device_event_table()
    movement.loc[1, "cluster_id"] = -1
    validator.facility_events.loc[1, "facility_cluster_id"] = 2
    clusters = validator.facility_clusters
    validator.facility_clusters = pd.concat(
        [clusters, clusters.assign(facility_cluster_id=2, is_anchor_cluster=False)], ignore_index=True
    )
    validator.facility_summary.loc[0, "empirical_centroid_lat"] = np.nextafter(1.0, 2.0)
    audit.loc[0, "score_precision"] = 8.5
    audit.loc[0, "location_confidence_level"] = "MEDIUM"
    audit.loc[0, "entity_attribution_flag"] = "CONSISTENT"
    diffs = trace.compare(before, trace.capture(validator, audit))
    assert set(diffs["measurements"].field) == {
        "event_measurement_id", "run_measurement_id", "fix_carried",
    }
    assert set(diffs["measurements"].measurement_id) == {2**55 + 2}
    for table in ("mobility_membership", "facility_membership"):
        change = diffs[table]
        assert change.field.item() == "cluster_measurement_id"
        assert change.measurement_id.item() == 2**55 + 3
        assert change.before.item() == str(2**55 + 1)
    assert diffs["anchors"].field.item() == "empirical_centroid_lat"
    assert set(diffs["analysis"].field) == {
        "score_precision", "location_confidence_level", "entity_attribution_flag",
    }


def test_unordered_collections_preserve_multiplicity_and_null_is_not_empty():
    validator, audit = _slice()
    audit["hardware_anomaly_tags"] = "COMMUTER_DEVICE, RELOCATED_DEVICE"
    validator.facility_summary["anchor_device_ids"] = [["hardware:same", "browser:same"]]
    before = trace.capture(validator, audit)
    audit["hardware_anomaly_tags"] = "RELOCATED_DEVICE, COMMUTER_DEVICE"
    validator.facility_summary["anchor_device_ids"] = [["browser:same", "hardware:same"]]
    assert trace.compare(before, trace.capture(validator, audit)) == {}
    validator.facility_summary["anchor_device_ids"] = [["browser:same", "hardware:same", "hardware:same"]]
    audit["anchor_bssids"] = [None]
    after = trace.capture(validator, audit)
    assert trace.compare(before, after)["anchors"].field.item() == "anchor_device_ids"
    audit["anchor_bssids"] = [[]]
    assert trace.compare(after, trace.capture(validator, audit))["analysis"].field.item() == "anchor_bssids"


def test_capture_requires_complete_score_breakdown_and_population():
    validator, audit = _slice()
    with pytest.raises(ValueError, match="score"):
        trace.capture(validator, audit.drop(columns="score_depth"))
    with pytest.raises(ValueError, match="population"):
        trace.capture(validator, audit.iloc[:0])


def test_stage_three_roots_do_not_excuse_input_drift_or_another_identity_at_same_school():
    before = trace.capture(*_slice())
    after = {name: frame.copy() for name, frame in before.items()}
    measures = after["measurements"]
    measures.loc[measures.measurement_id == 2**55 + 2, "fix_carried"] = True
    measures.loc[measures.measurement_id == 2**55 + 1, "detected_latitude"] = 1.0
    after["analysis"].loc[0, "score_consensus"] = 25.0
    after["mobility"]["mobility_class"] = "RELOCATED"
    diffs = trace.compare(before, after)
    outside = trace.unrelated(before, after, diffs, root_measurement_ids={2**55 + 1})
    assert set(outside) == {"measurements", "mobility"}
    assert outside["measurements"].field.item() == "detected_latitude"
    assert outside["mobility"].evidence_device_key.item().startswith("browser:")
    assert set(trace.unrelated(before, after, diffs, root_measurement_ids=set())) == set(diffs)


def test_candidate_validator_mixed_events_and_empty_anchor_window_round_trip():
    from spatial_fixtures import ORIGIN, frame, row
    from src.spatial_intelligence.facility_validator import FacilityValidator

    rows = []
    for i, (school, hour, observed) in enumerate(
        [("QQA", 10, True), ("QQA", 10, False), ("QQB", 3, False)]
    ):
        values = row(school=school, device="synthetic" if observed else None,
                     when=datetime(2026, 3, 2, hour, i), point=ORIGIN, accuracy=10.0,
                     bssid=None, ssid=None, govt=ORIGIN, school_name=school)
        rows.append(dict(values, measurement_id=i, browser_id="shared"))
    validator = FacilityValidator(telemetry_df=frame(rows), country_iso3="QQA")
    current = trace.capture(validator, validator.run_national_facility_audit())
    loaded = {name: pd.read_parquet(BytesIO(df.to_parquet())) for name, df in current.items()}
    assert trace.compare(loaded, current) == {}
    assert current["events"]["has_standin"].any()
    assert current["measurements"]["observed_hardware"].notna().sum() == 1
    assert current["analysis"].set_index("school_id_giga").at["QQB", "evidence_device_count"] == 0


def test_sentinel_only_slice_has_measurements_but_no_support():
    from spatial_fixtures import ORIGIN, frame, row
    from src.spatial_intelligence.facility_validator import FacilityValidator

    scan = row(school="QQA", device=None, when=datetime(2026, 3, 2, 10), point=ORIGIN,
               accuracy=10.0, bssid=None, ssid=None, govt=ORIGIN, school_name="QQA")
    validator = FacilityValidator(telemetry_df=frame([dict(scan, measurement_id=1)]), country_iso3="QQA")
    current = trace.capture(validator, validator.run_national_facility_audit())
    assert len(current["measurements"]) == 1
    for key in ("events", "mobility", "mobility_membership", "facility_membership", "clusters"):
        assert current[key].empty
    assert trace.compare(current, current) == {}


def test_stage_three_allows_only_geofence_changes_for_other_devices_using_a_moved_anchor():
    before = trace.capture(*_slice())
    after = {name: frame.copy() for name, frame in before.items()}
    after["anchors"].loc[0, "empirical_centroid_lat"] = 2.0
    after["mobility"]["compliance_rate_pct"] = 0.0
    after["mobility_membership"]["displacement_m"] = 23.0
    diffs = trace.compare(before, after)
    assert set(diffs) == {"anchors", "mobility", "mobility_membership"}
    assert trace.unrelated(before, after, diffs, root_measurement_ids={2**55 + 1}) == {}


def test_ordered_tied_mobility_events_are_not_an_unordered_collection():
    validator, audit = _slice()
    analyzer = validator.mobility_analyzer
    members = analyzer.build_device_event_table()
    members["first_seen_utc"] = pd.Timestamp("2026-03-02T10:00:00Z")
    before = trace.capture(validator, audit)
    analyzer.build_device_event_table = lambda: members.iloc[::-1]
    diff = trace.compare(before, trace.capture(validator, audit))
    assert set(diff["mobility_membership"].field) == {"tie_position"}
    assert set(diff["mobility_membership"].measurement_id) == {2**55 + 1, 2**55 + 3}


def test_incomplete_mobility_coverage_does_not_pass():
    validator, audit = _slice()
    analyzer = validator.mobility_analyzer
    members = analyzer.build_device_event_table()
    analyzer.build_device_event_table = lambda: members.iloc[:-1]
    with pytest.raises(ValueError, match="mobility"):
        trace.capture(validator, audit)
