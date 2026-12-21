"""Synthetic, offline checks at the validator/dashboard/replay boundaries."""

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd
import pytest
from ledger_fixtures import fake_build
from spatial_fixtures import example_a

from scripts import replay_versions as replay
from src.utils.ledger_store import resolve_ledger


BUILD = "20261210T171500Z-abc1234"


def test_dashboard_slices_before_identity_recovery_and_keeps_national_pins(tmp_path):
    pytest.importorskip("streamlit")
    from test_dashboard import _write_build
    from views.common import audit_key, audit_pool, build_audit

    examples = example_a().assign(browser_id="synthetic-browser")
    examples.loc[examples.local_date < date(2026, 8, 1), "device_id"] = None
    _write_build(tmp_path, examples=examples)
    build = resolve_ledger("QQA", BUILD, environ={"GIGAMETER_LEDGER_DIR": str(tmp_path)})
    july = (date(2026, 7, 1), date(2026, 7, 31), ("2.0.3",))
    overrides = (("min_support_device_days", 3),)
    assert audit_key(build, july, overrides) == ("QQA", BUILD, july, overrides)
    assert audit_pool(july) != audit_pool(None)
    for window, kind in [(None, "hardware:"), (july, "browser:")]:
        engine = build_audit(build, window, overrides)
        validator = engine["validator"]
        assert validator.config.min_support_device_days == 3
        assert len(validator.entity_pins) == 2
        audit = validator.run_national_facility_audit()
        assert audit["entity_pins_verified"].all()
        assert audit["country_iso3"].tolist() == ["QQA"]
        devices = validator.mobility_analyzer.generate_facility_mobility_report()
        assert len(devices) == 1
        assert devices["evidence_device_key"].iloc[0].startswith(kind)
        assert devices["device_id"].isna().all() == (window is not None)


def test_dashboard_never_falls_back_to_telemetry_for_a_damaged_snapshot(tmp_path):
    pytest.importorskip("streamlit")
    from test_dashboard import _write_build
    from views.common import build_audit

    _write_build(tmp_path, examples=example_a())
    build = resolve_ledger("QQA", BUILD, environ={"GIGAMETER_LEDGER_DIR": str(tmp_path)})
    build.pins_path.write_bytes(b"bad")
    with pytest.raises(ValueError, match="pins"):
        build_audit(build, None, ())


def test_worker_binds_exact_build_without_latest_and_keeps_private_keys_separate(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from test_dashboard import _browser_examples, _write_build

    _write_build(tmp_path, examples=_browser_examples())
    (tmp_path / "QQA/LATEST").unlink()
    inputs = replay.resolve_inputs(
        replay.parse_args(["--build", f"QQA@{BUILD}"]), environ={"GIGAMETER_LEDGER_DIR": str(tmp_path)}
    )
    monkeypatch.setattr(replay, "REPO", tmp_path)
    out = replay.output_dir("QQA", None)
    out.mkdir(parents=True)
    outside = tmp_path / "untouched"
    (out / "candidate_audit_devices.parquet").symlink_to(outside)
    replay.run_worker(tmp_path, inputs, out)
    assert not outside.exists()
    audit = pd.read_parquet(out / "candidate_audit.parquet")
    assert not {"device_id", "browser_id", "evidence_device_key"}.intersection(audit)
    assert audit["entity_pins_verified"].all()
    assert set(audit["methodology_version"]) == {"0.4"}
    assert set(audit["country_iso3"]) == {"QQA"}
    assert set(audit["entity_pins_source"]) == {"entity_pins"}
    for col in (
        "code_git_sha", "config_hash", "effective_workdays", "real_device_count", "evidence_device_count",
        "support_basis", "action_hold_reasons", "pin_offset_advisory", "g2_priority",
        "hardware_ssid_name_match", "contributing_centroids", "hardware_centroids",
    ):
        assert audit[col].notna().all()
    assert "action_hold_reason" in audit
    devices = pd.read_parquet(out / "candidate_audit_devices.parquet")
    assert devices["evidence_device_key"].str.startswith("browser:").sum() == 2
    assert "device_id" not in devices


def test_candidate_worker_rechecks_the_build_after_driver_verification(tmp_path, monkeypatch):
    path = fake_build(tmp_path, "QQA", BUILD)
    inputs = replay.resolve_inputs(
        replay.parse_args(["--build", f"QQA@{BUILD}"]), environ={"GIGAMETER_LEDGER_DIR": str(tmp_path)}
    )
    (path / "pins.parquet").write_bytes(b"bad")
    monkeypatch.setattr(replay, "REPO", tmp_path)
    out = replay.output_dir("QQA", None)
    with pytest.raises(ValueError):
        replay.run_worker(tmp_path, inputs, out)
    assert not out.exists()


def test_parallel_synthetic_replays_using_frozen_workers(tmp_path):
    """Exercise the actual tag when available, including its lack of ledger_store."""
    pytest.importorskip("streamlit")
    from test_dashboard import _browser_examples, _write_build

    git = ["git", "-C", str(replay.REPO)]
    tag = subprocess.run([*git, "rev-parse", "--verify", "--quiet", "v0.3.2^{commit}"], capture_output=True)
    if tag.returncode:
        pytest.skip("Frozen tag not available in this checkout")
    # An isolated script root keeps even the test's default output away from real replays.
    script_dir = tmp_path / "scripts"
    script_dir.mkdir()
    script = shutil.copy(replay.__file__, script_dir)
    (tmp_path / "src").symlink_to(replay.REPO / "src", target_is_directory=True)
    countries = ("QQA", "QQB")
    _write_build(tmp_path / "ledgers", examples=_browser_examples(), countries=countries)
    git_dir = subprocess.check_output([*git, "rev-parse", "--absolute-git-dir"], text=True).strip()
    env = dict(os.environ, GIT_DIR=git_dir, GIGAMETER_LEDGER_DIR="ledgers")

    def check(country):
        result = subprocess.run(
            [sys.executable, script, "--build", f"{country}@{BUILD}"], env=env,
            cwd=tmp_path, capture_output=True, text=True, check=True, timeout=120,
        )
        out = tmp_path / "data/v04-experiments/V04_GATE/local/replay" / country
        assert (out / "report.md").is_file()
        assert "synthetic-browser-" not in result.stdout + (out / "report.md").read_text()
        baseline = pd.read_parquet(out / "baseline_audit_devices.parquet")
        assert baseline["evidence_device_key"].str.startswith("hardware:").all()
        assert set(pd.read_parquet(out / "candidate_audit.parquet")["country_iso3"]) == {country}

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(check, countries))
