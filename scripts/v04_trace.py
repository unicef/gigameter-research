"""Private, single-country/window analytical traces for the v0.4 gate.

Usable unchanged in the frozen worker: never import a spatial implementation.
Only persist these tables in the gate's private directory (ADR 0019).
"""

import hashlib
import json

import numpy as np
import pandas as pd


SCHOOL = "school_id_giga"
MID = "measurement_id"
IDENTITY = "evidence_device_key"
_KEYS = {
    "measurements": MID,
    "events": MID,
    "mobility": IDENTITY,
    "mobility_membership": MID,
    "facility_membership": MID,
    "clusters": MID,
    "anchors": SCHOOL,
    "analysis": SCHOOL,
}

# Explicit projection keeps provenance, hold diagnostics and unrelated ledger
# columns out of analytical comparisons (including any live network metadata).
_FIX = """
    detected_latitude detected_longitude detected_location_accuracy
    detected_wifi_bssid detected_wifi_ssid local_date local_hour local_created_timestamp
    is_operational_hours is_workday fix_carried is_mobile_hotspot is_hotspot_ssid is_mobile_bssid
"""
_MOBILITY = """
    mobility_class total_scans carried_scans total_fix_events evidence_device_days
    cluster_count supported_cluster_count noise_share cluster_transitions
    dominant_cluster_device_days dominant_centroid_lat dominant_centroid_lon
    reference_source compliant_scans compliance_rate_pct max_displacement_m median_displacement_m
"""
_CLUSTERS = """
    centroid_lat centroid_lon device_days devices events first_date last_date
    bssids ssids hotspot_share mean_accuracy_m name_match_device_days is_supported
    is_hotspot_cluster ssid_name_match dist_to_govt_m is_anchor_cluster is_candidate
"""
_COMMON = """
    anchor_supported anchor_bssids anchor_support_device_days anchor_support_devices
    strategy_agreement anchor_resolved_by strategy_fallback_reason candidate_govt_displacement_m
    govt_latitude govt_longitude govt_displacement_m split_distance_m hotspot_event_pct
    ssid_name_match total_fix_events facility_device_days mean_accuracy_m
"""
_ANCHORS = _COMMON + """
    total_valid_geo_records ambient_scan_count carried_scan_count anchor_window_events
    cluster_count supported_cluster_count anchor_support_events anchor_ssids
    empirical_centroid_lat empirical_centroid_lon
"""
_REQUIRED = """
    location_verification_flag location_confidence_score location_confidence_level
    entity_attribution_flag hardware_anomaly_tags
    score_stability score_consensus score_bssid score_depth score_precision
"""
_ANALYSIS = _COMMON + _REQUIRED + """
    recommended_action
    empirical_latitude empirical_longitude hardware_health_score p_coherence
    nearest_other_entity_id nearest_other_entity_distance_m
    stationary_devices_count commuter_devices_count relocated_devices_count
    high_mobility_devices_count insufficient_evidence_devices_count total_scans
    real_device_count evidence_device_count
"""


def _digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def _map_unique(values, function):
    return values.map({v: function(v) for v in values.dropna().unique()})


def _identity(value, reference):
    key = str(value)
    if reference and not key.startswith(("browser:", "nullrow:")):
        key = "hardware:" + key
    kind, _, suffix = key.partition(":")
    if kind not in {"hardware", "browser", "nullrow"} or not suffix:
        raise ValueError("Invalid evidence identity")
    return kind + ":" + _digest(suffix)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=lambda x: x.item())


def _unordered(values, encode):
    if not isinstance(values, (np.ndarray, list, tuple, set)):
        if pd.isna(values):
            return None
        raise ValueError("Expected an unordered collection")
    return _json(sorted((encode(x) if pd.notna(x) else None for x in values), key=str))


def _tags(values):
    if isinstance(values, str):
        values = [] if values == "NONE" else [tag.strip() for tag in values.split(",")]
    return _unordered(values, str)


def _project(frame, fields, *, reference=None):
    columns = [SCHOOL, *fields.split()]
    out = frame.reindex(columns=columns).copy()
    if reference is not None:
        source = frame["device_id" if reference else IDENTITY] if len(frame) else pd.Series(dtype=str)
        out[IDENTITY] = _map_unique(source, lambda v: _identity(v, reference))
        if out[IDENTITY].isna().any():
            raise ValueError("Missing evidence identity")
        hardware = frame.get("device_id", pd.Series(dtype=str))
        if reference:
            hardware = hardware.where(out[IDENTITY].str.startswith("hardware:"))
        out["observed_hardware"] = _map_unique(hardware, _digest)
    for name in ("fix_origin_bssid", "detected_wifi_bssid", "detected_wifi_ssid", "browser_id"):
        if name in out:
            out[name] = _map_unique(out[name], _digest)
    for name in ("anchor_bssids", "anchor_ssids", "bssids", "ssids"):
        if name in out:
            out[name] = out[name].map(lambda values: _unordered(values, _digest))
    return out


