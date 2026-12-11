"""Replay script argument tests. Offline: temporary ledger roots, synthetic countries, injected environment."""

import json
from pathlib import Path

import pandas as pd
import pytest

from scripts.replay_versions import parse_args, resolve_inputs
from src.utils.ledger_store import LedgerNotFoundError

COUNTRY_A = "QQA"
OLD_BUILD = "20261201T090000Z-abc1234"
NEW_BUILD = "20261210T171500Z-def5678"


def _fake_build(root: Path, iso3: str, build_id: str) -> Path:
    build_dir = root / iso3 / build_id
    build_dir.mkdir(parents=True)
    pd.DataFrame({"measurement_id": [1]}).to_parquet(build_dir / "ledger.parquet")
    pd.DataFrame({"school_id_giga": ["school-1"], "latitude": [10.0], "longitude": [20.0]}).to_parquet(
        build_dir / "pins.parquet"
    )
    (build_dir / "manifest.json").write_text(json.dumps({"build_id": build_id, "country_iso3": iso3}))
    return build_dir


def _ledger_root(tmp_path: Path) -> dict:
    _fake_build(tmp_path, COUNTRY_A, OLD_BUILD)
    _fake_build(tmp_path, COUNTRY_A, NEW_BUILD)
    (tmp_path / COUNTRY_A / "LATEST").write_text(NEW_BUILD + "\n")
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
