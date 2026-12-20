import pytest

from scripts.run_v04_gate import classify_rebuild, slices, require_private_root


@pytest.mark.parametrize("adverse", [("ssid",), ("hardware", "eligibility")])
def test_only_unheld_adverse_rebuild_fails(adverse):
    assert classify_rebuild("FIELD_VERIFY", adverse) == "expected_hold"
    assert classify_rebuild("SUBMIT_CORRECTION", adverse) == "failed_unheld"
    assert classify_rebuild("SUBMIT_CORRECTION", ()) == "pass"
    with pytest.raises(ValueError):
        classify_rebuild("AWAIT_DATA", adverse)


def test_gate_population_and_path_guard(tmp_path):
    assert len(set(slices())) == 49
    assert sum(w == "full" for _, w in slices()) == 33
    with pytest.raises(ValueError):
        require_private_root(tmp_path)