def _event_rows(frame, fields, event_ids, reference):
    out = _project(frame, fields, reference=reference)
    out[MID] = frame["fix_event_id"].map(event_ids) if len(frame) else pd.Series(dtype="Int64")
    return out


def _membership(rows, labels, scope, name):
    """Encode a partition by its minimum member on each row, in linear space.

    Every row points to a real measurement. A partition is reconstructed by
    grouping on that pointer, so even a move that preserves both minima is
    visible. Cluster labels are only used inside a single trace and scope.
    """
    if rows.empty:
        rows[name] = pd.Series(dtype="Int64")
        return {}
    if labels.isna().any():
        raise ValueError(f"Missing {name} label")
    members = rows[MID].groupby([rows[scope], labels], sort=False)
    rows[name] = members.transform("min").astype("Int64")
    return members.min().to_dict()


def _representative(lookup, scope, label):
    if pd.isna(label):
        return None
    if (scope, label) not in lookup:
        raise ValueError("Unmatched cluster reference")
    return int(lookup[scope, label])


def _selection(out, source, lookup, column):
    out[column.removesuffix("_id") + "_measurement_id"] = pd.array([
        _representative(lookup, school, label)
        for school, label in zip(out[SCHOOL], source[column])
    ], dtype="Int64")


def _facility_output(source, fields, lookup):
    out = _project(source, fields)
    _selection(out, source, lookup, "anchor_cluster_id")
    out["strategy_candidates"] = [
        _json({s: _representative(lookup, school, label) for s, label in candidates.items()})
        if isinstance(candidates, dict) else None
        for school, candidates in zip(out[SCHOOL], source["strategy_candidates"])
    ]
    out["candidate_govt_displacement_m"] = out["candidate_govt_displacement_m"].map(
        _json, na_action="ignore"
    )
    return out


