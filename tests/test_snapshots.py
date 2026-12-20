from dataclasses import replace

import pandas as pd
import pytest

from ledger_fixtures import fake_build
from src.spatial_intelligence.snapshots import verified_pins, verify_build
from src.utils.ledger_store import resolve_ledger


def test_verification_binds_manifest_to_snapshot(tmp_path):
    fake_build(tmp_path, "QQA", "sample")
    build = resolve_ledger("QQA", "sample", environ={"GIGAMETER_LEDGER_DIR": str(tmp_path)})
    verify_build(build)
    assert len(verified_pins(build, "QQA")) == 1
    for bad in (replace(build, iso3="QQB"), replace(build, build_id="wrong")):
        with pytest.raises(ValueError):
            verify_build(bad)
    with pytest.raises(ValueError):
        verified_pins(build, "QQB")
    for field, value in (("rows", 2), ("sha256", "0" * 64)):
        manifest = {**build.manifest, "pins": {**build.manifest["pins"], field: value}}
        with pytest.raises(ValueError):
            verify_build(replace(build, manifest=manifest))
    build.pins_path.write_bytes(b"truncated")
    with pytest.raises(ValueError):
        verify_build(build)


def test_verified_empty_snapshot_is_not_complete(tmp_path):
    fake_build(tmp_path, "QQB", "empty", pins=pd.DataFrame())
    with pytest.raises(ValueError):
        verify_build(resolve_ledger("QQB", "empty", environ={"GIGAMETER_LEDGER_DIR": str(tmp_path)}))
