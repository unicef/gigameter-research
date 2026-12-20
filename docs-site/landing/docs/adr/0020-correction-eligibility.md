# 0020. Correction eligibility and overlapping holds

- Status: Proposed
- Date: 2026-12-20
- Deciders: Utku Can Ozturk

## Context

In v0.3 the action preceded attribution. A high-confidence discrepancy could trigger a correction even if another school was closer, or the comparison table omitted that school. [Evidence identity](0021-evidence-identity-and-events.md) also allows two browsers on a single computer to contribute to a score.

## Decision

Keep the three analytical tracks independent. For a `HIGH` `GOVT_PIN_MISMATCH`, compute all holds inside `FacilityValidator._recommended_action`. Return `SUBMIT_CORRECTION` only when no hold applies. Otherwise return `FIELD_VERIFY`: an abstention, **not auto-actionable**. Record `action_hold_reasons` in this order and the first as `action_hold_reason` (null if empty):

1. `PINS_INCOMPLETE`: the country snapshot is not verified. Record `entity_pins_source` (`entity_pins`, `delta` or `telemetry`) independently of `entity_pins_verified`. Resolve the exact [build](0017-ledger-build-pipeline.md); check country, build ID, SHA-256 of the actual Parquet bytes and nonzero row count against the manifest before preparing the table. A DataFrame alone, even a plausible one, is not proof. Never substitute live Delta in replay.
2. `COUNTRY_PIN_OFFSET`: apply the frozen BWA, KEN, LKA advisory as a conservative hold. Set `pin_offset_advisory` on **every** row in those countries. Never shift pins or recompute the list per build.
3. `OTHER_ENTITY_NEARBY`: test proximity even when a browser-supported name match made analytical attribution `CONSISTENT`. Allow the name exemption only with the required matching device-days from actual hardware observations. Keep `other_entity_radius_m` under calibration.
4. `STANDIN_ONLY_SUPPORT` (D2): counting evidence identities would meet the device gate, but observed hardware would not. This includes mixed support that depends on a stand-in.
5. `HARDWARE_GATE` (D3): fewer than `min_correction_real_devices` (two) distinct observed hardware IDs in the **score cluster**. Count D3 independently of D2 and the primary reason.

Preserve other action rules. Set `g2_priority` separately for stand-in candidates when two distinct stand-ins share at least two local observation dates in the score cluster. Priority cannot override a hold.

## Consequences

E2 indicates a **coherent shared discrepancy (cause undetermined)**. Elsewhere report “not detected”. LKA flags are sensitive to the shared discrepancy: about 212 m exceeds `verified_max_m` (200 m); a +50 m sensitivity check flipped 34.63% of rows. This does not establish a registry error.

The E7 reference projects 27 corrections across 33 countries: of 54 candidates, 15 were held only for proximity, six only for LKA and six for both. Do not add the 47 D2 cases to the earlier 232 UZB and 71 LKA D3 counts; the holds can overlap.

In the C4 rehearsal (`queues.csv`), all 44 D2 cases fell within the 647 D3 cases, and 25 of the 44 had `g2_priority`. The full-window actions included 27 `SUBMIT_CORRECTION` and 1,918 `FIELD_VERIFY`. The abstention count implies no promise of field capacity. Defer the provisional D8 deployment rule to v0.5 or later.

## Evidence

- `src/spatial_intelligence/facility_validator.py`: `_entity_attribution`, `_recommended_action`, `_score_cluster_id`.
- External, not in Git: E1 gate benchmark, E2 sensitivity analysis, E7 operational collisions and hardware shadow on the [pinned build](0022-provenance-and-freeze-gate.md). These are operational proxies.
