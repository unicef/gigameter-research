"""
Tab 2: national audit.

Country-level counts for every track and the recommended actions, the
location triage chart, and the facility table. Selecting a row opens the
facility in the inspector tab. Actions are shown as research statistics;
the dashboard does not export corrections.
"""

from typing import Iterable, Tuple

import pandas as pd
import streamlit as st

from src.spatial_intelligence.facility_validator import FacilityValidator
from src.spatial_intelligence.palette import ACTION_ORDER, FLAG_ORDER
from tabs.common import (
    ACTION_LABELS,
    DOCS,
    FLAG_LABELS,
    distance_column,
    open_facility,
    score_column,
    selected_row,
)

TABLE_KEY = "audit_table"
TABLE_IDS_KEY = "_audit_table_ids"

TABLE_COLUMNS = {
    "school_name": st.column_config.TextColumn("Facility", pinned=True),
    "school_id_giga": st.column_config.TextColumn("Facility ID"),
    "location_verification_flag": st.column_config.TextColumn("Flag"),
    "location_confidence_level": st.column_config.TextColumn("Confidence"),
    "location_confidence_score": score_column("Score"),
    "recommended_action": st.column_config.TextColumn("Action"),
    "action_hold_reason": st.column_config.TextColumn("Primary hold"),
    "action_hold_reasons": st.column_config.ListColumn("All holds", help="In priority order, primary first."),
    "g2_priority": st.column_config.CheckboxColumn("G2 priority", help="Review priority, not correction eligibility."),
    "support_basis": st.column_config.TextColumn("Support basis"),
    "real_device_count": st.column_config.NumberColumn("Score cluster: observed hardware"),
    "evidence_device_count": st.column_config.NumberColumn("Score cluster: evidence identities"),
    "govt_displacement_m": distance_column("Distance to pin"),
    "anchor_resolved_by": st.column_config.TextColumn("Anchor resolved by"),
    "hardware_health_score": score_column("Hardware score"),
    "hardware_anomaly_tags": st.column_config.TextColumn("Hardware tags"),
    "split_distance_m": distance_column("Cluster split"),
    "entity_attribution_flag": st.column_config.TextColumn("Attribution"),
    "hardware_ssid_name_match": st.column_config.CheckboxColumn("Hardware-only SSID match"),
    "nearest_other_entity_distance_m": distance_column("Nearest other pin"),
    "distinct_devices": st.column_config.NumberColumn("Facility hardware devices"),
    "facility_device_days": st.column_config.NumberColumn("Device-days"),
    "pin_offset_advisory": st.column_config.CheckboxColumn("Country pin advisory"),
    "entity_pins_source": st.column_config.TextColumn("Pin source"),
    "entity_pins_verified": st.column_config.CheckboxColumn("Verified snapshot"),
    "country_iso3": st.column_config.TextColumn("Country"),
    "effective_workdays": st.column_config.ListColumn("Workdays", help="Monday is 0."),
    "methodology_version": st.column_config.TextColumn("Methodology"),
    "config_hash": st.column_config.TextColumn("Config hash"),
    "code_git_sha": st.column_config.TextColumn("Code revision"),
}


def _open_selected_facility() -> None:
    row = selected_row(TABLE_KEY)
    ids = st.session_state.get(TABLE_IDS_KEY, [])
    if row is not None and row < len(ids):
        open_facility(ids[row])


ROW_PX = 35


def _table(label: str, value: str, rows: Iterable[Tuple[str, str]]) -> None:
    """A compact key-value table: labels on the left, figures already formatted as text on the right."""
    frame = pd.DataFrame(list(rows), columns=[label, value])
    st.dataframe(
        frame,
        alt=f"National audit: {value.lower()} by {label.lower()}",
        hide_index=True,
        width="stretch",
        height=ROW_PX * (len(frame) + 1) + 3,
        column_config={value: st.column_config.TextColumn(value, alignment="right")},
    )


