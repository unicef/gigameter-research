# 0021. Evidence identity and fix events

- Status: Accepted
- Date: 2026-12-20
- Deciders: Utku Can Ozturk

## Context

[ADR 0013](0013-canonical-frame-contract.md) keeps rows without hardware IDs. Ignoring their device histories misses carried fixes. Replacing the hardware column with a browser ID instead would change the meaning of [correction eligibility](0020-correction-eligibility.md).

## Decision

Keep `device_id` required, nullable and unchanged. Derive a separate `evidence_device_key` in [the loader](0005-canonical-frame-and-loader.md). Give hardware, browser fallback and isolated missing-identity observations disjoint namespaces. Handle an absent `browser_id` like an all-null column. Never count `nullrow:` sentinels as device-day support.

Resolve identities after slicing. Within one window and facility only, attach a browser-only row to a hardware identity when exactly one observed hardware ID maps to that browser. Leave ambiguous mappings separate (observed collision rate 0.34%). Do not copy the inferred ID into the raw column. Reset mappings, runs, mobility and anchors between early and late windows; use the [frozen cuts](0022-provenance-and-freeze-gate.md).

Order by identity and UTC creation time with deterministic observation tie-breaks, never arrival order. Change school: start an **event**, not a run. Preserve the original network and carried status across that boundary. Aggregate observed hardware, browser contribution and matching-network provenance explicitly; the first non-null value is not evidence of the origin of every observation in a burst.

Use evidence identities for mobility, device-days, clustering and consensus. Report score-cluster `evidence_device_count`, `real_device_count` and `support_basis` (`device_id`, `standin`, `mixed`, `none`). Keep facility `distinct_devices` hardware-only. Count observed hardware in the cluster, not recovered labels. Recovery cannot create a second hardware contributor.

## Consequences

`HIGH` on a stand-in or mixed basis has **not** been validated against multi-browser inflation. In the identity benchmark, a gate that counts each stand-in as a device classified 1.42% of single-device facilities as multi-device. Two browsers can double consensus from 12.5 to 25 and double-count device-days.

In the clean-tree v0.4 freeze gate run on commit `e63517f` (20 December 2026, `git_clean: true`, `config_hash` `8c3ac3bfb569`, `high.csv`), 233 of the 1,581 facilities promoted to `HIGH` relative to frozen v0.3 received multi-identity consensus without two genuine hardware contributors. Across all 4,521 `HIGH` facilities, 376 received consensus on that basis.

Criterion B(iii) of the missing-`device_id` study (experiment E1) remains **FAIL**. UZB explained 8 of 12 losses by newly detected carried fixes leading to insufficient data, below 80%. The decision to adopt stand-in evidence anyway rests on a **post-hoc spot check of four facilities** with late anchor changes. It does not change the original test.

For v0.5 preregister a separate broader endpoint before new observations: among facilities losing an exact baseline early/late flag match in each eligible country, require at least 80% attributable to either the original carried-fix pathway or an anchor change reproduced by toggling only stand-in evidence at fixed cuts and pins. Count overlaps once, report both components, mark empty denominators unevaluable and leave unexplained losses in the denominator. Do not rescore E1.

## Evidence

- `src/utils/data_loader.py`, `src/spatial_intelligence/fix_events.py`, `src/spatial_intelligence/facility_validator.py` (`_raw_score`).
- External, not in Git: the missing-`device_id` study's (E1) preregistration and null-cohort report; mixed hardware-and-browser pair diagnostics from the 33-country safety replay (E7). No operational proxy establishes physical location truth.
