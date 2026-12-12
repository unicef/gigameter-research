"""
Country coverage index: one row per country, read from its LATEST manifest
only, so the page reads no ledger. Open a country's audit from the launcher
or by selecting its row. The table has three views, each narrow enough to
read without scrolling sideways.
"""

import streamlit as st

from src.utils.dashboard_data import (
    UNREADABLE_FLAG,
    country_label,
    format_data_as_of,
    index_frame,
    index_summary,
    scan_countries,
    selected_country,
)
from src.utils.ledger_manifest import MONTH_UTC_NOTE
from src.utils.ledger_store import LedgerNotFoundError
from tabs.common import pct_column
from views.common import AUDIT_PAGE, AUDIT_POOLS, COUNTRY_PARAM, FULL_POOL, active_overrides, audit_cache, audit_key

TABLE_NONCE_KEY = "_index_table_nonce"
TABLE_IDS_KEY = "_index_table_ids"
OPENABLE_KEY = "_index_openable"
OPEN_KEY = "_index_open_country"
NOTICE_KEY = "_index_notice"
LAUNCHER_KEY = "index_launcher"
VIEW_KEY = "index_view"
ROW_PX, MAX_TABLE_PX = 35, 580


def _count(label: str, help: str):
    return st.column_config.NumberColumn(label, help=help, format="localized")


TABLE_COLUMNS = {
    "iso3": st.column_config.TextColumn("Country", pinned=True, width="small"),
    "audit_cached": st.column_config.CheckboxColumn(
        "Cached", width="small", help="The full-build audit for your active configuration opens without Run."
    ),
    "coverage_pct": st.column_config.ProgressColumn(
        "Coord coverage",
        min_value=0,
        max_value=100,
        format="%.1f%%",
        help="Rows with coordinates as a share of all rows, over every UTC month.",
    ),
    "rows_with_coords": _count("Rows with coords", "Ledger rows: measurements with Wi-Fi coordinates."),
    "latest_schools_with_coords": _count("Schools w/ coords (latest)", "Schools with coordinates in the latest UTC month."),
    "pins": _count("Pins", "Schools in the build's official pins snapshot."),
    "pins_with_coords_pct": pct_column(
        "% of pins w/ coords",
        help="Schools with coordinates in the latest UTC month, as a share of the schools in the pins "
        "snapshot. It can pass 100% when schools without a pin have rows.",
    ),
    "span_utc": st.column_config.TextColumn("Span (UTC)", help="First to last UTC month in the coverage counts."),
    "flags": st.column_config.TextColumn(
        "Flags",
        help=f"Blank when clean. {UNREADABLE_FLAG} when the LATEST build cannot be read, else the number of "
        "warning kinds: missing pins, (0, 0) rows, pin warnings, row drop. See Data health.",
    ),
    "status": st.column_config.TextColumn("Status", width="large", help="OK, or why the LATEST build cannot be read."),
    "null_device_id_rows": _count("Rows without a device ID", "Rows with a null device_id."),
    "schools_without_pin": _count("Schools without a pin", "Schools with rows but no pin in the snapshot."),
    "rows_without_pin": _count("Rows without a pin", "Rows of schools without a pin."),
    "zero_zero_rows": _count("Rows at (0, 0)", "Rows whose detected coordinates are exactly (0, 0)."),
    "pin_warnings": _count("Pin warnings", "Pins out of range or at (0, 0) in the snapshot."),
    "rows_total": _count("All rows", "Rows with or without coordinates, over every UTC month."),
    "peak_schools_with_coords": _count("Schools w/ coords (peak)", "Highest monthly count; schools are counted per UTC month."),
    "peak_schools_any": _count("Schools any (peak)", "Highest monthly count of schools with any row."),
    "latest_schools_any": _count("Schools any (latest)", "Schools with any row in the latest UTC month."),
    "rows_vs_previous": _count(
        "Rows vs previous", "Rows minus the previous build's; negative is a drop. Empty on a country's first build."
    ),
    "data_as_of": st.column_config.TextColumn("Data as of (UTC)"),
    "build_id": st.column_config.TextColumn("Build"),
}
VIEWS = {
    "Overview": [
        "iso3",
        "audit_cached",
        "coverage_pct",
        "rows_with_coords",
        "latest_schools_with_coords",
        "pins",
        "pins_with_coords_pct",
        "span_utc",
        "flags",
    ],
    "Data health": [
        "iso3",
        "status",
        "null_device_id_rows",
        "schools_without_pin",
        "rows_without_pin",
        "zero_zero_rows",
        "pin_warnings",
    ],
    "Provenance": [
        "iso3",
        "rows_total",
        "peak_schools_with_coords",
        "peak_schools_any",
        "latest_schools_any",
        "rows_vs_previous",
        "data_as_of",
        "build_id",
    ],
}


def _table_key() -> str:
    return f"index_table_{st.session_state.get(TABLE_NONCE_KEY, 0)}"


