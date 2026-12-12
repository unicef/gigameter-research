"""
Tab 4: device mobility.

The evidence behind one device's mobility class: its clusters, how often it
moves between them, how they spread over dates and hours, and how much of
its time falls inside the geofence around the reference point.
"""

import streamlit as st

from src.spatial_intelligence.facility_validator import FacilityValidator
from src.spatial_intelligence.mobility_analyzer import REFERENCE_FACILITY_ANCHOR
from tabs.common import (
    DEVICE_KEY,
    DEVICE_SCHOOL_KEY,
    DOCS,
    MOBILITY_BADGE,
    badge,
    category_label,
    facility_label,
    fmt_m,
    plural,
    short_ids,
    style_cluster_traces,
)


def render_tab_device_mobility(validator: FacilityValidator) -> None:
    analyzer = validator.mobility_analyzer
    report = analyzer.generate_facility_mobility_report()
    if report.empty:
        st.info("No devices with fix events in this ledger.")
        return

    names = dict(zip(report["school_id_giga"], report["school_name"]))
    schools = sorted(names, key=lambda s: str(names.get(s) or s).lower())
    if st.session_state.get(DEVICE_SCHOOL_KEY) not in schools:
        st.session_state[DEVICE_SCHOOL_KEY] = schools[0]

    pick_school, pick_device = st.columns(2)
    school_id = pick_school.selectbox(
        "Facility",
        options=schools,
        format_func=lambda s: facility_label(s, names),
        key=DEVICE_SCHOOL_KEY,
    )
    devices = report[report["school_id_giga"] == school_id].sort_values(
        "evidence_device_days", ascending=False
    )
    by_device = devices.set_index("device_id")
    options = devices["device_id"].tolist()
    if st.session_state.get(DEVICE_KEY) not in options:
        st.session_state[DEVICE_KEY] = options[0]
    prefixes = short_ids(options)
    device_id = pick_device.selectbox(
        "Device",
        options=options,
        format_func=lambda d: (
            f"{category_label(by_device.loc[d, 'mobility_class'])} · "
            f"{plural(int(by_device.loc[d, 'evidence_device_days']), 'day')} · {prefixes[str(d)]}"
        ),
        key=DEVICE_KEY,
        help="Mobility class, evidence days, and the start of the device ID. Type to search.",
    )

    res = analyzer.analyze_device_mobility(device_id)
    if "error" in res:
        st.error(res["error"])
        return

    reference = (
        "the facility anchor"
        if res["reference_source"] == REFERENCE_FACILITY_ANCHOR
        else "the device's dominant cluster (no facility anchor)"
    )
    st.markdown(
        f"{badge(res['mobility_class'], MOBILITY_BADGE)} · device `{device_id}` · "
        f"[classification rules]({DOCS['mobility']}) · config `{res['config_hash']}`"
    )
    kpis = [
        ("Evidence days", res["evidence_device_days"], "Distinct local dates with fix events."),
        (
            "Fix events",
            f"{res['total_fix_events']:,}",
            f"{res['total_scans']:,} rows, of which {res['carried_scans']:,} carried.",
        ),
        (
            "Supported clusters",
            f"{res['supported_cluster_count']} of {res['cluster_count']}",
            f"Clusters spanning at least {analyzer.config.min_cluster_device_days} days.",
        ),
        ("Noise share", f"{res['noise_share']:.1%}", "Fix events outside any cluster."),
        (
            "Transitions",
            res["cluster_transitions"],
            "Changes of supported cluster between consecutive fix events, ignoring noise.",
        ),
        (
            "Inside geofence",
            f"{res['compliance_rate_pct']:.1f}%",
            f"Fix events within {analyzer.geofence_radius_m:g} m of {reference}. "
            f"Median distance {fmt_m(res['median_displacement_m'])}, max {fmt_m(res['max_displacement_m'])}.",
        ),
    ]
    for row in (kpis[:3], kpis[3:]):
        for column, (label, value, help_text) in zip(st.columns(len(row)), row):
            column.metric(label, value, help=help_text, border=True)

    left, right = st.columns([3, 2])
    with left.container(border=True):
        st.markdown("**Map** · fix events by device cluster")
        st.plotly_chart(style_cluster_traces(analyzer.plot_device_mobility_map(device_id)), width="stretch")
    with right:
        with st.container(border=True):
            st.markdown("**Clusters over time** · fix events per day")
            st.plotly_chart(style_cluster_traces(analyzer.plot_cluster_calendar(device_id)), width="stretch")
        with st.container(border=True):
            st.markdown("**Distance by hour of day**")
            by_hour = style_cluster_traces(analyzer.plot_commuter_time_of_day_scatter(device_id))
            st.plotly_chart(by_hour.update_layout(margin=dict(l=70)), width="stretch")

    with st.container(border=True):
        st.markdown(f"**Distance from {reference} over time**")
        st.plotly_chart(analyzer.plot_displacement_timeline(device_id), width="stretch")
