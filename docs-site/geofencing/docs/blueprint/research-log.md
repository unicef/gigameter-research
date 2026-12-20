# Research Log

This page distinguishes proposed changes from frozen results. See the [Blueprint](technical_blueprint.md) for the method and [Parameters](parameters.md) for its settings. Replay measures operational proxies such as coverage and stability. It cannot establish where a facility is physically located.

## v0.4 — Proposed candidate C4

**20 December 2026.** C4 extends evidence coverage to rows without `device_id` and adds holds on automatic corrections. A browser can contribute to an anchor or score but cannot establish a second hardware device. The candidate has not passed a release freeze.

### E7 reference evidence

These are **in-memory reference results**, not results from the proposed implementation. E7 used build `20261214T161056Z-775def5` (33 countries, 914,206 rows) and compared C4's hardware-gated action (`action_hardware`) with frozen v0.3 (C0, baseline config hash `c4e92f6e477e`). The proposed holds below are a projection from those candidates.

*   **Tier 1 stability and coverage.** Across ALB, FJI, HND, KAZ, LKA, MNG, UZB and ZAF, conditional early/late stability was **92.76% for C4 vs 92.80% for C0**, each on its own eligible population. Fixed-population stable-decision yield was **51.36% vs 50.24%**, a difference of **+1.12 pp [+0.07, +2.12]**. The denominator includes all 4,743 facilities. Only matching flags and actions in both windows count as stable, excluding `INSUFFICIENT_DATA` or `AWAIT_DATA` in either window. The interval's lower bound is near zero. More facilities received stable decisions; conditional stability did not improve.
*   **Corrections and abstentions (S3).** Across all 33 countries, 54 candidates passed the hardware rule. Of these, 15 had only a nearby entity, six only the LKA advisory, and six both. Holding these 27 distinct cases leaves **27 `SUBMIT_CORRECTION`** recommendations and 1,918 `FIELD_VERIFY` cases. `FIELD_VERIFY` means **not auto-actionable**: it is an abstention, not a promise of field capacity.
*   **Hardware-only check (S1).** No failures among the 54 candidates under the original check. Two precision components changed, by −0.2 and +0.1. Their median was −0.05, not a per-facility delta or a maximum: `_raw_score()` rounds each component to tenths. All 54 already had at least two observed devices, so this check says nothing about browser inflation in the wider `HIGH` population.
*   **Confidence.** The reference change of +1,581 `HIGH` facilities is net, not gross promotions. The candidate replay must separate gains and losses, count contributing dominant centroids and the subset backed by hardware, and report multi-identity consensus without two hardware contributors.

### Evidence and event boundaries (D1, D4, D9 S4)

[ADR 0021](/gigameter-research/adr/0021-evidence-identity-and-events/) keeps `device_id` nullable and unchanged. A typed `evidence_device_key` uses hardware first, then a browser if available. An absent browser column is allowed. With neither identity, `nullrow:` isolates observations without adding device-days. Within one facility and window, attach a browser to hardware only if the mapping is unique (observed collision rate 0.34%). Recovery never supplies another observed device. A school change starts a new event, not a new run: carried-fix detection continues across schools. Break timestamp ties by stable observation content and preserve observed and recovered contributions separately within mixed events.

**E1 criterion B(iii): FAIL.** In UZB, newly detected carried fixes leading to `INSUFFICIENT_DATA` explained 8 of 12 lost flag matches, below the required 80%. The D1 override rests on a **post-hoc spot check of four facilities** with anchor changes. Do not rescore E1. For v0.5, preregister a broader criterion per eligible country: at least 80% of lost matches must follow that original pathway or an anchor change reproducible by toggling stand-in evidence alone at fixed cuts and pins. Count overlapping explanations once, retain unexplained losses and treat an empty denominator as unevaluable. Defer the hotspot-share anchor-selection finding.

