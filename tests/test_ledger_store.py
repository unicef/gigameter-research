"""Ledger store tests. Offline: temporary ledger roots, synthetic countries, injected environment."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
from jsonschema import Draft202012Validator
from ledger_fixtures import coverage_row, ledger_row

from src.utils.ledger_build import GitState, build_ledgers
from src.utils.ledger_manifest import MANIFEST_SCHEMA
from src.utils.ledger_source import QueryStats, SourceResult
from src.utils.ledger_store import LedgerNotFoundError, ledger_root, list_countries, resolve_ledger

REPO_ROOT = Path(__file__).resolve().parents[1]
COVERAGE_SQL = REPO_ROOT / "sql" / "fetch_spatial_confidence_ledger_coverage.sql"
COUNTRY_A = "QQA"
COUNTRY_B = "QQB"
OLD_BUILD = "20261201T090000Z-abc1234"
NEW_BUILD = "20261210T171500Z-def5678"


def _fake_build(root: Path, iso3: str, build_id: str) -> Path:
    build_dir = root / iso3 / build_id
    build_dir.mkdir(parents=True)
    pd.DataFrame({"measurement_id": [1]}).to_parquet(build_dir / "ledger.parquet")
    pd.DataFrame({"school_id_giga": ["school-1"], "latitude": [10.0], "longitude": [20.0]}).to_parquet(
        build_dir / "pins.parquet"
    )
    manifest = {"build_id": build_id, "country_iso3": iso3}
    (build_dir / "manifest.json").write_text(json.dumps(manifest))
    return build_dir


def _fake_latest(root: Path, iso3: str, build_id: str) -> None:
    (root / iso3 / "LATEST").write_text(build_id + "\n")


def _environ(root: Path) -> dict:
    return {"GIGAMETER_LEDGER_DIR": str(root)}


def test_resolve_without_build_id_follows_latest(tmp_path):
    _fake_build(tmp_path, COUNTRY_A, OLD_BUILD)
    build_dir = _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    _fake_latest(tmp_path, COUNTRY_A, NEW_BUILD)

    build = resolve_ledger(COUNTRY_A, environ=_environ(tmp_path))

    assert build.iso3 == COUNTRY_A
    assert build.build_id == NEW_BUILD
    assert build.ledger_path == build_dir / "ledger.parquet"
    assert build.pins_path == build_dir / "pins.parquet"
    assert build.manifest_path == build_dir / "manifest.json"
    assert build.manifest == {"build_id": NEW_BUILD, "country_iso3": COUNTRY_A}


def test_resolve_with_build_id_returns_that_exact_build(tmp_path):
    old_dir = _fake_build(tmp_path, COUNTRY_A, OLD_BUILD)
    _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    _fake_latest(tmp_path, COUNTRY_A, NEW_BUILD)

    build = resolve_ledger(COUNTRY_A, OLD_BUILD, environ=_environ(tmp_path))

    assert build.build_id == OLD_BUILD
    assert build.ledger_path == old_dir / "ledger.parquet"
    assert build.manifest["build_id"] == OLD_BUILD


def test_a_newer_modification_time_never_overrides_latest(tmp_path):
    old_dir = _fake_build(tmp_path, COUNTRY_A, OLD_BUILD)
    new_dir = _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    (tmp_path / COUNTRY_A / "stray_ledger.parquet").write_bytes(b"")
    _fake_latest(tmp_path, COUNTRY_A, OLD_BUILD)
    os.utime(old_dir / "ledger.parquet", (1_000_000_000, 1_000_000_000))
    os.utime(old_dir, (1_000_000_000, 1_000_000_000))
    os.utime(new_dir / "ledger.parquet", (2_000_000_000, 2_000_000_000))

    build = resolve_ledger(COUNTRY_A, environ=_environ(tmp_path))

    assert build.build_id == OLD_BUILD
    assert build.ledger_path == old_dir / "ledger.parquet"


def test_resolves_what_the_ledger_build_writes(tmp_path):
    rows = pd.DataFrame(
        [
            ledger_row(1, COUNTRY_A, "school-a1", "2026-11-01T08:00"),
            ledger_row(2, COUNTRY_B, "school-b1", "2026-11-02T08:00"),
        ]
    )
    pins = {
        COUNTRY_A: pd.DataFrame({"school_id_giga": ["school-a1"], "latitude": [10.0], "longitude": [20.0]}),
        COUNTRY_B: pd.DataFrame({"school_id_giga": ["school-b1"], "latitude": [11.0], "longitude": [21.0]}),
    }

    coverage = pd.DataFrame(
        [coverage_row(COUNTRY_A, "2026-11", 1, 1, 1, 1), coverage_row(COUNTRY_B, "2026-11", 1, 1, 1, 1)]
    )

    class Source:
        kind = "fake"

        def fetch(self, sql, params, *, build_id):
            frame = coverage if sql == COVERAGE_SQL.read_text() else rows
            return SourceResult(frame=frame.copy(), stats=QueryStats("query-1", 1.0, 0.5))

    class Delta:
        def table_version(self, iso3):
            return 7

        def load_table(self, iso3):
            return pins[iso3].copy()

    summary = build_ledgers(
        source=Source(),
        delta_store=Delta(),
        ledger_root=tmp_path,
        clock=lambda: datetime(2026, 12, 10, 17, 15, tzinfo=timezone.utc),
        git=GitState(commit="def5678" + "0" * 33, short_sha="def5678"),
    )

    assert list_countries(environ=_environ(tmp_path)) == [COUNTRY_A, COUNTRY_B]
    build = resolve_ledger(COUNTRY_A, environ=_environ(tmp_path))
    assert build.build_id == summary.build_id == NEW_BUILD
    assert build.ledger_path == summary.built[COUNTRY_A] / "ledger.parquet"
    assert build.manifest["country_iso3"] == COUNTRY_A
    Draft202012Validator(MANIFEST_SCHEMA).validate(build.manifest)
    assert pd.read_parquet(build.pins_path)["school_id_giga"].tolist() == ["school-a1"]


def test_list_countries_returns_only_folders_with_a_valid_latest(tmp_path):
    for iso3 in (COUNTRY_B, COUNTRY_A):
        _fake_build(tmp_path, iso3, NEW_BUILD)
        _fake_latest(tmp_path, iso3, NEW_BUILD)
    _fake_build(tmp_path, "QQC", NEW_BUILD)
    _fake_build(tmp_path, "QQD", OLD_BUILD)
    _fake_latest(tmp_path, "QQD", NEW_BUILD)
    (tmp_path / "QQE").mkdir()
    (tmp_path / "QQE" / "QQE_spatial_confidence_ledger.csv").write_text("measurement_id\n1\n")
    (tmp_path / ".build.lock").write_text("123 " + NEW_BUILD + "\n")

    assert list_countries(environ=_environ(tmp_path)) == [COUNTRY_A, COUNTRY_B]


def test_a_staging_folder_left_by_a_killed_build_never_resolves(tmp_path):
    staging = "." + NEW_BUILD + ".tmp"
    _fake_build(tmp_path, COUNTRY_A, staging)
    _fake_build(tmp_path, COUNTRY_B, OLD_BUILD)
    _fake_build(tmp_path, COUNTRY_B, staging)
    _fake_latest(tmp_path, COUNTRY_B, staging)

    with pytest.raises(LedgerNotFoundError, match=staging):
        resolve_ledger(COUNTRY_A, staging, environ=_environ(tmp_path))
    with pytest.raises(LedgerNotFoundError, match=staging):
        resolve_ledger(COUNTRY_B, environ=_environ(tmp_path))
    with pytest.raises(LedgerNotFoundError, match="No ledgers"):
        list_countries(environ=_environ(tmp_path))


def _assert_names_variable_and_root(error: pytest.ExceptionInfo, root: Path) -> None:
    message = str(error.value)
    assert "GIGAMETER_LEDGER_DIR" in message
    assert str(root) in message


def test_resolve_without_latest_raises_a_clear_error(tmp_path):
    _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)

    with pytest.raises(LedgerNotFoundError, match="LATEST") as error:
        resolve_ledger(COUNTRY_A, environ=_environ(tmp_path))

    _assert_names_variable_and_root(error, tmp_path)


def test_resolve_with_latest_pointing_at_a_missing_build_raises_a_clear_error(tmp_path):
    _fake_build(tmp_path, COUNTRY_A, OLD_BUILD)
    _fake_latest(tmp_path, COUNTRY_A, NEW_BUILD)

    with pytest.raises(LedgerNotFoundError, match=NEW_BUILD) as error:
        resolve_ledger(COUNTRY_A, environ=_environ(tmp_path))

    _assert_names_variable_and_root(error, tmp_path)


def test_resolve_with_an_unknown_build_id_raises_a_clear_error(tmp_path):
    _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    _fake_latest(tmp_path, COUNTRY_A, NEW_BUILD)

    with pytest.raises(LedgerNotFoundError, match=OLD_BUILD) as error:
        resolve_ledger(COUNTRY_A, OLD_BUILD, environ=_environ(tmp_path))

    _assert_names_variable_and_root(error, tmp_path)


def test_resolve_an_unknown_country_raises_a_clear_error(tmp_path):
    _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    _fake_latest(tmp_path, COUNTRY_A, NEW_BUILD)

    with pytest.raises(LedgerNotFoundError, match=COUNTRY_B) as error:
        resolve_ledger(COUNTRY_B, environ=_environ(tmp_path))

    _assert_names_variable_and_root(error, tmp_path)


def test_an_empty_root_raises_a_clear_error(tmp_path):
    with pytest.raises(LedgerNotFoundError, match="No ledgers") as error:
        list_countries(environ=_environ(tmp_path))
    _assert_names_variable_and_root(error, tmp_path)

    with pytest.raises(LedgerNotFoundError, match=COUNTRY_A) as error:
        resolve_ledger(COUNTRY_A, environ=_environ(tmp_path))
    _assert_names_variable_and_root(error, tmp_path)


def test_a_missing_root_raises_no_ledgers(tmp_path):
    root = tmp_path / "absent"

    with pytest.raises(LedgerNotFoundError, match="No ledgers") as error:
        list_countries(environ=_environ(root))
    _assert_names_variable_and_root(error, root)

    with pytest.raises(LedgerNotFoundError, match="No ledgers") as error:
        resolve_ledger(COUNTRY_A, environ=_environ(root))
    _assert_names_variable_and_root(error, root)


@pytest.mark.parametrize("environ", [{}, {"GIGAMETER_LEDGER_DIR": ""}])
def test_unset_variable_falls_back_to_the_repository_data_folder_from_any_directory(
    tmp_path, monkeypatch, environ
):
    roots = []
    for cwd in (tmp_path, REPO_ROOT / "tests"):
        monkeypatch.chdir(cwd)
        roots.append(ledger_root(environ=environ))

    assert roots == [REPO_ROOT / "data" / "spatial_confidence_ledger"] * 2
