"""
Country coverage index: one row per country, read from its LATEST manifest
only, so the page reads no ledger. Selecting a row opens that country's audit.
"""

import streamlit as st

from src.utils.dashboard_data import OK_STATUS, index_frame, index_summary, scan_countries, selected_country
from src.utils.ledger_manifest import MONTH_UTC_NOTE
from src.utils.ledger_store import LedgerNotFoundError
from tabs.common import pct_column
from views.common import AUDIT_PAGE, COUNTRY_PARAM, active_overrides, audit_cache, audit_key

TABLE_NONCE_KEY = "_index_table_nonce"
TABLE_IDS_KEY = "_index_table_ids"
OPENABLE_KEY = "_index_openable"
OPEN_KEY = "_index_open_country"
NOTICE_KEY = "_index_notice"

TABLE_COLUMNS = {
    "iso3": st.column_config.TextColumn("Country", pinned=True),
    "status": st.column_config.TextColumn("Status", help="OK, or why the LATEST build cannot be read."),
    "audit_cached": st.column_config.CheckboxColumn(
        "Audit cached", help="The full-build audit for your active configuration opens without Run."
    ),
    "rows_with_coords": st.column_config.NumberColumn("Rows with coords", help="Ledger rows: rows with Wi-Fi coordinates."),
    "rows_total": st.column_config.NumberColumn("All rows", help="Rows with or without coordinates."),
    "coverage_pct": pct_column("Coord coverage", help="Rows with coordinates as a share of all rows, over every month."),
    "peak_schools_with_coords": st.column_config.NumberColumn(
        "Schools with coords (peak month)", help="Highest monthly count; schools are counted per UTC month."
    ),
    "peak_schools_any": st.column_config.NumberColumn("Schools any (peak month)", help="Highest monthly count."),
    "latest_month": st.column_config.TextColumn("Latest month (UTC)"),
    "latest_schools_with_coords": st.column_config.NumberColumn("Schools with coords (latest month)"),
    "latest_schools_any": st.column_config.NumberColumn("Schools any (latest month)"),
    "pins": st.column_config.NumberColumn("Pins", help="Schools in the build's pins snapshot."),
    "first_month": st.column_config.TextColumn("First month (UTC)"),
    "last_month": st.column_config.TextColumn("Last month (UTC)"),
    "schools_without_pin": st.column_config.NumberColumn("Schools without a pin"),
    "rows_without_pin": st.column_config.NumberColumn("Rows without a pin"),
    "null_device_id_rows": st.column_config.NumberColumn("Rows without a device ID"),
    "zero_zero_rows": st.column_config.NumberColumn("Rows at (0, 0)"),
    "pin_warnings": st.column_config.NumberColumn("Pin warnings", help="Pins out of range or at (0, 0)."),
    "rows_vs_previous": st.column_config.NumberColumn(
        "Rows vs previous build", help="Negative is a drop. Empty on a country's first build."
    ),
    "data_as_of": st.column_config.TextColumn("Data as of (UTC)"),
    "build_id": st.column_config.TextColumn("Build"),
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


target = st.session_state.pop(OPEN_KEY, None)
if target:
    st.switch_page(AUDIT_PAGE, query_params={COUNTRY_PARAM: target})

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

with st.container(horizontal=True):
    st.metric("Countries", summary.countries, help="Countries whose LATEST build is readable.", border=True)
    st.metric("Rows with coords", f"{summary.rows_with_coords:,}", border=True)
    st.metric(
        "Coord coverage",
        "n/a" if summary.coverage_pct is None else f"{summary.coverage_pct:.1f}%",
        help="Rows with coordinates as a share of all rows, over every country and month.",
        border=True,
    )
    st.metric("Pins", f"{summary.pins:,}", help="Schools in the pins snapshots.", border=True)
    st.metric("Audits cached", len(cached), help="Full-build audits for your active configuration.", border=True)
    data_as_of = summary.data_as_of_min if summary.data_as_of_min == summary.data_as_of_max else (
        f"{summary.data_as_of_min} to {summary.data_as_of_max}"
    )
    st.metric("Data as of (UTC)", data_as_of or "n/a", border=True)

broken = [entry for entry in entries if entry.problem]
if broken:
    st.warning(
        "Unreadable LATEST build, shown first in the table: " + ", ".join(entry.iso3 for entry in broken),
        icon=":material/warning:",
    )
notice = st.session_state.pop(NOTICE_KEY, None)
if notice:
    st.warning(notice, icon=":material/block:")

st.session_state[TABLE_IDS_KEY] = table["iso3"].tolist()
st.session_state[OPENABLE_KEY] = openable
st.caption(f"Select a row to open its audit. {MONTH_UTC_NOTE} Rows with status {OK_STATUS} can be opened.")
st.dataframe(
    table[list(TABLE_COLUMNS)],
    column_config=TABLE_COLUMNS,
    hide_index=True,
    width="stretch",
    key=_table_key(),
    on_select=_open_selected,
    selection_mode="single-row",
)
