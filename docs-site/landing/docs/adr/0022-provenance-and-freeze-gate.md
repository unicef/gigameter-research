# 0022. Country settings, provenance and the v0.4 freeze gate

- Status: Accepted
- Date: 2026-12-20
- Deciders: Utku Can Ozturk

## Context

Two replays can share a settings hash yet differ in code, school-week assumptions, country pins or observation windows. v0.4 changes evidence coverage and adds action safeguards. Measure these effects separately.

## Decision

Version the method as `0.4`. Hash the canonical immutable tables in [SpatialConfig](0004-spatialconfig-single-source.md), including the provisional **empirically derived operational workdays** for UZB (Monday–Saturday; otherwise Monday–Friday), the frozen BWA/KEN/LKA advisory and the two-real-device minimum. Record `country_iso3` and `effective_workdays` alongside `config_hash`, `methodology_version` and `code_git_sha`. Keep `bssid_full_days = 3` provisionally; defer two days. Keep [ADR 0015](0015-test-timestamp-offline-synced-rows.md) Proposed: use UTC creation time and facility-local dates.

### Protocol fixed before replay

Use build `20261214T161056Z-775def5`, 914,206 rows. Check ledger and pin bytes, row counts, country and build against each manifest. Use 33 full windows plus independent early and late starts for ALB, FJI, HND, KAZ, LKA, MNG, UZB and ZAF. Freeze the UTC cut from the baseline set-up (experiment E0) at the first time covering 60% of baseline non-carried events; ties go early.

Require unique `(iso3, school_id_giga, window)` keys and compare both sides of the join. Match missing values only with missing values. Preserve ordered sequences; sort unordered collections retaining multiplicity. Compare run, event and cluster membership by observations, not arbitrary labels. Compare lossless analytical numbers exactly (absolute and relative tolerances zero), normalizing identity namespaces, not rounding away differences. Stop at the first failed stage.

1. Reproduce frozen v0.3 and the v0.4 candidate from the 33-country safety replay (experiment E7) using the frozen spatial source (`775def5`, baseline config hash `c4e92f6e477e`). Use the candidate's `action_hardware`, not the unguarded action.
2. Require exact equivalence after the [identity refactor](0021-evidence-identity-and-events.md), before event fixes, coalescing and additional holds.
3. Enable boundary, ordering and sentinel fixes alone, coalescing alone, then both. Trace each change from measurements and carried state through mobility, anchors, scores and actions. Require zero unexplained differences.
4. Apply [production holds](0020-correction-eligibility.md). Require unchanged analytics and independently check all predicates, their precedence and action transitions. Rebuild every pre-hold candidate without browser-only or unidentified rows. Check anchor support and movement (at most 50 m), mismatch, HIGH, real hardware count, newly nearby entities, necessary SSID corroboration and final eligibility. Classify by **production action before rebuilding**: adverse results already held to `FIELD_VERIFY` are expected holds. Only an unheld `SUBMIT_CORRECTION` failing the rebuild fails this counterfactual. Report both counts and reasons separately. Missing comparisons cannot pass.

Use the full frozen v0.3 Tier 1 population (4,743 facilities). A stable decision has the same flag and final action in both windows, excluding insufficient data and `AWAIT_DATA` in either. Report stability conditional on each method's decisive pairs, on the common intersection, and yield over the fixed population including missing observations. Count contributing dominant centroids, hardware contributors, unsupported multi-identity consensus, gross HIGH gains/losses and the intersecting stand-in-only and hardware-gate cohorts separately.

### Provenance and publication

Record build and country inputs (digests, counts, cuts and workdays), code SHA, tree cleanliness, source digest, config hash, Python and packages, protocol hash, reference code/artifact hashes and output digests in `run_manifest.json`. Hash the protocol before running. Dirty runs are rehearsals only. Require a clean tree and a separate [ADR 0003](0003-versioning-and-freeze.md) replay against `v0.3.2` before release.

For this gate allow the gitignored private `data/v04-experiments/V04_GATE/local/replay/` as an exception to ADR 0003's external location. Keep traces and identifiers under `local/`, never temporary system directories. Only allowlisted aggregates and a report go to `shareable/` under [ADR 0019](0019-data-handling-tiers.md).

## Consequences

In the E7 in-memory reference, conditional stability was 92.76% vs 92.80% for the v0.4 candidate vs frozen v0.3; fixed-population yield was 51.36% vs 50.24%, a difference of +1.12 pp [+0.07, +2.12] with a lower bound near zero.

With production holds applied, the clean-tree v0.4 freeze gate run on commit `e63517f` (20 December 2026, `git_clean: true`, `config_hash` `8c3ac3bfb569`, `protocol_sha256` `4f8ad1125df7570f919f8b38f6dfa9526e7d62d519b574711752ecb30b38a9dc`, `stability.csv`) measured 93.03% conditional stability and 92.94% stability on the paired intersection. Fixed-population yield increased by +1.24 pp [+0.22, +2.14] relative to frozen v0.3 (95% paired bootstrap interval). All four gate stages passed with zero unexplained differences and zero adverse hardware-only rebuilds, and all 5,344 full-window audit rows matched in a separate `v0.3.2` replay on `e63517f`. These remain operational proxies, not physical location truth.

## Evidence

- `scripts/replay_versions.py`, `src/utils/ledger_store.py`, `src/spatial_intelligence/config.py`.
- External, not in Git: E0 window definitions, the E7 reference and its hardware-only counterfactual artifacts. `_raw_score` rounds to tenths. The reported −0.05 precision change is the median of −0.2 and +0.1 among the two changed-score cases, not a single-facility delta or a median over all 54.
