"""Synthetic checks of the aggregate-only C0/C4 gate metrics."""

import pandas as pd
import pytest

from scripts import v04_metrics as metrics


def _row(school, window="full", *, iso3="QQA", flag="GOVT_PIN_MISMATCH",
         action="FIELD_VERIFY", level="HIGH", centroids=1, hardware=1,
         real=1, evidence=1, reasons=(), priority=False):
    return {
        "iso3": iso3,
        "window": window,
        "school_id_giga": f"synthetic-{school}",
        "location_verification_flag": flag,
        "recommended_action": action,
        "location_confidence_level": level,
        "contributing_centroids": centroids,
        "hardware_centroids": hardware,
        "real_device_count": real,
        "evidence_device_count": evidence,
        "action_hold_reasons": list(reasons),
        "g2_priority": priority,
        "private_payload": "never-export",
    }


def _base(rows):
    return pd.DataFrame(rows)[[
        "iso3", "window", "school_id_giga", "location_verification_flag",
        "recommended_action", "location_confidence_level",
    ]]


def test_full_only_gross_changes_centroid_support_and_overlapping_queues():
    c0 = _base([_row(1, level="LOW"), _row(2), _row(1, iso3="QQB", level="MEDIUM"), _row(3)])
    c4 = pd.DataFrame([
        _row(1, centroids=3, hardware=1, evidence=3, priority=True,
             reasons=("COUNTRY_PIN_OFFSET", "STANDIN_ONLY_SUPPORT", "HARDWARE_GATE")),
        _row(2, reasons=("OTHER_ENTITY_NEARBY", "HARDWARE_GATE")),
        # Two observed hardware identities, but only one contributes a centroid.
        _row(1, iso3="QQB", centroids=2, hardware=1, evidence=3, real=2, action="SUBMIT_CORRECTION"),
        _row(3, level="MEDIUM", centroids=2, hardware=2, evidence=2, real=2),
        _row(1, "early", reasons=("HARDWARE_GATE",)),
    ])
    result = metrics.summarize(c0, c4.iloc[::-1])
    assert set(result) == {"high", "queues", "stability"}
    for table in result.values():
        assert not {"school_id_giga", "private_payload", "action_hold_reasons"} & set(table)
        assert set(table.select_dtypes(exclude="number")) <= {"iso3", "metric"}
        assert "never-export" not in table.to_csv(index=False)

    high = result["high"].set_index("iso3")
    pooled = high.loc["ALL"]
    assert (pooled.c0_high, pooled.c4_high) == (2, 3)
    assert (pooled.gross_promotions, pooled.gross_losses, pooled.net_high) == (2, 1, 1)
    assert (pooled.contributing_centroids, pooled.hardware_centroids) == (8, 5)
    assert (pooled.high_contributing_centroids, pooled.high_hardware_centroids) == (6, 3)
    assert pooled.high_multi_without_two_hardware == 2
    assert pooled.promoted_multi_without_two_hardware == 2
    assert high.loc["QQA", "net_high"] == 0

    queues = result["queues"].set_index("iso3")
    assert (queues.loc["ALL", ["field_verify", "submit_correction"]] == [3, 1]).all()
    assert queues.loc["QQA", ["d2", "d3", "d2_and_d3", "d3_only"]].tolist() == [1, 2, 1, 1]
    assert queues.loc["ALL", ["d2_and_d3", "g2_priority", "d2_g2_priority"]].tolist() == [1, 1, 1]
    assert queues.loc["QQB", "d3"] == 0


def test_stability_on_own_common_and_fixed_populations(monkeypatch):
    assert set(metrics.TIER1) == {"ALB", "FJI", "HND", "KAZ", "LKA", "MNG", "UZB", "ZAF"}
    monkeypatch.setattr(metrics, "TIER1", ("QQA",))
    common = [_row(i) for i in range(6)] + [_row(i, "early") for i in range(6)]
    common += [_row(0, "late"), _row(5, "late", action="AWAIT_DATA")]
    # This country has both windows but is outside the fixed Tier 1 universe.
    common += [_row(1, w, iso3="QQB") for w in ("full", "early", "late")]
    c0 = _base(common + [
        _row(1, "late"), _row(2, "late", flag="CAMPUS_DISPERSION"), _row(3, "late"),
    ])
    c4 = pd.DataFrame(common + [
        _row(1, "late", action="SUBMIT_CORRECTION"), _row(2, "late", flag="INSUFFICIENT_DATA"),
        _row(3, "late", action="AWAIT_DATA"), _row(4, "late"),
    ])
    pooled = metrics.summarize(c0, c4)["stability"].set_index(["iso3", "metric"]).loc["ALL"]
    counts = ["c0_stable", "c0_den", "c4_stable", "c4_den"]
    assert pooled.loc["conditional", counts].tolist() == [3, 4, 2, 3]
    assert pooled.loc["paired_intersection", counts].tolist() == [2, 2, 1, 2]
    assert pooled.loc["fixed_yield", counts].tolist() == [3, 6, 2, 6]
    assert pooled.loc["conditional", "delta_pp"] == pytest.approx(-100 / 12)
    assert pooled.loc["paired_intersection", "delta_pp"] == -50
    assert pooled.loc["fixed_yield", "c4_pct"] == pytest.approx(100 / 3)


def test_paired_country_then_facility_interval_and_school_sort_order(monkeypatch):
    monkeypatch.setattr(metrics, "TIER1", ("QQB", "QQA"))
    c0, c4 = [], []
    for country, changes in (("QQA", [1] * 5 + [-1] * 2 + [0] * 4), ("QQB", [1, -1, -1, 0, 0, 0, 0])):
        for i, change in enumerate(changes):
            for window in ("full", "early", "late"):
                for method, loses in ((c0, 1), (c4, -1)):
                    action = "SUBMIT_CORRECTION" if window == "late" and change == loses else "FIELD_VERIFY"
                    method.append(_row(f"{i:02}", window, iso3=country, action=action))
    table = metrics.summarize(_base(c0[::-1]), pd.DataFrame(c4))["stability"]
    pooled = table.set_index(["iso3", "metric"]).loc[("ALL", "fixed_yield")]
    assert (pooled.c0_den, pooled.c4_den) == (18, 18)
    assert pooled.delta_pp == pytest.approx(100 * 2 / 18)
    # E7's 1,000 paired draws, including independent samples for repeated countries.
    assert pooled.ci_lo_pp == pytest.approx(-100 * 5 / 14)
    assert pooled.ci_hi_pp == pytest.approx(50)


def test_zero_denominators_are_not_zero_stability(monkeypatch):
    monkeypatch.setattr(metrics, "TIER1", ("QQA",))
    rows = [_row(1)]
    pooled = metrics.summarize(_base(rows), pd.DataFrame(rows))["stability"]
    pooled = pooled.set_index(["iso3", "metric"]).loc["ALL"]
    assert pooled.loc["conditional", ["c0_pct", "c4_pct", "delta_pp", "ci_lo_pp", "ci_hi_pp"]].isna().all()
    assert pooled.loc["paired_intersection", "c0_den"] == 0
    assert pooled.loc["fixed_yield", "c4_pct"] == 0


def test_reject_duplicate_and_unmatched_full_audit_keys():
    c0 = _base([_row(1)])
    with pytest.raises(ValueError, match="duplicate"):
        metrics.summarize(c0, pd.DataFrame([_row(1), _row(1)]))
    with pytest.raises(ValueError, match="full"):
        metrics.summarize(c0, pd.DataFrame([_row(2)]))
