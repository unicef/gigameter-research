"""
Country audit: one country's LATEST build, optionally sliced by facility-local
date and app version, audited on Run. Opening a country reads the ledger and
shows the build at once; an uncached audit waits for Run, and a cached one is
shown straight away. Only the open tab is rendered.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Optional, Tuple

import streamlit as st

from src.spatial_intelligence.config import DEFAULT_CONFIG, KNOWN_STRATEGIES
from src.utils.dashboard_data import (
    BuildFacets,
    SliceKey,
    country_label,
    format_data_as_of,
    slice_key,
    slice_problem,
    slice_rows,
)
from src.utils.ledger_store import Build, LedgerNotFoundError, list_countries, resolve_ledger
from tabs.common import DOCS, TAB_AUDIT, TAB_DEVICE, TAB_FACILITY, TAB_GOVERNANCE, TAB_KEY
from tabs.tab_01_governance import render_tab_governance
from tabs.tab_02_national_audit import render_tab_national_audit
from tabs.tab_03_facility_truth import render_tab_facility_truth
from tabs.tab_04_device_mobility import render_tab_device_mobility
from views.common import (
    COUNTRY_PARAM,
    OVERRIDES_KEY,
    Overrides,
    active_overrides,
    audit_cache,
    audit_key,
    audit_pool,
    build_audit,
    load_facets,
)

# Settings exposed in the Advanced panel: (label, step, help).
OVERRIDE_FIELDS = {
    "min_support_device_days": ("Minimum support (device-days)", 1, "Device-days a cluster needs to be supported."),
    "burst_window_s": ("Fix-event burst window (s)", 60.0, "Gap that starts a new fix event."),
    "device_eps_m": ("Device DBSCAN radius (m)", 25.0, "Neighbourhood radius for device clusters."),
    "anchor_eps_m": ("Facility DBSCAN radius (m)", 25.0, "Neighbourhood radius for facility clusters."),
    "govt_anchor_radius_m": ("Official-pin search radius (m)", 250.0, "Govt-proximity strategy radius."),
    "verified_max_m": ("Verified up to (m)", 25.0, "Track 1 VERIFIED distance band."),
    "mismatch_min_m": ("Mismatch from (m)", 50.0, "Track 1 MISMATCH distance band."),
    "other_entity_radius_m": ("Other-entity radius (m)", 25.0, "Track 3 nearby-entity radius."),
}
DATES_KEY = "staged_dates"
VERSIONS_KEY = "staged_versions"
STRATEGIES_KEY = "staged_strategies"
GEOFENCE_KEY = "geofence_radius"
ACTIVE_SLICE_KEY = "_active_slice"
STAGED_FOR_KEY = "_staged_for"
RUN_KEY = "_run_requested"
SHOWN_KEY = "_shown_audit"


def _override_key(name: str) -> str:
    return f"staged_{name}"


@dataclass(frozen=True)
class Staged:
    """The settings in the sidebar panel, which take effect on Run."""

    slice: SliceKey
    overrides: Overrides
    problem: Optional[str]


def _stage(facets: BuildFacets, active_slice: SliceKey, overrides: Dict[str, Any]) -> None:
    """Put the panel's widgets at `active_slice` and `overrides`."""
    if active_slice is None:
        dates, versions = (facets.min_date, facets.max_date), facets.versions
    else:
        start, end, versions = active_slice
        dates = (start, end)
    st.session_state[DATES_KEY] = dates
    st.session_state[VERSIONS_KEY] = list(versions)
    for name in OVERRIDE_FIELDS:
        st.session_state[_override_key(name)] = overrides.get(name, getattr(DEFAULT_CONFIG, name))
    st.session_state[STRATEGIES_KEY] = list(overrides.get("strategies", DEFAULT_CONFIG.strategies))


def _read_staged(facets: BuildFacets) -> Staged:
    dates: Tuple[date, ...] = tuple(st.session_state.get(DATES_KEY) or ())
    versions = st.session_state.get(VERSIONS_KEY) or []
    values: Dict[str, Any] = {name: st.session_state[_override_key(name)] for name in OVERRIDE_FIELDS}
    values["strategies"] = tuple(st.session_state.get(STRATEGIES_KEY) or ())
    changed = {name: value for name, value in values.items() if value != getattr(DEFAULT_CONFIG, name)}
    problem = slice_problem(facets, dates, versions)
    if problem is None:
        try:
            DEFAULT_CONFIG.with_overrides(**changed)
        except ValueError as exc:
            problem = str(exc)
    staged_slice = slice_key(facets, dates, versions) if problem is None else None
    return Staged(slice=staged_slice, overrides=tuple(sorted(changed.items())), problem=problem)


def _version_label(facets: BuildFacets, version: str) -> str:
    rows = facets.version_rows[version]
    return f"{version} ({rows:,} rows, {rows / facets.rows:.0%})"


