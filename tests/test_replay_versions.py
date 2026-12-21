"""Replay script argument tests. Offline: temporary ledger roots, synthetic countries, injected environment."""

from pathlib import Path

import pandas as pd
import pytest
from ledger_fixtures import fake_build

from scripts import replay_versions as replay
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
    assert inputs.iso3 == COUNTRY_A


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


def test_an_archived_ledger_cannot_replay_without_verified_pins(tmp_path):
    archived = tmp_path / "archive" / "ledger.csv"
    with pytest.raises(ValueError, match="--build"):
        resolve_inputs(parse_args(["--ledger", str(archived)]), environ={})


@pytest.mark.parametrize("filename", ["ledger.parquet", "pins.parquet"])
def test_corrupt_build_is_rejected_before_replay(tmp_path, filename):
    environ = _ledger_root(tmp_path)
    path = tmp_path / COUNTRY_A / OLD_BUILD / filename
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError):
        resolve_inputs(parse_args(["--build", f"{COUNTRY_A}@{OLD_BUILD}"]), environ=environ)


def test_outputs_are_country_scoped_even_for_a_shared_explicit_root(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "REPO", tmp_path)
    private = tmp_path / "data/v04-experiments/V04_GATE/local/replay"
    for country in (COUNTRY_A, COUNTRY_B):
        args = parse_args(["--build", country])
        assert replay.output_dir(country, args.out) == private / country
        custom = private / "rerun"
        assert replay.output_dir(country, str(custom)) == custom / country
        assert replay.output_dir(country, str(custom / country)) == custom / country


def test_output_paths_cannot_escape_private_replay_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "REPO", tmp_path)
    private = tmp_path / "data/v04-experiments/V04_GATE/local/replay"
    private.mkdir(parents=True)
    (private / "link").symlink_to(tmp_path)
    for path in (tmp_path, private / "../../shareable", private / "link", Path("/tmp")):
        with pytest.raises(ValueError, match="private"):
            replay.output_dir(COUNTRY_A, str(path))
    (private / COUNTRY_A).symlink_to(tmp_path)
    with pytest.raises(ValueError, match="private"):
        replay.output_dir(COUNTRY_A, None)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--build", COUNTRY_A, "--ledger", "ledger.csv"],
        ["--build", "@" + NEW_BUILD],
        ["--build", COUNTRY_A + "@"],
        ["--build", "../QQA"],
        ["--build", "QQA@../QQB"],
        ["--build", "QQA@foo@bar"],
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


def test_device_matrix_joins_legacy_hardware_but_not_missing_ids_or_browsers():
    legacy = pd.DataFrame({"device_id": ["same", None], "mobility_class": ["BEFORE", "UNKNOWN"]})
    current = pd.DataFrame({
        "device_id": ["same", None, None, None],
        "evidence_device_key": ["hardware:same", "browser:same", "browser:other", "nullrow:1"],
        "mobility_class": ["AFTER", "STANDIN", "STANDIN", "UNKNOWN"],
    })
    stats = _stats("entity_pins")
    text = report(_audit(), _audit(), stats, stats, [], legacy, current)
    assert "| BEFORE | 1 | 0 |" in text
    assert "| (absent) | 0 | 2 |" in text
    assert "UNKNOWN" not in text
    assert "same" not in text


def test_duplicate_evidence_keys_never_multiply_transitions():
    repeated = pd.DataFrame({"device_id": ["same"] * 2, "mobility_class": ["BEFORE"] * 2})
    stats = _stats("entity_pins")
    with pytest.raises(pd.errors.MergeError):
        report(_audit(), _audit(), stats, stats, [], repeated, repeated)
