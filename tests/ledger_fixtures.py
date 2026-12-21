"""
Synthetic rows shaped like the all-country ledger and coverage queries' results,
and minimal build folders for code that only resolves builds.

Country codes (`QQA`, `QQB`), identifiers, network names, and MAC addresses
are invented. Coordinates sit on an arbitrary synthetic grid.
"""

import hashlib
import json
from pathlib import Path

import pandas as pd


def fake_build(root: Path, iso3: str, build_id: str, *, pins=None) -> Path:
    """A one-row build folder under `root`, without LATEST; returns the folder."""
    build_dir = root / iso3 / build_id
    build_dir.mkdir(parents=True)
    pd.DataFrame({"measurement_id": [1]}).to_parquet(build_dir / "ledger.parquet")
    if pins is None:
        pins = pd.DataFrame({"school_id_giga": ["school-1"], "latitude": [10.0], "longitude": [20.0]})
    pins.to_parquet(build_dir / "pins.parquet")
    manifest = {"build_id": build_id, "country_iso3": iso3}
    for name, count in (("pins", len(pins)), ("ledger", 1)):
        digest = hashlib.sha256((build_dir / f"{name}.parquet").read_bytes()).hexdigest()
        manifest[name] = {"rows": count, "sha256": digest}
    (build_dir / "manifest.json").write_text(json.dumps(manifest))
    return build_dir


def ledger_row(measurement_id: int, iso3: str, school: str, created: str, /, **overrides) -> dict:
    """One ledger query row; `created` is a UTC time, and `overrides` replace any column."""
    row = {
        "measurement_id": measurement_id,
        "school_id_giga": school,
        "school_id_govt": f"govt-{school}",
        "school_name": f"School {school}",
        "country": f"Country {iso3}",
        "iso3_code": iso3,
        "device_id": "device-1",
        "browser_id": "browser-1",
        "created_timestamp": pd.Timestamp(created, tz="UTC"),
        "detected_latitude": 10.0,
        "detected_longitude": 20.0,
        "detected_location_accuracy": 25.0,
        "bssid_count": 1,
        "app_version": "2.0.3",
        "offline_synced": False,
        "ndt_start_time": pd.Timestamp(created, tz="UTC") - pd.Timedelta(seconds=23),
        "backend_device_id": "backend-1",
        "app_instance_id": "instance-1",
        "wifi_unavailable_reason": None,
        "ssid_source": None,
        "detected_wifi_ssid": "SyntheticNet",
        "detected_wifi_bssid": ":".join(("00", "00", "5e", "00", "53", "01")),
        "wifi_signal_dbm": -60.0,
    }
    row.update(overrides)
    return row


def coverage_row(
    iso3: str,
    month_utc: str,
    rows_total: int,
    rows_with_coords: int,
    schools_any: int,
    schools_with_coords: int,
    /,
) -> dict:
    """One coverage query row for `iso3` in `month_utc`, its counts in the query's column order."""
    return {
        "iso3_code": iso3,
        "month_utc": month_utc,
        "rows_total": rows_total,
        "rows_with_coords": rows_with_coords,
        "schools_any": schools_any,
        "schools_with_coords": schools_with_coords,
    }