def capture(validator, audit: pd.DataFrame, *, reference: bool = False) -> dict[str, pd.DataFrame]:
    """Snapshot a completed validator. ``reference`` adapts frozen E7 C4 only."""
    profiler = validator.spatial_profiler
    marked = profiler.fix_event_rows
    _check_keys("measurements", marked)
    _check_keys("analysis", audit)
    if marked.empty or audit.empty or marked[["fix_run_id", "fix_event_id"]].isna().any().any():
        raise ValueError("Missing analytical population or run/event labels")
    required = _REQUIRED.split() + (
        ["action_hardware", "anchor_support_hardware_devices", "anchor_support_standin_devices"]
        if reference else ["recommended_action", "real_device_count", "evidence_device_count"]
    )
    if not set(required).issubset(audit) or audit[required].isna().any().any():
        raise ValueError("Missing score, flag, tier, action or support counts")
    measurements = _project(marked, _FIX + """
        measurement_id created_timestamp_utc fix_origin_bssid is_laa_bssid browser_id
    """, reference=reference)
    measurements["run_measurement_id"] = marked.groupby("fix_run_id", sort=False)[MID].transform("min")
    event_ids = marked.groupby("fix_event_id", sort=False)[MID].min().astype("Int64")
    measurements["event_measurement_id"] = marked["fix_event_id"].map(event_ids)
    events = _event_rows(profiler.fix_events, _FIX + "first_seen_utc last_seen_utc row_count",
                         event_ids, reference)
    if reference or "has_standin" not in profiler.fix_events:
        events["has_standin"] = events[IDENTITY].str.startswith("browser:")
    else:
        events["has_standin"] = profiler.fix_events["has_standin"]

    analyzer = validator.mobility_analyzer
    devices = analyzer.generate_facility_mobility_report()
    mobility = _project(devices, _MOBILITY, reference=reference)
    processed = analyzer.build_device_event_table()
    movement = _event_rows(processed, """
        mobility_class is_supported_cluster is_dominant_cluster facility_centroid_lat
        facility_centroid_lon displacement_m is_within_geofence
    """, event_ids, reference)
    # The classifier consumes events in this order. UTC already orders
    # distinct times; retain within-identity order only where it cannot.
    movement["tie_position"] = (
        processed.groupby([movement[IDENTITY], "first_seen_utc"], sort=False).cumcount()
        if "first_seen_utc" in processed else 0
    )
    labels = processed.get("cluster_id", pd.Series(dtype=int))
    dominant = _membership(movement, labels, IDENTITY, "cluster_measurement_id")
    movement.loc[labels.eq(-1), "cluster_measurement_id"] = pd.NA  # DBSCAN noise, not a cluster
    mobility["dominant_cluster_measurement_id"] = pd.array([
        _representative(dominant, key, label)
        for key, label in zip(mobility[IDENTITY], devices.get("dominant_cluster_id", []))
    ], dtype="Int64")

    labelled = validator.facility_events
    facilities = _event_rows(labelled, "is_anchor_cluster", event_ids, reference)
    lookup = _membership(facilities, labelled.get("facility_cluster_id"), SCHOOL, "cluster_measurement_id")
    clusters = _project(validator.facility_clusters, _CLUSTERS)
    clusters[MID] = pd.array([
        _representative(lookup, school, label)
        for school, label in zip(clusters[SCHOOL], validator.facility_clusters.get("facility_cluster_id", []))
    ], dtype="Int64")
    if len(clusters) != len(lookup):
        raise ValueError("Missing facility clusters")
    anchors = _facility_output(validator.facility_summary, _ANCHORS, lookup)
    for out, source, name in (
        (clusters, validator.facility_clusters, "device_ids"),
        (anchors, validator.facility_summary, "anchor_device_ids"),
    ):
        out[name] = source[name].map(
            lambda values: _unordered(values, lambda v: _identity(v, reference))
        ) if name in source else None
    analysis = _facility_output(audit, _ANALYSIS, lookup)
    analysis["hardware_anomaly_tags"] = audit["hardware_anomaly_tags"].map(_tags)
    _selection(analysis, audit, lookup, "score_cluster_id")
    if reference:
        analysis["recommended_action"] = audit["action_hardware"]
        analysis["real_device_count"] = audit["anchor_support_hardware_devices"]
        analysis["evidence_device_count"] = (
            analysis["real_device_count"] + audit["anchor_support_standin_devices"]
        )
    result = {
        "measurements": measurements,
        "events": events,
        "mobility": mobility,
        "mobility_membership": movement,
        "facility_membership": facilities,
        "clusters": clusters,
        "anchors": anchors,
        "analysis": analysis,
    }
    for name, frame in result.items():
        _check_keys(name, frame)
    if set(anchors[SCHOOL]) != set(analysis[SCHOOL]) or set(analysis[SCHOOL]) != set(marked[SCHOOL]):
        raise ValueError("Incomplete school population")
    if (len(events) != len(movement) or not movement[MID].isin(events[MID]).all()
            or set(mobility[IDENTITY]) != set(movement[IDENTITY])):
        raise ValueError("Incomplete mobility coverage")
    if not facilities[MID].isin(events[MID]).all():
        raise ValueError("Unmatched facility event")
    return result


def _check_keys(table, frame):
    key = _KEYS[table]
    if not frame.columns.is_unique or key not in frame or SCHOOL not in frame:
        raise ValueError(f"{table}: missing {key}/{SCHOOL} or duplicate columns")
    if frame[key].isna().any() or frame[key].duplicated().any() or frame[SCHOOL].isna().any():
        raise ValueError(f"{table}: duplicate {key} or missing {key}/{SCHOOL}")


def _changes(frame, key, field, before, after):
    diff = frame[list(dict.fromkeys([SCHOOL, key]))].copy()
    diff["field"] = field
    diff["before"] = pd.array(before, dtype="string")
    diff["after"] = pd.array(after, dtype="string")
    return diff


