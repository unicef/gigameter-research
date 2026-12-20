# Methodology Parameters

**v0.4 (Frozen on commit `e63517f`, config hash `8c3ac3bfb569`).** The previous frozen baseline is v0.3. The [Research Log](research-log.md) records the certified freeze gate results and earlier reference studies.

`MobilityAnalyzer`, `SpatialProfiler` and `FacilityValidator` share one immutable `SpatialConfig`. v0.4 stamps `methodology_version = "0.4"`, `config_hash` and `code_git_sha` together. The hash covers the canonical country tables and action thresholds; the SHA identifies the code that interprets them. Audit rows also record `country_iso3` and `effective_workdays` ([ADR 0022](/gigameter-research/adr/0022-provenance-and-freeze-gate/)).

**Reading the tables.** Value is the v0.4 default; Since is the version that introduced that value. `in use` does not imply validation. `calibrate` means the setting still needs evidence, including labelled outcomes for the score cut-offs and Track 2/3 rules.

## Sweep dispositions (D7)

Keep all 14 E3 defaults: eight were **not identifiable from the Track 1 endpoint** (a flat response over the tested range), two were **unexercised**, three remain **calibrate**, and `operational_hours` stays **in use** (`keep_base`). A flat Track 1 result does not rule out changes to mobility or attribution. E3 used a different BSSID scoring rule; its late-versus-full comparison is overlapping-sample agreement, not independent temporal validation. The 50/70 confidence cut-offs remain under calibration separately.

The config checks ordering constraints when it is created, for example `verified_max_m < mismatch_min_m`, `coherence_full_m < split_m`, and `device_min_samples >= 2`. `operational_hours` must be two integers in 0–23 with the start hour no later than the end hour. An overnight window is rejected. Both ends are inclusive integer local hours, and the end hour covers HH:00–HH:59.

## Evidence & Time Window

Derive dates and hours from the ledger's backend `created_timestamp`, parsed as `created_timestamp_utc`, and the facility's time zone. Never use the device clock or IP time zone. Monday is 0. Resolve `workdays_by_country` as an immutable tuple of `(ISO3, weekdays)` pairs, falling back to `workdays`. The UZB override describes observed operations, not a school calendar. Mobility still uses all hours and days.

| Parameter | Value | Since | Status | Used by |
| --- | --- | --- | --- | --- |
| `operational_hours` | `(8, 19)` — 08:00–19:59 local | 0.2 | in use (`keep_base`) | Anchor window (first row of each event) and row-level operational-hours counts |
| `workdays` | `(0, 1, 2, 3, 4)` — Mon–Fri | 0.3 | in use, calibrate | Default anchor window |
| `workdays_by_country` | `(("UZB", (0, 1, 2, 3, 4, 5)),)` | 0.4 | provisional (D6) | UZB Mon–Sat, empirically derived operational workdays |
| `burst_window_s` | 300 | 0.3 | not identifiable from the Track 1 endpoint | Fix events |
| `accuracy_floor_m` | 1.0 | 0.2 | not identifiable from the Track 1 endpoint | Centroid weights |
| `min_support_device_days` | 2 | 0.3 | not identifiable from the Track 1 endpoint | Supported facility clusters, registry name match, `INSUFFICIENT_DATA` |

## Hotspot & BSSID Mobility

| Parameter | Value | Since | Status | Used by |
| --- | --- | --- | --- | --- |
| `hotspot_ssid_pattern` | consumer hotspot regex | 0.2 | in use | `is_hotspot_ssid` |
| `bssid_mobility_accuracy_gate_m` | 200 | 0.3 | not identifiable from the Track 1 endpoint | `is_mobile_bssid` |
| `bssid_mobility_eps_m` | 250 | 0.3 | not identifiable from the Track 1 endpoint | `is_mobile_bssid` |
| `bssid_mobility_min_samples` | 2 | 0.3 | not identifiable from the Track 1 endpoint | `is_mobile_bssid` |
| `bssid_mobility_min_cluster_days` | 2 | 0.3 | not identifiable from the Track 1 endpoint | `is_mobile_bssid` |

## Device Mobility (Pillar 1)

| Parameter | Value | Since | Status | Used by |
| --- | --- | --- | --- | --- |
| `device_eps_m` | 150 | 0.2 | in use | Device DBSCAN |
| `device_min_samples` | 3 fix events | 0.3 | in use, calibrate | Device DBSCAN, `INSUFFICIENT_EVIDENCE` |
| `min_cluster_device_days` | 2 | 0.3 | in use, calibrate | Supported clusters, `INSUFFICIENT_EVIDENCE` |
| `max_noise_share` | 0.25 | 0.3 | unexercised | `STATIONARY` |
| `commuter_min_alternations` | 2 | 0.3 | unexercised | `COMMUTER` |
| `geofence_radius_m` | 200 | 0.2 | in use | Compliance audit after anchor selection |

