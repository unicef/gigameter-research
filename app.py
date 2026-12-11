"""
GigaMeter spatial research dashboard.

Visualises the multi-track facility audit for research review: ledger
governance, the national audit, single facilities, and single devices. One
cached `FacilityValidator` per country and configuration feeds every tab, and
only the open tab is rendered.

Each country's LATEST build is resolved through `src.utils.ledger_store` from
`GIGAMETER_LEDGER_DIR` (default `data/spatial_confidence_ledger` under the
repository) and read as it is. Track 3 takes its pins from the same build's
pins snapshot, so the app makes no Delta Sharing call.
Access requires `password` in `.streamlit/secrets.toml` unless
`GIGAMETER_AUTH_DISABLED=1` is set for local development.
"""

import hashlib
import hmac
import os
import time
from typing import Any, Dict, Optional, Tuple

import pandas as pd
import streamlit as st

from src.spatial_intelligence.config import DEFAULT_CONFIG, KNOWN_STRATEGIES, SpatialConfig
from src.spatial_intelligence.facility_validator import FacilityValidator
from src.utils.data_loader import TelemetryLoader
from src.utils.ledger_store import Build, LedgerNotFoundError, list_countries, resolve_ledger
from tabs.common import DOCS, TAB_AUDIT, TAB_DEVICE, TAB_FACILITY, TAB_GOVERNANCE, TAB_KEY
from tabs.tab_01_governance import render_tab_governance
from tabs.tab_02_national_audit import render_tab_national_audit
from tabs.tab_03_facility_truth import render_tab_facility_truth
from tabs.tab_04_device_mobility import render_tab_device_mobility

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
OVERRIDES_KEY = "config_overrides"
AUTH_DISABLED_ENV = "GIGAMETER_AUTH_DISABLED"
AUTH_STATE_KEY = "_authenticated_digest"

st.set_page_config(
    page_title="GigaMeter spatial research",
    page_icon=":material/satellite_alt:",
    layout="wide",
    initial_sidebar_state="expanded",
)


# -------------------------------------------------------------------
# Password gate
# -------------------------------------------------------------------
def _configured_password() -> Optional[str]:
    """Return the shared password from Streamlit secrets, or None if missing/empty."""
    try:
        password = st.secrets["password"]
    except Exception:  # noqa: BLE001 - missing file, missing key, or invalid TOML fails closed
        return None
    if not isinstance(password, str) or not password.strip():
        return None
    return password


def _require_password() -> None:
    """Stop execution before any data loading or UI rendering until authenticated."""
    if os.environ.get(AUTH_DISABLED_ENV) == "1":
        return

    configured = _configured_password()
    if configured is None:
        st.session_state.pop(AUTH_STATE_KEY, None)
        st.error(
            "Dashboard password is not configured. Add `password` to `.streamlit/secrets.toml` "
            "(see `.streamlit/secrets.toml.example`) or set `GIGAMETER_AUTH_DISABLED=1` for local development.",
            icon=":material/lock:",
        )
        st.stop()

    expected_digest = hashlib.sha256(configured.encode("utf-8")).hexdigest()
    saved_digest = st.session_state.get(AUTH_STATE_KEY)
    if isinstance(saved_digest, str) and hmac.compare_digest(saved_digest, expected_digest):
        return

    st.title("GigaMeter spatial research", anchor=False)
    col, _ = st.columns([1, 2])
    with col:
        with st.form("password_gate_form"):
            entered = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            if hmac.compare_digest(entered.encode("utf-8"), configured.encode("utf-8")):
                st.session_state[AUTH_STATE_KEY] = expected_digest
                st.rerun()
            st.error("Wrong password", icon=":material/error:")
    st.stop()


_require_password()


# -------------------------------------------------------------------
# Cached data and engines
# -------------------------------------------------------------------
@st.cache_data(show_spinner="Loading ledger...", max_entries=4)
def load_ledger(path: str, build_id: str) -> pd.DataFrame:
    """The build's ledger as it is: its pins stay, and local time is computed on load."""
    return TelemetryLoader().load(file_path=path)


@st.cache_data(show_spinner=False, max_entries=4)
def load_pins(path: str, build_id: str) -> pd.DataFrame:
    """The build's pins snapshot, every school in the country, for Track 3."""
    return pd.read_parquet(path)


@st.cache_resource(show_spinner="Running the facility audit...", max_entries=4, ttl="6h")
def build_engine(
    build_id: str, ledger_path: str, pins_path: str, overrides: Tuple[Tuple[str, Any], ...]
) -> Dict[str, Any]:
    """Validator and audit for one build and configuration, all tracks on the build's pins."""
    started = time.perf_counter()
    df = load_ledger(ledger_path, build_id)
    config = DEFAULT_CONFIG.with_overrides(**dict(overrides))
    validator = FacilityValidator(telemetry_df=df, config=config, entity_pins=load_pins(pins_path, build_id))
    validator.run_national_facility_audit()
    return {
        "validator": validator,
        "pins_label": f"Pins snapshot of this build ({len(validator.entity_pins):,} pins)",
        "build_s": time.perf_counter() - started,
    }