def compare(
    before: dict[str, pd.DataFrame], after: dict[str, pd.DataFrame], *, allow_actions: bool = False,
) -> dict[str, pd.DataFrame]:
    """Return only changed tables, one row per changed scalar or added/deleted key.

    ``__row__`` marks presence changes. Values are nullable text for parquet;
    comparisons use original values, before serialization. Stage 4 may ignore
    action changes on matched schools, never population changes.
    """
    if not before or before.keys() != after.keys() or not before.keys() <= _KEYS.keys():
        raise ValueError("Missing or unknown trace tables")
    result = {}
    for table, left in before.items():
        right = after[table]
        _check_keys(table, left)
        _check_keys(table, right)
        if set(left) != set(right):
            raise ValueError(f"{table}: trace columns differ")
        key = _KEYS[table]
        # Align matched rows separately: an outer merge can silently cast
        # int64 measurement IDs to floats when a key is absent on one side.
        positions = pd.Index(right[key]).get_indexer(left[key])
        matched = positions >= 0
        added = np.ones(len(right), dtype=bool)
        added[positions[matched]] = False
        changes = []
        for rows, old, new in ((left.loc[~matched], "present", None), (right.loc[added], None, "present")):
            if len(rows):
                changes.append(_changes(rows, key, "__row__", [old] * len(rows), [new] * len(rows)))
        a = left.loc[matched].reset_index(drop=True)
        b = right.iloc[positions[matched]].reset_index(drop=True)
        for field in a:
            if field == key or (allow_actions and table == "analysis" and field == "recommended_action"):
                continue
            x, y = a[field], b[field]
            equal = x.eq(y).fillna(False) | (x.isna() & y.isna())
            if not equal.all():
                changes.append(_changes(b.loc[~equal], key, field, x[~equal], y[~equal]))
        if changes:
            result[table] = pd.concat(changes, ignore_index=True)
    return result


def unrelated(before, after, differences, *, root_measurement_ids) -> dict[str, pd.DataFrame]:
    """Reject Stage 3 changes outside independently nominated S4 observations.

    This is a necessary scope check, not proof of causality. Roots must come
    from the intervention (e.g. a unique mapping, tie or cross-school event),
    not from inspecting the downstream changes. Follow both old and new
    trajectories, shared hotspot changes, and geofence effects of moved anchors.
    """
    roots = set(root_measurement_ids)
    if not roots or not differences:
        return differences.copy()
    traces = (before, after)
    rows = [trace["measurements"] for trace in traces]
    keys = set()
    for frame in rows:
        keys.update(frame.loc[frame[MID].isin(roots), IDENTITY])
    direct = [frame.loc[frame[IDENTITY].isin(keys)] for frame in rows]
    ids = set().union(*(frame[MID] for frame in direct))
    schools = set().union(*(frame[SCHOOL] for frame in direct))
    networks = set().union(*(frame["detected_wifi_bssid"].dropna() for frame in direct))
    network_ids = set()
    hotspot = {"is_mobile_hotspot", "is_mobile_bssid"}
    for frame in rows:
        network_ids.update(frame.loc[frame["detected_wifi_bssid"].isin(networks), MID])
    for table in ("measurements", "events"):
        if table in differences:
            delta = differences[table]
            schools.update(delta.loc[delta[MID].isin(network_ids) & delta.field.isin(hotspot), SCHOOL])

    # A facility anchor affects geofence metrics for every identity whose
    # modal school it is, including measurements made at other schools.
    moved = set()
    if "anchors" in differences:
        delta = differences["anchors"]
        coords = {"empirical_centroid_lat", "empirical_centroid_lon"}
        moved.update(delta.loc[delta.field.isin(coords) & delta[SCHOOL].isin(schools), SCHOOL])
    geofence_keys, geofence_ids = set(), set()
    for trace in traces:
        devices = trace["mobility"]
        geofence_keys.update(devices.loc[devices[SCHOOL].isin(moved), IDENTITY])
    for frame in rows:
        geofence_ids.update(frame.loc[frame[IDENTITY].isin(geofence_keys), MID])

    rejected = {}
    for table, delta in differences.items():
        field = delta["field"]
        if table in ("measurements", "events"):
            allowed = delta[MID].isin(ids)
            if table == "measurements":
                allowed &= field.isin({
                    "fix_origin_bssid", "fix_carried", "run_measurement_id", "event_measurement_id",
                })
                allowed |= delta[MID].isin(roots) & field.eq(IDENTITY)
            allowed |= delta[MID].isin(network_ids) & field.isin(hotspot)
        elif table == "mobility":
            allowed = delta[IDENTITY].isin(keys) | (delta[IDENTITY].isin(geofence_keys) & field.isin({
                "reference_source", "compliant_scans", "compliance_rate_pct",
                "max_displacement_m", "median_displacement_m",
            }))
        elif table == "mobility_membership":
            allowed = delta[MID].isin(ids) | (delta[MID].isin(geofence_ids) & field.isin({
                "facility_centroid_lat", "facility_centroid_lon", "displacement_m", "is_within_geofence",
            }))
        else:
            allowed = delta[SCHOOL].isin(schools)
            if table in ("analysis", "anchors"):
                allowed &= ~field.isin({"__row__", "govt_latitude", "govt_longitude"})
        if not allowed.all():
            rejected[table] = delta.loc[~allowed].reset_index(drop=True)
    return rejected
