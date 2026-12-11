"""Replay script argument tests. Offline: temporary ledger roots, synthetic countries, injected environment."""

from pathlib import Path

import pandas as pd
import pytest
from ledger_fixtures import fake_build

from scripts.replay_versions import parse_args, report, resolve_inputs
from src.utils.ledger_store import LedgerNotFoundError

COUNTRY_A = "QQA"
COUNTRY_B = "QQB"
OLD_BUILD = "20261201T090000Z-abc1234"
NEW_BUILD = "20261210T171500Z-def5678"


def _ledger_root(tmp_path: Path) -> dict:
    """QQA with an old build and a newer LATEST; QQB with LATEST at the old build_id."""
    fake_build(tmp_path, COUNTRY_A, OLD_BUILD)
    fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    (tmp_path / COUNTRY_A / "LATEST").write_text(NEW_BUILD + "\n")
    fake_build(tmp_path, COUNTRY_B, OLD_BUILD)
    (tmp_path / COUNTRY_B / "LATEST").write_text(OLD_BUILD + "\n")
    return {"GIGAMETER_LEDGER_DIR": str(tmp_path)}


def test_a_country_resolves_to_its_latest_build_ledger_and_pins(tmp_path):
    environ = _ledger_root(tmp_path)

    inputs = resolve_inputs(parse_args(["--build", COUNTRY_A]), environ=environ)

    build_dir = tmp_path / COUNTRY_A / NEW_BUILD
    assert inputs.ledger == build_dir / "ledger.parquet"
    assert inputs.pins == build_dir / "pins.parquet"
    assert inputs.build_id == NEW_BUILD


def test_a_build_id_resolves_to_that_exact_build_instead_of_latest(tmp_path):
    environ = _ledger_root(tmp_path)

    inputs = resolve_inputs(parse_args(["--build", f"{COUNTRY_A}@{OLD_BUILD}"]), environ=environ)

    build_dir = tmp_path / COUNTRY_A / OLD_BUILD
    assert inputs.ledger == build_dir / "ledger.parquet"
    assert inputs.pins == build_dir / "pins.parquet"
    assert inputs.build_id == OLD_BUILD


def test_a_relative_ledger_root_resolves_to_absolute_paths_for_workers_in_other_trees(tmp_path, monkeypatch):
    _ledger_root(tmp_path / "ledgers")
    monkeypatch.chdir(tmp_path)

    inputs = resolve_inputs(parse_args(["--build", COUNTRY_A]), environ={"GIGAMETER_LEDGER_DIR": "ledgers"})

    build_dir = tmp_path.resolve() / "ledgers" / COUNTRY_A / NEW_BUILD
    assert inputs.ledger == build_dir / "ledger.parquet"
    assert inputs.pins == build_dir / "pins.parquet"


def test_an_unknown_build_id_names_it_and_the_ledger_root(tmp_path):
    environ = _ledger_root(tmp_path)
    missing = "20261205T000000Z-0000000"

    with pytest.raises(LedgerNotFoundError, match=missing) as error:
        resolve_inputs(parse_args(["--build", f"{COUNTRY_A}@{missing}"]), environ=environ)

    assert "GIGAMETER_LEDGER_DIR" in str(error.value)
    assert str(tmp_path) in str(error.value)


def test_an_archived_ledger_file_replays_without_a_pins_snapshot_or_build_id(tmp_path):
    archived = tmp_path / "archive" / "ledger.csv"

    inputs = resolve_inputs(parse_args(["--ledger", str(archived)]), environ={})

    assert inputs.ledger == archived.resolve()
    assert inputs.pins is None
    assert inputs.build_id is None


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--build", COUNTRY_A, "--ledger", "ledger.csv"],
        ["--build", "@" + NEW_BUILD],
        ["--build", COUNTRY_A + "@"],
        ["--build", COUNTRY_A, "--country", COUNTRY_A],
    ],
)
def test_arguments_without_exactly_one_well_formed_source_are_rejected(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)


def test_the_default_baseline_is_the_frozen_v0_3_2_tag():
    assert parse_args(["--build", COUNTRY_A]).baseline_ref == "v0.3.2"


def _audit() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "school_id_giga": ["school-1", "school-2"],
            "location_verification_flag": ["VERIFIED", "GOVT_PIN_MISMATCH"],
            "govt_displacement_m": [10.0, 900.0],
            "location_confidence_level": ["HIGH", "LOW"],
            "recommended_action": ["NONE", "REVIEW"],
        }
    )


def _stats(pins_source: str) -> dict:
    return {
        "rows": 2,
        "facilities": 2,
        "devices": 1,
        "bssids": 1,
        "hotspot_rows": 0,
        "hotspot_bssids": 0,
        "device_classes": {"STATIONARY": 1},
        "pins_source": pins_source,
    }


def test_the_report_records_the_build_id():
    text = report(_audit(), _audit(), _stats("entity_pins"), _stats("entity_pins"), [], build_id=NEW_BUILD)

    assert f"Build: `{NEW_BUILD}`." in text


def test_the_report_of_an_archived_ledger_file_says_it_has_no_build():
    text = report(_audit(), _audit(), _stats("telemetry"), _stats("telemetry"), [])

    assert "Build: none" in text


def test_the_report_names_the_track_3_pins_of_both_versions():
    text = report(_audit(), _audit(), _stats("telemetry"), _stats("entity_pins"), [], build_id=NEW_BUILD)

    assert "Track 3 pins: baseline telemetry, candidate entity_pins." in text
