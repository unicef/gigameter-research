"""
Module: views/common.py
Purpose: Cached loaders, the shared audit cache, and audit keys for the
         dashboard pages. Pages import these from here, never from `app.py`:
         the entrypoint runs the password gate and navigation on import.
"""

import threading
import time
from typing import Any, Dict, Hashable, Tuple

import pandas as pd
import streamlit as st

from src.spatial_intelligence.config import DEFAULT_CONFIG
from src.spatial_intelligence.facility_validator import FacilityValidator
from src.utils.audit_cache import AuditCache, PoolLimits
from src.utils.dashboard_data import BuildFacets, SliceKey, apply_slice, build_facets
from src.utils.data_loader import TelemetryLoader
from src.utils.ledger_store import Build

INDEX_PAGE = "views/coverage_index.py"
AUDIT_PAGE = "views/country_audit.py"
COUNTRY_PARAM = "country"
OVERRIDES_KEY = "config_overrides"
FULL_POOL, SLICE_POOL = "full", "slice"
AUDIT_POOLS = {
    FULL_POOL: PoolLimits(max_entries=4, idle_ttl_s=12 * 3600),
    SLICE_POOL: PoolLimits(max_entries=2, idle_ttl_s=2 * 3600),
}

Overrides = Tuple[Tuple[str, Any], ...]


@st.cache_data(show_spinner="Loading ledger...", max_entries=2)
def load_ledger(path: str, build_id: str) -> pd.DataFrame:
    """The build's ledger as it is: its pins stay, and local time is computed on load."""
    return TelemetryLoader().load(file_path=path)


@st.cache_data(show_spinner=False, max_entries=4)
def load_pins(path: str, build_id: str) -> pd.DataFrame:
    """The build's pins snapshot, every school in the country, for Track 3."""
    return pd.read_parquet(path)


@st.cache_data(show_spinner="Reading the build...", max_entries=64)
def load_facets(path: str, build_id: str) -> BuildFacets:
    """Row counts by local date and app version, and the build's totals."""
    return build_facets(load_ledger(path, build_id))


@st.cache_resource
def audit_cache() -> AuditCache:
    """The audits every session shares."""
    return AuditCache(AUDIT_POOLS)


def active_overrides() -> Overrides:
    """This session's active calibration overrides, as a sorted, hashable tuple."""
    return tuple(sorted(st.session_state.get(OVERRIDES_KEY, {}).items()))


def audit_key(build: Build, slice_key: SliceKey, overrides: Overrides) -> Hashable:
    """One audit: a country's build, its slice (None for the whole build), and the overrides."""
    return (build.iso3, build.build_id, slice_key, overrides)


def audit_pool(slice_key: SliceKey) -> str:
    return FULL_POOL if slice_key is None else SLICE_POOL


def build_audit(build: Build, slice_key: SliceKey, overrides: Overrides) -> Dict[str, Any]:
    """Validator and audit for one slice of a build and one configuration, all tracks on the build's pins."""
    started = time.perf_counter()
    ledger = apply_slice(load_ledger(str(build.ledger_path), build.build_id), slice_key)
    config = DEFAULT_CONFIG.with_overrides(**dict(overrides))
    validator = FacilityValidator(
        telemetry_df=ledger, config=config, entity_pins=load_pins(str(build.pins_path), build.build_id)
    )
    validator.run_national_facility_audit()
    return {
        "validator": validator,
        "pins_label": f"Pins snapshot of this build ({len(validator.entity_pins):,} pins)",
        "rows": len(ledger),
        "schools": int(ledger["school_id_giga"].nunique()),
        "devices": int(ledger["device_id"].nunique()),
        "build_s": time.perf_counter() - started,
        "geofence_lock": threading.Lock(),
    }