# -------------------------------------------------------------------
# Sidebar
# -------------------------------------------------------------------
def _overrides_panel() -> Tuple[Tuple[str, Any], ...]:
    overrides: Dict[str, Any] = st.session_state.setdefault(OVERRIDES_KEY, {})
    with st.expander("Advanced: calibration overrides", icon=":material/tune:", expanded=bool(overrides)):
        st.caption(
            f"Override v{DEFAULT_CONFIG.methodology_version} settings for this session to test a "
            f"calibration idea. See the [parameter reference]({DOCS['parameters']})."
        )
        with st.form("overrides_form", border=False):
            values: Dict[str, Any] = {}
            for name, (label, step, help_text) in OVERRIDE_FIELDS.items():
                default = getattr(DEFAULT_CONFIG, name)
                values[name] = st.number_input(
                    label,
                    value=overrides.get(name, default),
                    min_value=type(default)(0),
                    step=type(default)(step),
                    help=f"{help_text} Default {default:g}.",
                )
            values["strategies"] = tuple(
                st.multiselect(
                    "Anchor strategies",
                    options=list(KNOWN_STRATEGIES),
                    default=list(overrides.get("strategies", DEFAULT_CONFIG.strategies)),
                    help=f"Default: {', '.join(DEFAULT_CONFIG.strategies)}.",
                )
            )
            apply_col, reset_col = st.columns(2)
            applied = apply_col.form_submit_button("Apply", type="primary", width="stretch")
            reset = reset_col.form_submit_button("Reset", width="stretch")
        if applied:
            changed = {k: v for k, v in values.items() if v != getattr(DEFAULT_CONFIG, k)}
            try:
                DEFAULT_CONFIG.with_overrides(**changed)
            except ValueError as exc:
                st.error(str(exc), icon=":material/error:")
            else:
                st.session_state[OVERRIDES_KEY] = overrides = changed
                st.rerun()
        if reset:
            st.session_state[OVERRIDES_KEY] = {}
            st.rerun()
    return tuple(sorted(overrides.items()))


def _dataset_panel(df: pd.DataFrame, build: Build, engine: Dict[str, Any]) -> None:
    manifest = build.manifest
    warnings = manifest["warnings"]
    with st.container(border=True):
        st.markdown("**Dataset**")
        dates = df["local_date"].dropna()
        st.markdown(
            f"{len(df):,} rows · {df['school_id_giga'].nunique():,} facilities · "
            f"{df['device_id'].nunique():,} devices  \n"
            f"{dates.min()} to {dates.max()} (local dates)"
        )
        st.caption(f"Data as of {manifest['data_as_of']} (UTC) · build `{build.build_id}`")
        if "app_version" in df.columns:
            versions = df["app_version"].value_counts(normalize=True).head(3)
            st.caption(
                "App versions: " + ", ".join(f"{v} ({share:.0%})" for v, share in versions.items())
            )
        st.caption(f"Official pins: {engine['pins_label']}")
        st.caption(
            f"Schools without a pin: {warnings['schools_without_pin']:,} · "
            f"rows without a pin: {warnings['rows_without_pin']:,}"
        )
        st.caption(
            "Only rows with Google Wi-Fi coordinates are in the ledger; IP coordinates are never used."
        )
        st.caption(f"Audit built in {engine['build_s']:.1f} s")


with st.sidebar:
    st.header("GigaMeter spatial research")
    try:
        countries = list_countries()
    except LedgerNotFoundError as exc:
        st.error(str(exc), icon=":material/folder_off:")
        st.stop()
    country = st.selectbox(
        "Country", options=countries, help="Countries with a LATEST build under the ledger directory."
    )
    geofence_radius = st.slider(
        "Device geofence radius (m)",
        min_value=50,
        max_value=1000,
        value=int(DEFAULT_CONFIG.geofence_radius_m),
        step=25,
        help=f"Device mobility audit only; does not change facility flags. [Geofence audit]({DOCS['geofence']})",
    )
    overrides = _overrides_panel()

try:
    build = resolve_ledger(country)
except LedgerNotFoundError as exc:
    st.error(str(exc), icon=":material/folder_off:")
    st.stop()
try:
    engine = build_engine(build.build_id, str(build.ledger_path), str(build.pins_path), overrides)
except Exception as exc:  # noqa: BLE001 - surfaced in the page
    st.error(f"Could not build the audit for {country}: {type(exc).__name__}: {exc}", icon=":material/error:")
    st.exception(exc)
    st.stop()

validator: FacilityValidator = engine["validator"]
validator.mobility_analyzer.set_geofence_radius(geofence_radius)
df_telemetry = validator.spatial_profiler.df

with st.sidebar:
    _dataset_panel(df_telemetry, build, engine)

# -------------------------------------------------------------------
# Header and tabs
# -------------------------------------------------------------------
config: SpatialConfig = validator.config
with st.container(horizontal=True, vertical_alignment="center"):
    st.title(f"{country} spatial audit", anchor=False)
    st.space("stretch")
    st.markdown(
        f":blue-badge[Methodology v{config.methodology_version}] "
        + (f":orange-badge[Custom config `{config.config_hash}`]" if overrides else f":gray-badge[Config `{config.config_hash}`]")
        + f" [Blueprint]({DOCS['blueprint']})"
    )
if overrides:
    st.caption("Overrides: " + ", ".join(f"`{k}` = {v}" for k, v in overrides))

tab_labels = [TAB_GOVERNANCE, TAB_AUDIT, TAB_FACILITY, TAB_DEVICE]
tabs = st.tabs(tab_labels, key=TAB_KEY, on_change="rerun")
renderers = [
    lambda: render_tab_governance(validator),
    lambda: render_tab_national_audit(validator),
    lambda: render_tab_facility_truth(validator, geofence_radius),
    lambda: render_tab_device_mobility(validator),
]
for tab, render in zip(tabs, renderers):
    with tab:
        if tab.open:
            render()