@st.fragment
def _staged_panel(build: Build, facets: BuildFacets, active_slice: SliceKey, overrides: Overrides, shown: bool) -> None:
    """Audit settings. A change reruns only this panel; Run commits it and reruns the page."""
    with st.container(border=True):
        st.markdown("**Audit settings**")
        single_day = facets.min_date == facets.max_date
        st.date_input(
            "Local dates",
            min_value=facets.min_date,
            max_value=facets.max_date,
            key=DATES_KEY,
            disabled=single_day,
            help="Facility-local dates (`local_date`), both ends included.",
        )
        if single_day:
            st.caption(f"This build holds one local day, {facets.min_date}.")
        st.multiselect(
            "App versions",
            options=list(facets.versions),
            key=VERSIONS_KEY,
            format_func=lambda version: _version_label(facets, version),
            help="Row counts and shares are for the whole build.",
        )
        with st.expander("Advanced: calibration overrides", icon=":material/tune:", expanded=bool(overrides)):
            st.caption(
                f"Override v{DEFAULT_CONFIG.methodology_version} settings for this session to test a "
                f"calibration idea. See the [parameter reference]({DOCS['parameters']})."
            )
            for name, (label, step, help_text) in OVERRIDE_FIELDS.items():
                default = getattr(DEFAULT_CONFIG, name)
                st.number_input(
                    label,
                    min_value=type(default)(0),
                    step=type(default)(step),
                    key=_override_key(name),
                    help=f"{help_text} Default {default:g}.",
                )
            st.multiselect(
                "Anchor strategies",
                options=list(KNOWN_STRATEGIES),
                key=STRATEGIES_KEY,
                help=f"Default: {', '.join(DEFAULT_CONFIG.strategies)}.",
            )

        staged = _read_staged(facets)
        unchanged = staged.problem is None and (staged.slice, staged.overrides) == (active_slice, overrides)
        if staged.problem:
            st.warning(staged.problem, icon=":material/block:")
        elif not unchanged:
            st.markdown(":orange-badge[Pending changes] Click Run to audit these settings.")
        elif shown:
            st.markdown(":green-badge[Showing these settings]")
        elif st.session_state.get(SHOWN_KEY) == audit_key(build, active_slice, overrides):
            st.markdown(":gray-badge[Audit no longer cached]")
        else:
            st.markdown(":gray-badge[Not run yet]")
        if staged.problem is None:
            rows = facets.rows if staged.slice is None else slice_rows(facets, staged.slice[:2], staged.slice[2])
            st.caption(f"{rows:,} rows in these settings.")

        run_col, reset_col = st.columns(2)
        run = run_col.button(
            "Run", type="primary", width="stretch", disabled=staged.problem is not None or (unchanged and shown)
        )
        reset_col.button("Reset", width="stretch", on_click=_stage, args=(facets, None, {}), help="Whole build, default settings.")
    if run:
        st.session_state[OVERRIDES_KEY] = dict(staged.overrides)
        st.session_state[ACTIVE_SLICE_KEY] = {"build": (build.iso3, build.build_id), "slice": staged.slice}
        st.session_state[RUN_KEY] = True
        st.rerun()


def _dataset_panel(build: Build, facets: BuildFacets, engine: Optional[Dict[str, Any]], sliced: bool) -> None:
    manifest = build.manifest
    warnings = manifest["warnings"]
    with st.container(border=True):
        st.markdown("**Dataset**")
        st.caption(
            f"Build: {facets.rows:,} rows · {facets.schools:,} facilities · {facets.devices:,} devices  \n"
            f"{facets.min_date} to {facets.max_date} (local dates)"
        )
        if engine is not None and sliced:
            st.caption(f"Audited: {engine['rows']:,} rows · {engine['schools']:,} facilities · {engine['devices']:,} devices")
        data_as_of = format_data_as_of(manifest["data_as_of"], manifest["data_as_of"])
        st.caption(f"Data as of {data_as_of} · build `{build.build_id}`")
        pins_label = engine["pins_label"] if engine else f"Pins snapshot of this build ({manifest['pins']['rows']:,} pins)"
        st.caption(f"Official pins: {pins_label}")
        st.caption(
            f"Without a pin (whole build): schools {warnings['schools_without_pin']:,} · "
            f"rows {warnings['rows_without_pin']:,}"
        )
        st.caption("Only rows with Google Wi-Fi coordinates are in the ledger; IP coordinates are never used.")
        if engine is not None:
            st.caption(f"Audit built in {engine['build_s']:.1f} s")


# -------------------------------------------------------------------
# Build and settings
# -------------------------------------------------------------------
with st.sidebar:
    st.header("GigaMeter spatial research")
    try:
        country = st.selectbox(
            "Country",
            options=list_countries(),
            format_func=lambda iso3: country_label(iso3, cached=False),
            key=COUNTRY_PARAM,
            bind="query-params",
            help="Countries with a readable LATEST build under the ledger directory.",
        )
        build = resolve_ledger(country)
    except LedgerNotFoundError as exc:
        st.error(str(exc), icon=":material/folder_off:")
        st.stop()

