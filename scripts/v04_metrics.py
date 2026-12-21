"""Aggregate full-window support, hold queues and Tier 1 decision stability."""

import hashlib

import numpy as np
import pandas as pd

TIER1 = ("ALB", "FJI", "HND", "KAZ", "LKA", "MNG", "UZB", "ZAF")
_KEY = ["iso3", "school_id_giga", "window"]
_FLAG = "location_verification_flag"
_ACTION = "recommended_action"
_LEVEL = "location_confidence_level"
_DRAWS = 1_000


def _index(frame: pd.DataFrame) -> pd.DataFrame:
    if frame[_KEY].isna().any().any() or frame.duplicated(_KEY).any():
        raise ValueError("Missing or duplicate audit key")
    if not frame["window"].isin(["full", "early", "late"]).all():
        raise ValueError("Unexpected audit window")
    if not frame.iso3.str.fullmatch("[A-Z]{3}", na=False).all() or frame.iso3.eq("ALL").any():
        raise ValueError("Invalid country code")
    if not frame["window"].eq("full").any():
        raise ValueError("Missing full-window audit")
    return frame.set_index(_KEY).sort_index()


def _totals(columns: dict[str, pd.Series]) -> pd.DataFrame:
    counts = pd.DataFrame(columns).astype("int64")
    totals = counts.groupby(level="iso3", observed=True).sum()
    totals.loc["ALL"] = counts.sum()
    return totals.reset_index()


def _high(c0: pd.DataFrame, c4: pd.DataFrame) -> pd.DataFrame:
    before, after = c0[_LEVEL].eq("HIGH"), c4[_LEVEL].eq("HIGH")
    promoted = after & ~before
    facilities = pd.Series(True, index=c4.index)
    counts = {
        "facilities": facilities,
        "c0_high": before,
        "c4_high": after,
        "gross_promotions": promoted,
        "gross_losses": before & ~after,
        "net_high": after.astype(int) - before.astype(int),
    }
    # The consensus branch depends on dominant centroids, not all evidence IDs.
    multi = c4.contributing_centroids.ge(2) & c4.hardware_centroids.lt(2)
    for prefix, cohort in (("", facilities), ("high_", after), ("promoted_", promoted)):
        counts[prefix + "contributing_centroids"] = c4.contributing_centroids.where(cohort, 0)
        counts[prefix + "hardware_centroids"] = c4.hardware_centroids.where(cohort, 0)
        counts[prefix + "multi_without_two_hardware"] = multi & cohort
    return _totals(counts)


def _queues(c4: pd.DataFrame) -> pd.DataFrame:
    # Primary codes can mask either predicate. G2 is independent of the holds.
    d2 = c4.action_hold_reasons.map(lambda reasons: "STANDIN_ONLY_SUPPORT" in reasons)
    d3 = c4.action_hold_reasons.map(lambda reasons: "HARDWARE_GATE" in reasons)
    return _totals({
        "field_verify": c4[_ACTION].eq("FIELD_VERIFY"),
        "submit_correction": c4[_ACTION].eq("SUBMIT_CORRECTION"),
        "d2": d2,
        "d3": d3,
        "d2_and_d3": d2 & d3,
        "d2_only": d2 & ~d3,
        "d3_only": d3 & ~d2,
        "g2_priority": c4.g2_priority,
        "d2_g2_priority": d2 & c4.g2_priority,
    })


def _decisions(frame: pd.DataFrame, universe: pd.MultiIndex) -> tuple[pd.Series, pd.Series]:
    def window(name: str) -> pd.DataFrame:
        mask = frame.index.get_level_values("window") == name
        return frame.loc[mask, [_FLAG, _ACTION]].droplevel("window").reindex(universe)

    def decisive(rows: pd.DataFrame) -> pd.Series:
        return (
            rows.notna().all(axis=1)
            & rows[_FLAG].ne("INSUFFICIENT_DATA")
            & rows[_ACTION].ne("AWAIT_DATA")
        )

    early, late = window("early"), window("late")
    both = decisive(early) & decisive(late)
    stable = both & early.eq(late).all(axis=1)
    return both, stable