def _open_selected() -> None:
    state = st.session_state.get(_table_key())
    iso3 = selected_country(state.selection.rows if state else [], st.session_state.get(TABLE_IDS_KEY, []))
    st.session_state[TABLE_NONCE_KEY] = st.session_state.get(TABLE_NONCE_KEY, 0) + 1
    if iso3 is None:
        return
    if iso3 in st.session_state.get(OPENABLE_KEY, ()):
        st.session_state[OPEN_KEY] = iso3
    else:
        st.session_state[NOTICE_KEY] = f"{iso3} cannot be opened: its LATEST build is unreadable."


def _open(iso3: str) -> None:
    st.switch_page(AUDIT_PAGE, query_params={COUNTRY_PARAM: iso3})


target = st.session_state.pop(OPEN_KEY, None)
if target:
    _open(target)

st.title("Country coverage index", anchor=False)
try:
    entries = scan_countries()
except LedgerNotFoundError as exc:
    st.error(str(exc), icon=":material/folder_off:")
    st.stop()

cache = audit_cache()
overrides = active_overrides()
openable = [entry.iso3 for entry in entries if entry.figures is not None]
cached = {entry.iso3 for entry in entries if entry.figures is not None and cache.contains(audit_key(entry.build, None, overrides))}
table = index_frame(entries, cached=cached)
summary = index_summary(entries)
cache_size = AUDIT_POOLS[FULL_POOL].max_entries

with st.container(horizontal=True, vertical_alignment="center"):
    st.caption(f"Data as of {format_data_as_of(summary.data_as_of_min, summary.data_as_of_max)} · one row per country's LATEST build")
    with st.popover("About these metrics", icon=":material/info:"):
        st.markdown(
            "Every figure comes from each country's LATEST build manifest; this page reads no ledger.\n\n"
            f"- {MONTH_UTC_NOTE}\n"
            "- Schools are counted per UTC month, so the table shows the peak and latest month, not a total.\n"
            "- **Coord coverage**: rows with coordinates as a share of all rows.\n"
            "- **% of pins w/ coords**: schools with coordinates in the latest UTC month over the pins snapshot.\n"
            f"- **Flags**: blank when clean, {UNREADABLE_FLAG} when the build cannot be read, else the number of "
            "warning kinds. **Data health** shows each count and the reason a build is unreadable.\n"
            f"- **Cached**: the full-build audit for your active configuration is kept, so it opens without Run. "
            f"Up to {cache_size} full-build audits are kept."
        )

broken = [entry for entry in entries if entry.problem]
if broken:
    st.warning(
        "Unreadable LATEST build, shown first in the table: "
        + ", ".join(entry.iso3 for entry in broken)
        + "\n\n"
        + "\n".join(f"- {entry.problem}" for entry in broken),
        icon=":material/warning:",
    )
notice = st.session_state.pop(NOTICE_KEY, None)
if notice:
    st.warning(notice, icon=":material/block:")

kpis = [
    ("Countries", summary.countries, "Countries whose LATEST build is readable."),
    (
        "Rows with coords",
        f"{summary.rows_with_coords:,}",
        "Ledger rows, measurements with Wi-Fi coordinates, over every readable country.",
    ),
    (
        "Coord coverage",
        "n/a" if summary.coverage_pct is None else f"{summary.coverage_pct:.1f}%",
        "Rows with coordinates as a share of all rows, over every readable country and UTC month.",
    ),
    ("Pins", f"{summary.pins:,}", "Schools in the pins snapshots of every readable country."),
    (
        "Audits cached",
        f"{len(cached)} / {cache_size}",
        f"Full-build audits kept for your active configuration, out of the {cache_size} the dashboard keeps.",
    ),
]
for column, (label, value, help_text) in zip(st.columns(len(kpis)), kpis):
    column.metric(label, value, help=help_text, border=True)

with st.container(horizontal=True, vertical_alignment="bottom"):
    choice = st.selectbox(
        "Open a country audit",
        options=openable,
        index=None,
        format_func=lambda iso3: country_label(iso3, cached=iso3 in cached),
        placeholder="Type to search countries",
        key=LAUNCHER_KEY,
        width=360,
    )
    if st.button("Open audit", type="primary", icon=":material/arrow_forward:", disabled=choice is None):
        _open(choice)
    st.space("stretch")
    view = st.segmented_control(
        "Table view", options=list(VIEWS), default="Overview", required=True, key=VIEW_KEY, label_visibility="collapsed"
    )

columns = VIEWS[view]
st.session_state[TABLE_IDS_KEY] = table["iso3"].tolist()
st.session_state[OPENABLE_KEY] = openable
st.caption("Or select a row to open its audit. Hover a column header for its definition.")
st.dataframe(
    table[columns],
    column_config={column: TABLE_COLUMNS[column] for column in columns},
    hide_index=True,
    width="stretch",
    height=min(MAX_TABLE_PX, ROW_PX * (len(table) + 1) + 3),
    placeholder="",
    key=_table_key(),
    on_select=_open_selected,
    selection_mode="single-row",
)
