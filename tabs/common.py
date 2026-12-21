"""
Module: tabs/common.py
Purpose: Shared labels, colours, documentation links and table formats for
         the dashboard tabs.
"""

import hashlib
import math
from typing import Dict, Iterable, List, Optional, Sequence

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.spatial_intelligence.palette import NOISE_COLOR

DOCS_BASE = "https://unicef.github.io/gigameter-research/latest/"
DOCS = {
    "blueprint": DOCS_BASE + "blueprint/technical_blueprint/",
    "parameters": DOCS_BASE + "blueprint/parameters/",
    "fix_events": DOCS_BASE + "blueprint/technical_blueprint/#2-evidence-unit-fix-events",
    "mobility": DOCS_BASE + "blueprint/technical_blueprint/#42-classification-rules",
    "geofence": DOCS_BASE + "blueprint/technical_blueprint/#43-geofence-audit",
    "hotspots": DOCS_BASE + "blueprint/technical_blueprint/#52-hotspot-bssid-mobility-signals",
    "clusters": DOCS_BASE + "blueprint/technical_blueprint/#53-facility-observation-clusters",
    "strategies": DOCS_BASE + "blueprint/technical_blueprint/#54-strategy-candidates-agreement",
    "raw_score": DOCS_BASE + "blueprint/technical_blueprint/#61-raw-score-s_raw",
    "track1": DOCS_BASE + "blueprint/technical_blueprint/#62-track-1-location-truth",
    "track2": DOCS_BASE + "blueprint/technical_blueprint/#63-track-2-hardware-integrity",
    "track3": DOCS_BASE + "blueprint/technical_blueprint/#64-track-3-entity-attribution",
}

# Streamlit badge colours per category, matching src/spatial_intelligence/palette.py.
FLAG_BADGE = {
    "VERIFIED_ACCURATE": "green",
    "CAMPUS_DISPERSION": "orange",
    "GOVT_PIN_MISMATCH": "red",
    "AMBIGUOUS_MULTI_CLUSTER": "violet",
    "UNSTABLE_MOBILE_ONLY": "orange",
    "NO_GOVT_PIN_AVAILABLE": "gray",
    "INSUFFICIENT_DATA": "gray",
}
ACTION_BADGE = {"SUBMIT_CORRECTION": "red", "FIELD_VERIFY": "orange", "AWAIT_DATA": "gray", "NONE": "green"}
CONFIDENCE_BADGE = {"HIGH": "green", "MEDIUM": "orange", "LOW": "red"}
MOBILITY_BADGE = {
    "STATIONARY": "green",
    "COMMUTER": "blue",
    "RELOCATED": "orange",
    "HIGH_MOBILITY": "red",
    "INSUFFICIENT_EVIDENCE": "gray",
}
ATTRIBUTION_BADGE = {"CONSISTENT": "green", "OTHER_ENTITY_NEARBY": "red", "UNRESOLVED": "gray"}

FLAG_LABELS = {
    "VERIFIED_ACCURATE": "Verified",
    "CAMPUS_DISPERSION": "Campus dispersion",
    "GOVT_PIN_MISMATCH": "Pin mismatch",
    "AMBIGUOUS_MULTI_CLUSTER": "Ambiguous",
    "UNSTABLE_MOBILE_ONLY": "Unstable",
    "NO_GOVT_PIN_AVAILABLE": "No official pin",
    "INSUFFICIENT_DATA": "Insufficient data",
}
ACTION_LABELS = {
    "SUBMIT_CORRECTION": "Submit correction",
    "FIELD_VERIFY": "Field verify",
    "AWAIT_DATA": "Await data",
    "NONE": "No action",
}
TAG_LABELS = {
    "BSSID_SPATIAL_SPLIT": "BSSID spatial split",
    "HOTSPOT_TETHERED_FACILITY": "Hotspot-tethered facility",
    "COMMUTER_DEVICE": "Commuter device in anchor",
    "RELOCATED_DEVICE": "Relocated device",
}

TAB_GOVERNANCE = ":material/fact_check: Ledger governance"
TAB_AUDIT = ":material/public: National audit"
TAB_FACILITY = ":material/location_on: Facility inspector"
TAB_DEVICE = ":material/devices: Device mobility"
TAB_KEY = "main_tab"
FACILITY_KEY = "selected_school"
DEVICE_SCHOOL_KEY = "device_school"
DEVICE_KEY = "selected_device"