def _paired_counts(groups: list[np.ndarray], iso3: str, columns: pd.Index) -> pd.DataFrame:
    """Observed counts followed by E7 paired draws, shared across all endpoints."""
    counts = np.zeros((1 + _DRAWS if groups else 1, len(columns)), dtype=np.int64)
    for group in groups:
        counts[0] += group.sum(axis=0)

    tag = "t1_pool_diff" if iso3 == "ALL" else f"t1_diff|{iso3}"
    digest = hashlib.sha256(f"20261214|{tag}|C4_minus_C0".encode()).digest()
    rng = np.random.default_rng(int.from_bytes(digest[:8], "little"))
    for draw in counts[1:]:
        for position in rng.integers(0, len(groups), size=len(groups)):
            group = groups[position]
            pick = rng.integers(0, len(group), size=len(group))
            draw += group[pick].sum(axis=0)
    return pd.DataFrame(counts, columns=columns)


def _rate(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    return np.divide(num, den, out=np.full(den.shape, np.nan), where=den > 0)


def _stability(c0: pd.DataFrame, c4: pd.DataFrame, full: pd.MultiIndex) -> pd.DataFrame:
    universe = full[full.get_level_values("iso3").isin(TIER1)]
    d0, s0 = _decisions(c0, universe)
    d4, s4 = _decisions(c4, universe)
    common = d0 & d4
    indicators = pd.DataFrame({
        "population": 1, "d0": d0, "s0": s0, "d4": d4, "s4": s4,
        "common": common, "paired0": common & s0, "paired4": common & s4,
    }, index=universe)
    # Sorted countries and sorted facilities within each are part of the RNG protocol.
    groups = {
        code: data.to_numpy(dtype=np.int64)
        for code, data in indicators.groupby(level="iso3", sort=True, observed=True)
    }
    rows = []
    for iso3 in [*groups, "ALL"]:
        sample = list(groups.values()) if iso3 == "ALL" else [groups[iso3]]
        counts = _paired_counts(sample, iso3, indicators.columns)
        for metric, columns in (
            ("conditional", ["s0", "d0", "s4", "d4"]),
            ("paired_intersection", ["paired0", "common", "paired4", "common"]),
            ("fixed_yield", ["s0", "population", "s4", "population"]),
        ):
            n0, den0, n4, den4 = counts[columns].to_numpy().T
            r0, r4 = _rate(n0, den0), _rate(n4, den4)
            delta = (r4 - r0) * 100
            valid = delta[1:][np.isfinite(delta[1:])]
            lo, hi = np.quantile(valid, [0.025, 0.975]) if valid.size else (np.nan, np.nan)
            rows.append({
                "iso3": iso3, "metric": metric,
                "c0_stable": n0[0], "c0_den": den0[0], "c0_pct": 100 * r0[0],
                "c4_stable": n4[0], "c4_den": den4[0], "c4_pct": 100 * r4[0],
                "delta_pp": delta[0], "ci_lo_pp": lo, "ci_hi_pp": hi,
            })
    return pd.DataFrame(rows)


def summarize(c0: pd.DataFrame, c4: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Return country and ALL aggregates only.

    HIGH and queues describe the full audits. Stability uses the Tier 1 C0
    population, including missing windows in fixed yield. Intervals are 95%
    paired bootstrap percentiles of C4 minus C0 in percentage points.
    """
    base, final = _index(c0), _index(c4)
    full0, full4 = base.xs("full", level="window"), final.xs("full", level="window")
    if not full0.index.equals(full4.index):
        raise ValueError("Unmatched C0/C4 full-window facilities")
    return {
        "stability": _stability(base, final, full0.index),
        "high": _high(full0, full4),
        "queues": _queues(full4),
    }