## Facility Anchor (Pillar 2)

| Parameter | Value | Since | Status | Used by |
| --- | --- | --- | --- | --- |
| `anchor_eps_m` | 150 | 0.3 | not identifiable from the Track 1 endpoint | Facility DBSCAN |
| `govt_anchor_radius_m` | 2000 | 0.2 | in use | `GOVT_PROXIMITY_ANCHOR` |
| `strategies` | `GOVT_PROXIMITY_ANCHOR`, `TELEMETRY_DOMINANCE` | 0.3 | in use, calibrate | Agreement check |
| `name_match_generic_tokens` | per-language list | 0.3 | in use, calibrate | Registry name match |

## Raw Score (S\_raw)

Consensus and depth use evidence identities. A browser stand-in can contribute to either without counting as observed hardware. `HIGH` on a `standin` or `mixed` basis has not been validated against multi-browser inflation ([ADR 0021](/gigameter-research/adr/0021-evidence-identity-and-events/)).

| Parameter | Value | Since | Status |
| --- | --- | --- | --- |
| Weights (stability, consensus, bssid, depth, precision) | 30, 25, 20, 15, 10 | 0.2 | in use |
| Stability points (stationary, commuter, other) | 30, 20, 10 | 0.2 | in use; `INSUFFICIENT_EVIDENCE` counts as other |
| Consensus full / zero | &le; 30 m / &ge; 200 m; 12.5 for nonempty evidence with fewer than two contributing dominant centroids | 0.2 | in use |
| `bssid_full_days` | 3 days for full non-hotspot BSSID points | 0.2 | frozen v0.3 default retained; provisional (D9 S2), two-day alternative deferred to v0.5 |
| Depth full points | 10 evidence device-days | 0.3 | in use |
| Precision full / zero | &le; 10 m / &ge; 100 m | 0.2 | in use |

## Track 1: Location Truth

| Parameter | Value | Since | Status |
| --- | --- | --- | --- |
| `verified_max_m` | 200 | 0.2 | in use |
| `mismatch_min_m` | 500 | 0.2 | in use; also the Track 3 limit for the facility's own pin |
| Confidence `HIGH` (`confidence_high_min`) | S\_raw &ge; 70 | 0.3 | in use, calibrate |
| Confidence `MEDIUM` (`confidence_medium_min`) | 50 &le; S\_raw < 70 | 0.3 | in use, calibrate |
| Confidence `LOW` | S\_raw < 50 | 0.3 | in use, calibrate |

## Track 2: Hardware Integrity

| Parameter | Value | Since | Status |
| --- | --- | --- | --- |
| `coherence_full_m` | 1000 | 0.2 | in use |
| `split_m` | 2000 | 0.2 | in use |
| `coherence_floor` | 0.1 | 0.2 | in use |
| `hotspot_share_min` | 50% of non-carried fix events | 0.3 | in use (unit changed); also excludes hotspot clusters from anchor candidates |

## Track 3: Entity Attribution

| Parameter | Value | Since | Status |
| --- | --- | --- | --- |
| `other_entity_radius_m` | 200 | 0.3 | in use, calibrate even though it also gates corrections |

## Correction eligibility and review priority

| Parameter | Value | Since | Use |
| --- | --- | --- | --- |
| `pin_offset_hold_countries` | `("BWA", "KEN", "LKA")` | 0.4 | Frozen E2 advisory on every row in these countries; hold corrections, never shift pins or recompute the list per build |
| `min_correction_real_devices` | 2 | 0.4 | Distinct non-null hardware IDs actually observed in the score cluster, excluding stand-ins and inferred IDs |
| `g2_min_shared_days` | 2 | 0.4 | Two distinct stand-ins sharing at least this many facility-local dates in the score cluster can raise `g2_priority`, never authorize a correction |

Under [ADR 0020](/gigameter-research/adr/0020-correction-eligibility/), `SUBMIT_CORRECTION` requires a `HIGH` `GOVT_PIN_MISMATCH`, a verified build pin snapshot and no holds. Keep all applicable `action_hold_reasons` in priority order: `PINS_INCOMPLETE`, `COUNTRY_PIN_OFFSET`, `OTHER_ENTITY_NEARBY`, `STANDIN_ONLY_SUPPORT`, `HARDWARE_GATE`. The first is `action_hold_reason`, null when none apply. Only observed hardware can supply the matching SSID device-days for a proximity exemption, even if analytical Track 3 reports `CONSISTENT`. A hold means `FIELD_VERIFY` (not auto-actionable); neither priority nor a hold changes the analytical flags, score or confidence tier.