G1 found 1.42% false multi-device classifications. Two browsers on one device can double consensus from 12.5 to 25 and duplicate device-days. `HIGH` on `standin` or `mixed` support **has not been validated against multi-browser inflation**. Report `support_basis` (`device_id`, `standin`, `mixed`, `none`) with score-cluster `real_device_count` and `evidence_device_count`. Facility `distinct_devices` remains hardware-only.

### Correction safeguards (D2, D3, D5, D8, D9 S3)

[ADR 0020](/gigameter-research/adr/0020-correction-eligibility/) evaluates every applicable hold for a `HIGH` `GOVT_PIN_MISMATCH` in `FacilityValidator._recommended_action`. The first ordered `action_hold_reasons` entry is `action_hold_reason`. Holds affect the action only, never analytical flags, scores or tiers.

1. `PINS_INCOMPLETE`: `entity_pins_source` is not verification. Require the exact, nonempty snapshot with country, build ID, SHA-256 of the loaded bytes and row count checked against the manifest. An arbitrary frame cannot set `entity_pins_verified`; replay cannot substitute live Delta.
2. `COUNTRY_PIN_OFFSET`: E2 detected a **coherent shared discrepancy (cause undetermined)** in BWA, KEN and LKA. Set `pin_offset_advisory` on every row there from the frozen table; never shift pins. Elsewhere report “not detected”. LKA flags are sensitive to the shared discrepancy: about 212 m exceeds `verified_max_m` (200 m), and a +50 m sensitivity check flipped 34.63% of rows. E2 criterion B remains falsified; the advisory is a conservative hold, not a diagnosis.
3. `OTHER_ENTITY_NEARBY`: only actual hardware observations can support the matching-SSID exemption. A browser-only match may yield analytical Track 3 `CONSISTENT` even with another pin 11.1 m away; it cannot lift the correction hold.
4. `STANDIN_ONLY_SUPPORT` (D2): a mismatch qualifies by evidence identities but not by hardware, including mixed cases dependent on stand-ins. E7 counted 47. Separately, `g2_priority` marks two stand-ins sharing at least two facility-local dates in the score cluster. Priority never lifts a hold.
5. `HARDWARE_GATE` (D3): fewer than two distinct hardware IDs actually observed in the score cluster. The earlier gate-bound cohort (232 UZB and 71 LKA) stays at `FIELD_VERIFY`. Recompute the D2/D3 intersection from both predicates, not the primary reason. Do not add the cohorts or assume an in-app trial.

**D8 (provisional):** Defer `WRONG_FACILITY_DEPLOYMENT` to v0.5 or later. Proximity warrants review; it does not establish a wrong deployment.

### Calendar and calibration (D6, D7, D9 S2)

