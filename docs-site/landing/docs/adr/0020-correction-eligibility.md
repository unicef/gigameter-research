# 0020. Correction eligibility and overlapping holds

- Status: Accepted
- Date: 2026-12-20
- Deciders: Utku Can Ozturk

## Context

In v0.3 the action preceded attribution. A high-confidence discrepancy could trigger a correction even if another school was closer, or the comparison table omitted that school. [Evidence identity](0021-evidence-identity-and-events.md) also allows two browsers on a single computer to contribute to a score.

## Decision

Keep the three analytical tracks independent. For a `HIGH` `GOVT_PIN_MISMATCH`, compute all holds inside `FacilityValidator._recommended_action`. Return `SUBMIT_CORRECTION` only when no hold applies. Otherwise return `FIELD_VERIFY`: an abstention, **not auto-actionable**. Record `action_hold_reasons` in this order and the first as `action_hold_reason` (null if empty):

1. `PINS_INCOMPLETE`: the country snapshot is not verified. Record `entity_pins_source` (`entity_pins`, `delta` or `telemetry`) independently of `entity_pins_verified`. Resolve the exact [build](0017-ledger-build-pipeline.md); check country, build ID, SHA-256 of the actual Parquet bytes and nonzero row count against the manifest before preparing the table. A DataFrame alone, even a plausible one, is not proof. Never substitute live Delta in replay.
2. `COUNTRY_PIN_OFFSET`: apply the frozen BWA, KEN, LKA advisory as a conservative hold. Set `pin_offset_advisory` on **every** row in those countries. Never shift pins or recompute the list per build.
3. `OTHER_ENTITY_NEARBY`: test proximity even when a browser-supported name match made analytical attribution `CONSISTENT`. Allow the name exemption only with the required matching device-days from actual hardware observations. Keep `other_entity_radius_m` under calibration.
4. `STANDIN_ONLY_SUPPORT`: counting evidence identities would meet the device gate, but observed hardware would not. This includes mixed support that depends on a stand-in.
5. `HARDWARE_GATE`: fewer than `min_correction_real_devices` (two) distinct observed hardware IDs in the **score cluster**. Evaluate this hardware gate from its own predicate, independently of the stand-in-only hold and of the primary reason.

Preserve other action rules. Set `g2_priority` separately for stand-in candidates when two distinct stand-ins share at least two local observation dates in the score cluster. This shared-dates rule failed its recall benchmark as a correction gate, so it only ranks review. Priority cannot override a hold.

## Consequences

The country-wide pin offset scan (experiment E2) indicates a **coherent shared discrepancy (cause undetermined)** in BWA, KEN and LKA. Elsewhere report “not detected”. LKA flags are sensitive to the shared discrepancy: about 212 m exceeds `verified_max_m` (200 m); a +50 m sensitivity check flipped 34.63% of rows. This does not establish a registry error.

The in-memory reference from the 33-country safety replay (experiment E7) projects 27 corrections across 33 countries: of 54 candidates, 15 were held only for proximity, six only for LKA and six for both. Do not add its 47 stand-in-only cases to the earlier hardware-gate counts (232 UZB and 71 LKA); the holds can overlap.

In the clean-tree v0.4 freeze gate run on commit `e63517f` (20 December 2026, `git_clean: true`, `config_hash` `8c3ac3bfb569`, `queues.csv`), all 44 stand-in-only cases fell within the 647 hardware-gate cases, and 25 of the 44 had `g2_priority`. The full-window actions included 27 `SUBMIT_CORRECTION` and 1,918 `FIELD_VERIFY`. The abstention count implies no promise of field capacity. Provisionally defer the `WRONG_FACILITY_DEPLOYMENT` rule to v0.5 or later.

## Evidence

- `src/spatial_intelligence/facility_validator.py`: `_entity_attribution`, `_recommended_action`, `_score_cluster_id`.
- External, not in Git, all on the [pinned build](0022-provenance-and-freeze-gate.md): the stand-in gate benchmark from the missing-`device_id` study (E1), the pin offset sensitivity analysis (E2), and the operational collisions and hardware-only shadow from the 33-country safety replay (E7). These are operational proxies.