def badge(value: Optional[str], colors: dict, labels: Optional[dict] = None) -> str:
    """Markdown badge for a methodology category."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ":gray-badge[n/a]"
    text = (labels or {}).get(value, str(value).replace("_", " ").capitalize())
    return f":{colors.get(value, 'gray')}-badge[{text}]"


def facility_label(school_id: str, names: dict) -> str:
    name = names.get(school_id)
    return f"{name} ({school_id})" if name and name != school_id else str(school_id)


def fmt_m(value) -> str:
    return "n/a" if value is None or pd.isna(value) else f"{value:,.0f} m"


def open_facility(school_id: str) -> None:
    """Callback: show a facility in the inspector tab."""
    st.session_state[FACILITY_KEY] = school_id
    st.session_state[TAB_KEY] = TAB_FACILITY


def open_device(school_id: str, evidence_key: str) -> None:
    """Callback: show the selected evidence identity in the mobility tab."""
    st.session_state[DEVICE_SCHOOL_KEY] = school_id
    st.session_state[DEVICE_KEY] = evidence_key
    st.session_state[TAB_KEY] = TAB_DEVICE


def selected_row(state_key: str) -> Optional[int]:
    """Row position selected in a keyed `st.dataframe`, if any."""
    state = st.session_state.get(state_key)
    rows = state.selection.rows if state is not None else []
    return rows[0] if rows else None


def join_values(values: Iterable) -> str:
    return ", ".join(str(v) for v in values if v is not None and not (isinstance(v, float) and pd.isna(v)))


def distance_column(label: str, help: Optional[str] = None):
    return st.column_config.NumberColumn(label, help=help, format="%.0f m")


def pct_column(label: str, help: Optional[str] = None):
    return st.column_config.NumberColumn(label, help=help, format="%.1f%%")


def score_column(label: str, help: Optional[str] = None):
    return st.column_config.ProgressColumn(label, help=help, min_value=0, max_value=100, format="%.1f")


def list_column(label: str, help: Optional[str] = None):
    return st.column_config.ListColumn(label, help=help)


# -------------------------------------------------------------------
# Labels
# -------------------------------------------------------------------
def plural(count: int, noun: str) -> str:
    """`1 device`, `2 devices`."""
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def category_label(value: str) -> str:
    """A methodology category in sentence case: `HIGH_MOBILITY` reads `High mobility`."""
    return str(value).replace("_", " ").capitalize()


def short_ids(ids: Sequence[str], min_length: int = 8) -> Dict[str, str]:
    """Each ID's prefix: `min_length` characters, longer only as far as needed to keep the prefixes unique."""
    ids = list(dict.fromkeys(str(i) for i in ids))
    longest = max((len(i) for i in ids), default=min_length)
    for length in range(min_length, longest + 1):
        prefixes = {i: i[:length] for i in ids}
        if len(set(prefixes.values())) == len(ids):
            return prefixes
    return {i: i for i in ids}


def evidence_labels(keys: Sequence[str]) -> Dict[str, str]:
    """Use the same short, typed labels in the inspector and mobility picker."""
    digests = {key: hashlib.sha256(key.partition(":")[2].encode()).hexdigest() for key in keys}
    prefixes = short_ids(list(digests.values()))
    return {key: f"{key.partition(':')[0].capitalize()} {prefixes[digest]}" for key, digest in digests.items()}


def mobility_identities(validator) -> pd.DataFrame:
    """Bookkeeping-only rows must never become selectable identities."""
    report = validator.mobility_analyzer.generate_facility_mobility_report()
    if report.empty:
        return report
    return report[report["evidence_device_key"].str.startswith(("hardware:", "browser:"), na=False)]