def render_tab_national_audit(validator: FacilityValidator) -> None:
    summary = validator.summarize_national_audit()
    audit_df = validator.run_national_facility_audit()
    total = summary["total_facilities"]
    if total == 0:
        st.info("No facilities could be audited in this ledger.")
        return

    def share(count: int) -> str:
        return f"{count / total:.1%}"

    def counted(label: str, key: str) -> Tuple[str, str]:
        return (label, f"{summary[key]:,} ({share(summary[key])})")

    st.markdown(
        f"**Recommended actions** · research statistics on {total:,} facilities, [Track 1 rules]({DOCS['track1']})"
    )
    actions = [
        (
            "Submit correction", "submit_correction",
            f"HIGH-confidence mismatch with at least {validator.config.min_correction_real_devices} observed "
            "hardware devices in the score cluster, verified pins and no holds.",
        ),
        ("Field verify", "field_verify", "Not auto-actionable. Abstention does not imply available field capacity."),
        ("Await data", "await_data", "Insufficient, unstable, or LOW confidence."),
        ("No action", "no_action", "Verified facilities."),
    ]
    for column, (label, key, help_text) in zip(st.columns(len(actions)), actions):
        column.metric(
            label,
            f"{summary[key]:,}",
            delta=f"{share(summary[key])} of facilities",
            delta_color="off",
            delta_arrow="off",
            help=help_text,
            border=True,
        )

    st.caption(
        "Browser stand-ins count toward evidence, not hardware. HIGH confidence on stand-in or mixed support "
        "has not been validated against inflation from multiple browsers on one device."
    )
    if validator.pin_offset_advisory:
        st.warning("Country pin advisory: coherent shared discrepancy, cause undetermined. Pins were not shifted.")

    one, two, three = st.columns(3)
    with one.container(border=True, height="stretch"):
        st.markdown(f"**Track 1: location truth** · [rules]({DOCS['track1']})")
        _table(
            "Flag",
            "Facilities",
            [
                counted(FLAG_LABELS[flag], key)
                for flag, key in (
                    ("VERIFIED_ACCURATE", "verified_accurate"),
                    ("CAMPUS_DISPERSION", "campus_dispersion"),
                    ("GOVT_PIN_MISMATCH", "govt_pin_mismatch"),
                    ("AMBIGUOUS_MULTI_CLUSTER", "ambiguous_multi_cluster"),
                    ("UNSTABLE_MOBILE_ONLY", "unstable_mobile_only"),
                    ("NO_GOVT_PIN_AVAILABLE", "no_govt_pin_available"),
                    ("INSUFFICIENT_DATA", "insufficient_data"),
                )
            ],
        )
        _table(
            "Confidence",
            "Facilities",
            [counted("High", "confidence_high"), counted("Medium", "confidence_medium"), counted("Low", "confidence_low")],
        )
        _table(
            "Anchor",
            "Value",
            [
                ("Strategy agreement", f"{summary['strategy_agreement_pct']}%"),
                ("Resolved by name match", f"{summary['resolved_by_name_match']:,}"),
            ],
        )
        st.caption(
            "Strategy agreement: facilities where every anchor strategy picked the same cluster "
            f"([strategies]({DOCS['strategies']})). Resolved by name match: the strategies disagreed and exactly "
            "one candidate's SSID matched the registry name."
        )
    with two.container(border=True, height="stretch"):
        st.markdown(f"**Track 2: hardware integrity** · [rules]({DOCS['track2']})")
        _table(
            "Signal",
            "Facilities",
            [
                ("Stationary-anchored", f"{summary['stationary_facilities']:,} ({summary['stationary_pct']}%)"),
                counted("Coherence penalty", "coherence_penalised"),
                counted("BSSID spatial split", "bssid_spatial_splits"),
                counted("Hotspot-tethered", "hotspot_tethered_facilities"),
                counted("Commuter in anchor", "commuter_device_facilities"),
                counted("Relocated device", "relocated_device_facilities"),
            ],
        )
        st.caption(
            "Stationary-anchored: a STATIONARY device in the scoring cluster. Coherence penalty: supported "
            "clusters far enough apart to reduce the hardware score. Commuter in anchor: a COMMUTER device "
            "contributes to the anchor cluster."
        )
    with three.container(border=True, height="stretch"):
        st.markdown(f"**Track 3: entity attribution** · [rules]({DOCS['track3']})")
        _table(
            "Attribution",
            "Facilities",
            [
                counted("Consistent", "attribution_consistent"),
                counted("Other entity nearby", "other_entity_nearby"),
                counted("Unresolved", "attribution_unresolved"),
            ],
        )
        st.caption(
            f"Other entity nearby: another facility's pin within {validator.config.other_entity_radius_m:g} m "
            "of the anchor. An analytical SSID match can affect attribution, but only a hardware-backed "
            "match can lift the nearby-pin hold."
        )

    left, right = st.columns([3, 2])
    with left.container(border=True):
        st.markdown("**Location triage**")
        st.caption("Anchor distance to the official pin against confidence. Facilities without a distance are not plotted.")
        st.plotly_chart(validator.plot_location_triage(), alt="Facility confidence versus distance to the official pin")
    with right.container(border=True):
        st.markdown("**Flags by confidence tier**")
        st.plotly_chart(validator.plot_flag_confidence_breakdown(), alt="Confidence tiers within each location flag")

    left, right = st.columns(2)
    with left.container(border=True):
        st.markdown(f"**Mobility by evidence identity** · [rules]({DOCS['mobility']})")
        st.plotly_chart(
            validator.mobility_analyzer.plot_national_mobility_distribution(),
            alt="Evidence identities grouped by mobility class",
        )
    with right.container(border=True):
        st.markdown("**Stationary evidence coverage**")
        st.plotly_chart(validator.plot_stationary_facility_percentage(), alt="Facilities with stationary evidence")

    with st.container(border=True):
        st.markdown("**Facilities**")
        with st.container(horizontal=True):
            flags = st.pills(
                "Flag",
                FLAG_ORDER,
                selection_mode="multi",
                format_func=lambda f: FLAG_LABELS.get(f, f),
                key="audit_flag_filter",
            )
            actions = st.pills(
                "Action",
                ACTION_ORDER,
                selection_mode="multi",
                format_func=lambda a: ACTION_LABELS.get(a, a),
                key="audit_action_filter",
            )
        table = audit_df
        if flags:
            table = table[table["location_verification_flag"].isin(flags)]
        if actions:
            table = table[table["recommended_action"].isin(actions)]
        table = table.sort_values(["location_confidence_score"], ascending=False).reset_index(drop=True)
        st.session_state[TABLE_IDS_KEY] = table["school_id_giga"].tolist()
        st.caption(f"{len(table)} of {total} facilities. Select a row to open it in the facility inspector.")
        st.dataframe(
            table[[c for c in TABLE_COLUMNS if c in table.columns]],
            alt="Select a facility to inspect its evidence, analytical flags and correction holds",
            column_config=TABLE_COLUMNS,
            hide_index=True,
            width="stretch",
            height=480,
            key=TABLE_KEY,
            on_select=_open_selected_facility,
            selection_mode="single-row",
        )
