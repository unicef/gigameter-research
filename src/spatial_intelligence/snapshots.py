"""Bind verification to the exact Parquet bytes, before normalizing any rows."""

import hashlib
from io import BytesIO

import pandas as pd
import pyarrow.parquet as pq

from src.utils.ledger_store import Build


def _checked_bytes(build: Build, kind: str) -> BytesIO:
    manifest = build.manifest
    if manifest.get("country_iso3") != build.iso3 or manifest.get("build_id") != build.build_id:
        raise ValueError("Build identity does not match manifest")
    path = build.pins_path if kind == "pins" else build.ledger_path
    expected = manifest.get(kind) or {}
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected.get("sha256"):
        raise ValueError(f"{kind} digest does not match manifest")
    stream = BytesIO(data)
    count = pq.read_metadata(stream).num_rows
    if not count or count != expected.get("rows"):
        raise ValueError(f"{kind} row count is zero or does not match manifest")
    stream.seek(0)
    return stream


def verified_pins(build: Build, country_iso3: str) -> pd.DataFrame:
    """Return only the snapshot verified for this exact country and build."""
    if build.iso3 != country_iso3:
        raise ValueError("Pin snapshot country does not match audit country")
    return pd.read_parquet(_checked_bytes(build, "pins"))


def verify_build(build: Build) -> None:
    """Fail replay before starting any worker if either input is inconsistent."""
    for kind in ("ledger", "pins"):
        _checked_bytes(build, kind)
