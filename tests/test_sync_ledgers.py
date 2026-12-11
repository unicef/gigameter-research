"""
Sync script tests. Offline: a temporary ledger root synced to a local folder,
synthetic countries, and an injected environment that never reads `.env`.
"""

import os
import subprocess
from pathlib import Path

import pytest
from ledger_fixtures import fake_build

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_ledgers.sh"
COUNTRY_A = "QQA"
COUNTRY_B = "QQB"
OLD_BUILD = "20261201T090000Z-abc1234"
NEW_BUILD = "20261210T171500Z-def5678"
PASS_2_HEADER = "Pass 2 of 2"


def _ledger_root(root: Path) -> None:
    """QQA with two builds, QQB with one, each with LATEST."""
    fake_build(root, COUNTRY_A, OLD_BUILD)
    fake_build(root, COUNTRY_A, NEW_BUILD)
    (root / COUNTRY_A / "LATEST").write_text(NEW_BUILD + "\n")
    fake_build(root, COUNTRY_B, OLD_BUILD)
    (root / COUNTRY_B / "LATEST").write_text(OLD_BUILD + "\n")


def _build_files(root: Path) -> set:
    """Every file inside a build folder, relative to `root`."""
    return {str(path.relative_to(root)) for path in root.glob("*/*/*") if path.is_file()}


def _latest_files(root: Path) -> set:
    return {str(path.relative_to(root)) for path in root.glob("*/LATEST")}


def _run(*args: str, **environ: str) -> subprocess.CompletedProcess:
    env = {"PATH": os.environ["PATH"], **environ}
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)


@pytest.fixture
def roots(tmp_path):
    source = tmp_path / "ledgers"
    _ledger_root(source)
    return source, tmp_path / "host"


def test_dry_run_lists_build_folders_in_pass_1_and_every_latest_only_in_pass_2(roots):
    source, dest = roots

    result = _run("--dry-run", GIGAMETER_LEDGER_DIR=str(source), GIGAMETER_SYNC_DEST=str(dest))

    assert result.returncode == 0, result.stderr
    pass_1, pass_2 = result.stdout.split(PASS_2_HEADER)
    pass_1_lines, pass_2_lines = set(pass_1.splitlines()), set(pass_2.splitlines())
    assert _build_files(source) <= pass_1_lines
    assert not any(line.endswith("LATEST") for line in pass_1_lines)
    assert _latest_files(source) == {line for line in pass_2_lines if line.endswith("LATEST")}
    assert not _build_files(source) & pass_2_lines
    assert not dest.exists()


@pytest.mark.parametrize("unset", ["GIGAMETER_SYNC_DEST", "GIGAMETER_LEDGER_DIR"])
def test_a_missing_variable_is_named_and_nothing_is_synced(roots, unset):
    source, dest = roots
    environ = {"GIGAMETER_LEDGER_DIR": str(source), "GIGAMETER_SYNC_DEST": str(dest)}
    del environ[unset]

    result = _run("--dry-run", **environ)

    assert result.returncode != 0
    assert unset in result.stderr
    assert "Pass 1" not in result.stdout
    assert not dest.exists()


def test_sync_copies_every_build_and_latest_and_leaves_staging_lock_and_strays_behind(roots):
    source, dest = roots
    expected = _build_files(source) | _latest_files(source)
    (source / ".build.lock").write_text("123 " + NEW_BUILD)
    (source / COUNTRY_A / f".{NEW_BUILD}.tmp").mkdir()
    (source / COUNTRY_A / f".{NEW_BUILD}.tmp" / "ledger.parquet").write_text("partial")
    (source / COUNTRY_A / "legacy.csv").write_text("legacy")
    (source / "archive" / "old").mkdir(parents=True)
    (source / "archive" / "old" / "legacy.csv").write_text("legacy")

    result = _run(GIGAMETER_LEDGER_DIR=str(source), GIGAMETER_SYNC_DEST=str(dest))

    assert result.returncode == 0, result.stderr
    copied = {str(path.relative_to(dest)) for path in dest.rglob("*") if path.is_file()}
    assert copied == expected
    assert (dest / COUNTRY_A / "LATEST").read_text() == NEW_BUILD + "\n"


def test_a_failed_first_pass_sends_no_latest(roots):
    source, dest = roots
    unreadable = source / COUNTRY_B / OLD_BUILD / "pins.parquet"
    unreadable.chmod(0)
    try:
        result = _run(GIGAMETER_LEDGER_DIR=str(source), GIGAMETER_SYNC_DEST=str(dest))
    finally:
        unreadable.chmod(0o644)

    assert result.returncode != 0
    assert PASS_2_HEADER not in result.stdout
    assert not list(dest.glob("*/LATEST"))