# -------------------------------------------------------------------
# Chart styling: layout only, on figures the methodology classes return
# -------------------------------------------------------------------
LOG_METRE_TICKS = (5, 10, 20, 50, 100, 200, 500, 1_000, 2_000, 5_000, 10_000)
DEVICES_LINE_COLOR = "#ef6c00"
DOMINANT_CLUSTER_COLOR = "#1565c0"
# No blue or grey, so no cluster reads as the dominant cluster or as noise.
OTHER_CLUSTER_COLORS = ("#ef6c00", "#6a1b9a", "#00897b", "#c2185b", "#8d6e63", "#afb42b")
NOISE_TRACE = "Noise / Outlier"
MAP_TILE_PX = 512
FACILITY_MAP_FOCUS = ("Facility anchor", "Official pin", "Geofence")


def style_accuracy_ecdf(fig: go.Figure) -> go.Figure:
    """Scoring-bound labels inside the plot, and the log axis ticked in metres."""
    for annotation in fig.layout.annotations:
        annotation.update(y=0.98, yanchor="top", xshift=4)
    fig.update_xaxes(tickvals=list(LOG_METRE_TICKS), ticktext=[f"{v:,} m" for v in LOG_METRE_TICKS])
    return fig


def style_daily_coverage(fig: go.Figure) -> go.Figure:
    """Both axes from zero, whole device counts on the right axis, and a line that stands out from the bars."""
    devices = [trace for trace in fig.data if trace.name == "Active devices"]
    peak = max((max(trace.y) for trace in devices if trace.y is not None and len(trace.y)), default=1)
    fig.update_layout(
        yaxis=dict(rangemode="tozero"),
        yaxis2=dict(rangemode="tozero", tick0=0, dtick=max(1, math.ceil(peak / 5)), tickformat="d"),
    )
    for trace in devices:
        trace.line.color = DEVICES_LINE_COLOR
    return fig


def _cluster_number(name: str) -> int:
    digits = "".join(c for c in name.split("(")[0] if c.isdigit())
    return int(digits) if digits else -1


def style_cluster_traces(fig: go.Figure) -> go.Figure:
    """
    Grey for noise, one fixed colour for the dominant cluster, and a colour
    per other cluster taken from its number, so a cluster looks the same on
    every chart of a device. Traces that are not clusters keep their colour.
    The raw legend title is removed.
    """
    for trace in fig.data:
        name = trace.name or ""
        if name == NOISE_TRACE:
            trace.marker.color = NOISE_COLOR
        elif name.endswith("(dominant)"):
            trace.marker.color = DOMINANT_CLUSTER_COLOR
        elif name.startswith("Cluster "):
            trace.marker.color = OTHER_CLUSTER_COLORS[_cluster_number(name) % len(OTHER_CLUSTER_COLORS)]
    fig.update_layout(legend_title_text="")
    return fig


def _mercator_y(lat: float) -> float:
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def fit_facility_map(fig: go.Figure, *, width_px: int = 440, height_px: int = 440, padding: float = 0.2) -> go.Figure:
    """
    Centre and zoom the facility map on the anchor, the official pin, and the
    geofence ring, with `padding` on each side, and put the legend under the
    map so it covers none of them. Other traces, such as fix events far away,
    stay on the map but do not set the view. `width_px` is the narrowest the
    map column gets on a desktop screen, so wider screens only add margin.
    """
    lats: List[float] = []
    lons: List[float] = []
    for trace in fig.data:
        if trace.name and trace.name.startswith(FACILITY_MAP_FOCUS):
            lats += [v for v in trace.lat if v is not None and not pd.isna(v)]
            lons += [v for v in trace.lon if v is not None and not pd.isna(v)]
    fig.update_layout(
        height=height_px,
        legend=dict(orientation="h", yanchor="top", y=-0.01, xanchor="left", x=0),
        margin=dict(b=0),
    )
    if not lats:
        return fig
    lon_span = (max(lons) - min(lons)) * (1 + 2 * padding)
    y_span = (_mercator_y(max(lats)) - _mercator_y(min(lats))) * (1 + 2 * padding)
    zooms = []
    if lon_span > 0:
        zooms.append(math.log2(width_px * 360 / (MAP_TILE_PX * lon_span)))
    if y_span > 0:
        zooms.append(math.log2(height_px * 2 * math.pi / (MAP_TILE_PX * y_span)))
    center = dict(lat=(max(lats) + min(lats)) / 2, lon=(max(lons) + min(lons)) / 2)
    fig.update_layout(map=dict(center=center, zoom=min(zooms + [17]) if zooms else 15))
    return fig