*   **D6 (provisional):** UZB Mon–Sat are empirically derived operational workdays, not a term calendar. Retain Mon–Fri elsewhere. Parse the ledger's `created_timestamp` as UTC and convert it to facility-local time. C10 (`ndt_start_time` coalescing) is excluded; [ADR 0015](/gigameter-research/adr/0015-test-timestamp-offline-synced-rows/) remains Proposed. Defer E4 stage 2 and E5 to v0.5 or later.
*   **D7:** Keep all 14 [swept defaults](parameters.md#sweep-dispositions-d7). Eight are not identifiable from the Track 1 endpoint, two were unexercised, and `other_entity_radius_m`, `device_min_samples` and `min_cluster_device_days` retain `calibrate`. Keep `operational_hours` in use at 08:00–19:59 local (E3 `keep_base`). The 50/70 cut-offs also need calibration. E3 used a one-day BSSID rule, not C4. Late-versus-full agreement uses overlapping samples, not independent temporal validation.
*   **D9 S2 (provisional):** Keep `bssid_full_days = 3`, the frozen v0.3 default. Defer the two-day alternative to v0.5.

### Audit and freeze requirements (D10–D11)

[ADR 0022](/gigameter-research/adr/0022-provenance-and-freeze-gate/) pairs `methodology_version = "0.4"` with `code_git_sha` and `config_hash`. Hash immutable `workdays_by_country`, `pin_offset_hold_countries`, `min_correction_real_devices` and `g2_min_shared_days` with the other settings. Record `country_iso3` and `effective_workdays` on the audit.

Run 33 full slices plus early and late for each of eight Tier 1 countries. Keep E0's UTC cut at 60% of non-carried events, with ties early. Start each window cold: no shared mappings, carried state, mobility or anchors. Require four sequential checks:

1. Reproduce frozen E7 C0 and C4.
2. Require exact analytical equivalence after the identity refactor alone.
3. Explain every change from event fixes and local identity recovery, separately and together.
4. Verify each overlapping hold and unchanged analytical outputs. Rebuild every pre-hold candidate using hardware only. Report lost corroboration or eligibility for already held cases as expected holds. Any unheld correction failing the rebuild fails this check.

Recompute conditional stability, paired-intersection stability and fixed-population yield on final actions. Run ordinary replay against v0.3.2 separately. Record build, input and output digests, settings, source and tree state, environment, protocol and reference hashes in the run manifest. An uncommitted run is a rehearsal; freeze certification requires a clean-tree rerun.

### C4 implementation rehearsal — 20 December 2026

The four stages passed on the pinned build above with config hash `8c3ac3bfb569`. This was an **uncommitted rehearsal**, not a freeze. All 5,344 full-window audit rows agreed with the candidate in the separate v0.3.2 replay on flags, scores, tiers, attribution, actions and primary holds.

*   **Reference and identity:** All 49 slices reproduced the reference; the identity-only comparison found zero analytical differences.
*   **Event fixes:** Splitting a cross-school event in Kenya changed one trajectory from `STATIONARY` to `HIGH_MOBILITY`, three facility scores and two tiers (medium to low), but no flags or actions. There were no additional changes from timestamp ties or missing-identity exclusion.
*   **Coalescing:** In full windows, 753 measurements changed evidence key, 47 changed carried status and 44 facilities changed audit fields. Fourteen scores changed. One South African trajectory became `COMMUTER` rather than `STATIONARY`, taking one facility from `HIGH` to `MEDIUM`. Full-window flags and actions did not change. In early/late slices, seven/eleven scores changed. One late LKA mismatch became `INSUFFICIENT_DATA`, moving from `FIELD_VERIFY` to `AWAIT_DATA`. Combining the fixes produced no additional interaction or unexplained changes.
*   **Holds:** No analytical fields changed. The 15 proximity-only, six country-only and six joint holds left 27 corrections and 1,918 abstentions. Of 54 full, 43 early and 37 late pre-hold candidates, none had an adverse hardware-only rebuild: zero expected adverse holds and zero failed unheld corrections. These counts are window observations, not distinct facilities across windows.
*   **Support:** Full-window `HIGH` rose from 2,941 to 4,521: 1,581 promotions and one loss, net +1,580. Of 6,180 contributing dominant centroids, 3,949 were hardware-backed. Among `HIGH` facilities the counts were 5,637 and 3,530. Multi-identity consensus lacked two hardware-backed contributors at 378 facilities, including 376 `HIGH`.
*   **Queues:** All 44 final D2 cases were among 647 D3 cases across 33 countries; 25 met G2 priority. Coalescing left one observed identity in each of three former D2 cases (ALB, BIH, UZB); all remained held. All original 232 UZB and 71 LKA cases remained at `FIELD_VERIFY`. Final D3 counts were 234 UZB and 71 LKA, with 36 and four D2 overlaps respectively.

Final-action stability, C4 vs C0, with paired 95% bootstrap intervals for the difference:

*   Conditional: 2,442/2,625 (93.03%) vs 2,383/2,568 (92.80%); +0.23 pp [−0.29, +0.63].
*   Common intersection: 2,369/2,549 (92.94%) vs 2,367/2,549 (92.86%); +0.08 pp [−0.38, +0.46].
*   Fixed-population stable-decision yield: 2,442/4,743 (51.49%) vs 2,383/4,743 (50.24%); +1.24 pp [+0.22, +2.14].

The event and coalescing changes left 2,436 stable decisions. The holds added six stable decisions because the same abstention in both windows counts as agreement. The conditional and intersection intervals include zero. These are agreement and coverage measures, not independent validation of the recommendations.

## v0.3

**Historical, frozen.** The [validation results](#validation) and [Worked Examples](../spatial/examples.md) below describe v0.2/v0.3 rules and inputs, before v0.4 evidence identities and holds. Do not use their action counts as C4 results.

### Findings That Motivated v0.3

Replaying v0.2 on one country ledger (summer 2026, about 9,200 rows from 245 devices) showed:

*   **Repeated coordinates are the norm.** 72% of rows carry exactly the same `(lat, lon, accuracy)` as the previous row from the same device. The median gap between such repeats is about 4 hours 40 minutes, and 19% repeat after more than a day.
*   **Coordinates can be carried across networks.** 66% of changes in associated BSSID keep the previous row's exact coordinates. In one case a home network carried the school's coordinates from about 12 hours earlier, 3 km away.
*   **Cluster labels were treated as meaningful.** DBSCAN cluster `0` (the first cluster in time) was used as the primary cluster.
*   **Rows without a BSSID were averaged across locations.** When that group had the most scans, every row for the facility was averaged, placing the facility between real locations.
*   **The Track 1 cascade had a gap.** Any score from 50 to below 70 produced `MINOR_DISCREPANCY`, including offsets of 15–38 km.
*   **Mobility depended on the facility centroid.** A wrong centroid made every device fail the geofence and fall into `HIGH_MOBILITY`.

### Method Changes

| Change | Reason |
| --- | --- |
| Fix events replace rows as the evidence unit | Repeated and carried coordinates inflated density and made fixed routers look mobile |
| Device mobility runs before facility selection and does not use the facility centroid | A wrong centroid misclassified every device; it also made `STATIONARY_FIRST` impossible |
| `INSUFFICIENT_EVIDENCE` device class for devices with fewer than `device_min_samples` fix events or fix events on a single day | The first replay of the new rules put 44 devices in `HIGH_MOBILITY`, against 20 in v0.2. 35 of them had one day with one or two fix events and no movement at all. They could not form a supported cluster, so they fell through to the "no supported cluster" rule. The class scores like `HIGH_MOBILITY`, so no facility output changed |
| Facility anchor is one observation cluster; no averaging across clusters | Averages across locations produced points where no device had been |
| Two strategies always run, with agreement and a registry-name tie-break | Strategy fallback was silent and the reported strategy was the requested one |
| A cluster name-matches only when the facility's SSID is seen there on at least `min_support_device_days` device-days | In the commuter example a single non-carried reading of the school SSID sat in the home cluster, so both candidates matched and the tie-break could not decide |
| Track 1 flag is set by distance; confidence is a separate tier with a recommended action | Low and medium scores hid large offsets |
| Track 2 split measured between supported clusters | Stray readings and the no-BSSID group produced false splits |
| Track 3 (entity attribution) added | No way to tell a wrong pin from telemetry recorded somewhere else |
| All settings in one versioned config | Constants were duplicated, and some existed only in the docs |

### Retired

| Item | Replacement |
| --- | --- |
| `MINOR_DISCREPANCY` flag | Distance band plus `location_confidence_level` |
| Geofence compliance &ge; 90% for `STATIONARY` | One supported cluster with noise share &le; `max_noise_share` |
| BSSID daily-mean drift > 1000 m | DBSCAN-based `is_mobile_bssid` test |
| BSSID merge at 200 m (documented, never implemented) | `anchor_eps_m` |
| Single strategy selection | Strategy pair with agreement |

### Parameter Changes

| Parameter | v0.2 | v0.3 |
| --- | --- | --- |
| `device_min_samples` | 3 rows | 3 fix events |
| `min_support_device_days` (`INSUFFICIENT_DATA`) | 5 rows | 2 device-days |
| `stationary_min_compliance_pct` | 90 | removed |
| `bssid_drift_m` | 1000 (daily means) | removed |
| `workdays` | not applied | Mon–Fri |
| Track 1 confidence gates | 70 (verified, mismatch), 60 (campus), 50 (unstable) | tiers at 70 and 50, independent of distance |
| `hotspot_share_min` | 50% of rows | 50% of non-carried fix events |

### Code Defects Found in v0.2

All fixed in v0.3:

*   `TelemetryLoader` lost `tz_name` under pandas 3, because `groupby(...).apply` no longer returns the grouping column. The time zone is now mapped per facility.
*   The SQL app-version filter compared strings, so `2.0.10` sorted below `2.0.2`. Versions are now compared as integer arrays.
*   `resolution_strategy_used` reported the requested strategy even after a fallback. It is replaced by `anchor_resolved_by` and `strategy_fallback_reason`.
*   The operational-hours filter was applied to the score but not to the centroid. The anchor window now applies operational hours and workdays to the centroid and the score. Mobility uses all hours on purpose (Blueprint Section 4.1).

### Operational-hours wiring

`operational_hours` was stored on `SpatialConfig` and included in `config_hash`, while local-time enrichment and the measurement SQL stamped a fixed hour window before the config was applied. The window is now read from the config. The default value is unchanged. This is not a methodology change, and no version label is chosen for it here. See [ADR 0011](/gigameter-research/adr/0011-operational-hours/).

### Decision records (v0.3.2)

Documentation only. The repository decisions behind v0.3 are now recorded as ADRs 0000–0015 under Decisions, including the time basis ([ADR 0012](/gigameter-research/adr/0012-time-basis/)), the canonical-frame contract ([ADR 0013](/gigameter-research/adr/0013-canonical-frame-contract/)) and pin ownership ([ADR 0014](/gigameter-research/adr/0014-pin-ownership/)). `created_timestamp` is documented as the backend write time in UTC, and "local device time" wording is corrected to facility-local time. No code behaviour, parameter or methodology change; `methodology_version` stays `0.3`.

### Validation

v0.2 and v0.3 were replayed on the same ledger with `scripts/replay_versions.py`. The v0.2 side is the last v0.2 commit, `66d9596`. The ledger is the one behind the findings above: one country, June to mid-August 2026, 9,189 rows, 245 devices, 165 facilities, 541 BSSIDs, official pins from Delta Sharing.

**Track 1 flags:**

| Flag | v0.2 | v0.3 |
| --- | --- | --- |
| `VERIFIED_ACCURATE` | 47 | 61 |
| `CAMPUS_DISPERSION` | 11 | 7 |
| `GOVT_PIN_MISMATCH` | 76 | 80 |
| `MINOR_DISCREPANCY` | 25 | retired |
| `AMBIGUOUS_MULTI_CLUSTER` | — | 5 |
| `UNSTABLE_MOBILE_ONLY` | 0 | 1 |
| `INSUFFICIENT_DATA` | 6 | 11 |

**Flag transitions** (rows are v0.2, columns are v0.3):

| v0.2 \ v0.3 | `VERIFIED_ACCURATE` | `CAMPUS_DISPERSION` | `GOVT_PIN_MISMATCH` | `AMBIGUOUS_MULTI_CLUSTER` | `UNSTABLE_MOBILE_ONLY` | `INSUFFICIENT_DATA` |
| --- | --- | --- | --- | --- | --- | --- |
| `VERIFIED_ACCURATE` | 45 | 1 | 0 | 0 | 0 | 1 |
| `CAMPUS_DISPERSION` | 4 | 5 | 1 | 1 | 0 | 0 |
| `GOVT_PIN_MISMATCH` | 2 | 1 | 70 | 2 | 1 | 0 |
| `MINOR_DISCREPANCY` | 10 | 0 | 9 | 2 | 0 | 4 |
| `INSUFFICIENT_DATA` | 0 | 0 | 0 | 0 | 0 | 6 |

126 of 165 facilities keep their flag. The median change in distance to the pin is 0 m, and 12 facilities move by more than 1 km. The 25 retired `MINOR_DISCREPANCY` facilities now get a distance band: 9 of them are mismatches of more than 500 m that v0.2 had shown under its mildest flag.

**Confidence and actions:** 129 facilities are `HIGH`, 24 `MEDIUM` and 12 `LOW`. Recommended actions are `FIELD_VERIFY` for 84, `NONE` for 61, `AWAIT_DATA` for 13 and `SUBMIT_CORRECTION` for 7. 70 of the 80 mismatches are seen by a single device, which cannot show whether the pin or the installation is wrong, so they go to field verification.

**Device classes:**

| v0.2 \ v0.3 | `STATIONARY` | `COMMUTER` | `RELOCATED` | `HIGH_MOBILITY` | `INSUFFICIENT_EVIDENCE` | v0.2 total |
| --- | --- | --- | --- | --- | --- | --- |
| `STATIONARY` | 144 | 0 | 0 | 0 | 33 | 177 |
| `COMMUTER` | 1 | 34 | 2 | 2 | 0 | 39 |
| `RELOCATED` | 2 | 0 | 7 | 0 | 0 | 9 |
| `HIGH_MOBILITY` | 5 | 5 | 1 | 1 | 8 | 20 |
| v0.3 total | 152 | 39 | 10 | 3 | 41 | 245 |

The 33 devices v0.2 called `STATIONARY` had too little data to be called anything: v0.2 passed them because one or two readings trivially sit inside the geofence. Only 3 devices remain `HIGH_MOBILITY`.

**Hotspot and BSSID mobility:** 1,504 of the 9,189 rows are carried fixes. Excluding them from the BSSID mobility test takes the number of mobile BSSIDs from 55 to 7: 49 lose the tag and 1 gains it. Hotspot-tagged rows fall from 2,599 to 693, and hotspot-tagged BSSIDs from 204 to 132; the remaining tags come mostly from hotspot network names.

**Worked examples:** The three [Worked Examples](../spatial/examples.md) were replayed. Their v0.2 outputs match the earlier analysis exactly, and their v0.3 outputs match the design, with one difference: Example B was expected to have its confidence limited by its 130 m accuracy, but other factors put it in the `HIGH` tier. Its action is still `FIELD_VERIFY`.

**Second extract and other countries:** A later extract of the same country (8,395 rows, 186 devices, 162 facilities) gives the same picture: 118 of 162 facilities keep their flag, `HIGH_MOBILITY` falls from 13 to 3 devices, and hotspot-tagged rows fall from 2,430 to 385. Ledgers from three more countries (about 1,700 facilities in total) were run through v0.3 alone. Every facility in all four ledgers satisfies the Track 1 distance bands, the support and anchor rules, the confidence tiers and the `SUBMIT_CORRECTION` conditions. Two random facilities per flag and country were also reviewed by hand.

### Findings Recorded for Later Versions

*   **Shared discrepancy.** In one country, 410 of 805 facilities were `CAMPUS_DISPERSION`. Anchors sat a median of about 226 m from their pins, mostly in the same direction: the median facility pin was about 211 m west and 29 m south of its anchor. A diagnostic subtraction left a median residual of 64 m. A shared discrepancy was not detected in the other three countries (medians under 5 m). The cause was undetermined. v0.3 reported each facility separately.
*   **Missing device identifiers.** In one country about three quarters of rows had no `device_id`. Under v0.3 these rows still supported facility clusters but could not be classified by device, so `distinct_devices` could be 0 for a supported facility.

## v0.2

Introduced the **Two-Track Engine**. Earlier iterations used a single-flag cascade in which a hardware anomaly, for example a laptop carried 200 km, replaced the location answer even when the main cluster matched the government pin. v0.2 split the output into Track 1 (location truth, from the unpenalized score S\_raw) and Track 2 (hardware integrity, S\_raw x P\_coherence), added the BSSID Coherence Penalty, the consumer-hotspot regex, and the BSSID drift check, and introduced configurable cluster-resolution strategies.

## Before v0.2

Single-flag cascade: one output flag per facility combined location and hardware outcomes.