facets = load_facets(str(build.ledger_path), build.build_id)
build_ref = (build.iso3, build.build_id)
active = st.session_state.get(ACTIVE_SLICE_KEY)
if not active or active["build"] != build_ref:
    active = {"build": build_ref, "slice": None}
    st.session_state[ACTIVE_SLICE_KEY] = active
active_slice: SliceKey = active["slice"]
overrides = active_overrides()
if st.session_state.get(STAGED_FOR_KEY) != build_ref or DATES_KEY not in st.session_state:
    _stage(facets, active_slice, dict(overrides))
    st.session_state[STAGED_FOR_KEY] = build_ref

cache = audit_cache()
key = audit_key(build, active_slice, overrides)
engine = cache.peek(key)
if st.session_state.pop(RUN_KEY, False) and engine is None:
    rows = facets.rows if active_slice is None else slice_rows(facets, active_slice[:2], active_slice[2])
    waiting = "Waiting for another audit to finish, then auditing" if cache.building() else "Auditing"
    try:
        with st.spinner(f"{waiting} {build.iso3} on {rows:,} rows...", show_time=True):
            engine = cache.get_or_build(
                key, lambda: build_audit(build, active_slice, overrides), pool=audit_pool(active_slice)
            )
    except Exception as exc:  # noqa: BLE001 - surfaced in the page
        st.error(f"Could not build the audit for {country}: {type(exc).__name__}: {exc}", icon=":material/error:")
        st.exception(exc)
        st.stop()
if engine is not None:
    st.session_state[SHOWN_KEY] = key

with st.sidebar:
    _staged_panel(build, facets, active_slice, overrides, engine is not None)
    with st.container(border=True):
        st.markdown("**Device geofence**")
        st.caption("Live: changes only the Facility inspector and Device mobility tabs, without rebuilding the audit.")
        geofence_radius = st.slider(
            "Radius (m)",
            min_value=50,
            max_value=1000,
            value=int(DEFAULT_CONFIG.geofence_radius_m),
            step=25,
            key=GEOFENCE_KEY,
            persist_state="session",
            help=f"Device mobility audit only; does not change facility flags. [Geofence audit]({DOCS['geofence']})",
        )
    _dataset_panel(build, facets, engine, sliced=active_slice is not None)

# -------------------------------------------------------------------
# Header and tabs
# -------------------------------------------------------------------
config = DEFAULT_CONFIG.with_overrides(**dict(overrides))
with st.container(horizontal=True, vertical_alignment="center"):
    st.title(f"{country_label(country, cached=False)} spatial audit", anchor=False)
    st.space("stretch")
    st.markdown(
        f":blue-badge[Methodology v{config.methodology_version}] "
        + (f":orange-badge[Custom config `{config.config_hash}`]" if overrides else f":gray-badge[Config `{config.config_hash}`]")
        + (" :orange-badge[Filtered slice]" if active_slice is not None else "")
        + f" [Blueprint]({DOCS['blueprint']})"
    )
if overrides:
    st.caption("Overrides: " + ", ".join(f"`{k}` = {v}" for k, v in overrides))
if active_slice is not None:
    start, end, versions = active_slice
    st.caption(f"Slice: local dates {start} to {end} · app versions {', '.join(versions)}. The national audit covers only these rows.")

if engine is None:
    rows = facets.rows if active_slice is None else slice_rows(facets, active_slice[:2], active_slice[2])
    lead = (
        "Audit no longer cached. Click Run in the sidebar to rebuild it."
        if st.session_state.get(SHOWN_KEY) == key
        else "Audit not run for this build. Click Run in the sidebar."
    )
    st.info(
        f"{lead} It covers {rows:,} rows. Uncached audits of the largest builds take about 3 minutes.",
        icon=":material/play_circle:",
    )
    st.stop()

validator = engine["validator"]
tab_labels = [TAB_GOVERNANCE, TAB_AUDIT, TAB_FACILITY, TAB_DEVICE]
tabs = st.tabs(tab_labels, key=TAB_KEY, on_change="rerun")
renderers = [
    (lambda: render_tab_governance(validator), False),
    (lambda: render_tab_national_audit(validator), False),
    (lambda: render_tab_facility_truth(validator, geofence_radius), True),
    (lambda: render_tab_device_mobility(validator), True),
]
for tab, (render, uses_geofence) in zip(tabs, renderers):
    with tab:
        if not tab.open:
            continue
        if uses_geofence:
            # The validator is shared by every session; its analyzer holds one radius at a time.
            with engine["geofence_lock"]:
                validator.mobility_analyzer.set_geofence_radius(geofence_radius)
                render()
        else:
            render()
