# Research Log

This page distinguishes proposed changes from frozen results. See the [Blueprint](technical_blueprint.md) for the method and [Parameters](parameters.md) for its settings. Replay measures operational proxies such as coverage and stability. It cannot establish where a facility is physically located.

## v0.4 (Frozen)

**20 December 2026. Frozen (certified on commit `e63517f`, config hash `8c3ac3bfb569`).** v0.4 lets rows without a hardware `device_id` contribute evidence through a browser stand-in, fixes two fix-event edge cases and adds holds that stop unsafe automatic corrections. A browser can help form an anchor or a score, but it never counts as a second hardware device. The clean-tree freeze gate and separate `v0.3.2` replay passed on commit `e63517f` (`git_clean: true`). Run artifacts call frozen v0.3 **C0** and v0.4 **C4**; this section uses the plain names.

All v0.4 studies used ledger build `20261214T161056Z-775def5` (33 countries, 914,206 rows) and compared against frozen v0.3 (config hash `c4e92f6e477e`). Stability is measured on eight **Tier 1** countries with enough anchored facilities and history for separate early and late windows: ALB, FJI, HND, KAZ, LKA, MNG, UZB and ZAF.

### Findings That Motivated v0.4

Running frozen v0.3 on all 33 country ledgers showed four problems:

*   **Some countries have many rows without a hardware ID.** 19 of the 33 countries have rows with no `device_id`, concentrated in UZB and LKA. v0.3 used these rows for facility clusters but could not classify them by device, so the affected facilities could not be called `STATIONARY` at all and reported `distinct_devices` of 0 despite supported anchors. Many of these rows carry a `browser_id` instead.
*   **Three countries show a shared, country-wide pin offset.** In BWA, KEN and LKA most anchors sit in the same direction and at a similar distance from their official pins (median about 198 m, 300 m and 212 m respectively). The cause is undetermined. In LKA the offset alone is larger than the 200 m `verified_max_m` limit, so many flags depend on it, and an automatic correction there could encode the shared discrepancy rather than fix a single pin.
*   **UZB schools operate on Saturdays.** v0.3 counted only Monday–Friday as workdays everywhere. UZB's own activity pattern marks Saturday as an operational workday, so v0.3 discarded Saturday evidence there.
*   **Corrections and event boundaries had edge cases.** Half of the hardware-qualified correction candidates (27 of 54) either had another school's pin nearby or sat in a country with the shared offset. One fix event in KEN spanned two schools. Counting browsers as devices could make a single computer look like two, and a browser-only network-name match could lift the nearby-school safeguard.

### Hypotheses Tested and Outcomes

Each study was pre-registered before its outcomes were computed. Every measure below is an operational proxy (agreement, stability, coverage, collision rate), not location accuracy: there is no ground truth.

| Study | What was tested | Key evidence | Outcome |
| --- | --- | --- | --- |
| **E0** Baseline set-up | Reproduce frozen v0.3 on every country and fix the early/late split | Ran on full, early and late windows in 33 of 33 countries; eight Tier 1 countries; early/late cut at the UTC time covering 60% of non-carried fix events, ties early | Adopted as the reference baseline and window definition |
| **E1** Browser stand-in for missing `device_id` | Does `browser_id` behave like `device_id`, and does it rescue facilities without hardware IDs? | Identity checks passed in 12 of 12 countries (browser-to-hardware collision rate 0.34%). Among facilities with no hardware IDs, the `STATIONARY` share rose from 0% to about 91–94% in UZB and LKA. Criterion B(iii) **failed** in UZB: newly detected carried fixes explained 8 of 12 lost flag matches, below the required 80% | Adopted for evidence only, not for corrections. The failed criterion stands and is not rescored |
| **E1** Stand-in correction gates | Can browser stand-ins replace the two-hardware-device rule for corrections? | Counting each stand-in as a device wrongly called 1.42% of single-device facilities multi-device (**falsified**). Requiring two stand-ins sharing at least two dates cut that to 0.11% but found only 78% of genuinely multi-device facilities (**failed**) | Corrections keep the two-hardware rule. The shared-dates rule survives only as a review priority (`g2_priority`) |
| **E2** Country-wide pin offset scan | Can a frozen detector find a shared offset between anchors and pins across a country? | Fired in BWA, KEN and LKA on full, early and late data; silent in the other 14 eligible countries. Recall of an injected 150 m shift fell below 90% in BIH and LKA, so criterion B was **falsified** | Adopted as a conservative hold on corrections only. Pins are never shifted |
| **E3** Parameter sweep | Do any of 14 defaults need to change? | Eight showed a flat Track 1 response over the tested range; two were never exercised; three need further calibration; `operational_hours` stays in use | All 14 defaults kept |
| **E4** School week (stage 1) | Can each country's workdays be derived from its own activity? | All pre-set criteria passed in the eight Tier 1 countries, including early/late agreement and robustness to timestamp jitter. Only UZB differed from Monday–Friday (Monday–Saturday) | UZB Monday–Saturday adopted provisionally. Term calendars (stage 2) deferred |
| **E6** Wrong-facility deployment | Is a rule flagging devices installed at the wrong school feasible? | Pre-set persistence and offset-retention criteria failed; the falsifier fired | Falsified; the rule is deferred |
| **E7** 33-country safety replay | Run the combined candidate against frozen v0.3 in memory and apply four safety checks before choosing settings | See the four rows below and the [earlier in-memory reference](#earlier-in-memory-reference) | Candidate adopted with the holds and fixes below |
| E7 check: hardware-only rebuild | Does any correction candidate depend on browser evidence? | None of 54 candidates failed when rebuilt from hardware alone | Passed |
| E7 check: one-day BSSID rule | Does accepting a network after one day instead of three add stable decisions? | Fixed-population yield gain of +0.67 pp [+0.33, +1.09], below the pre-set 1.0 pp threshold | Three days kept |
| E7 check: correction conflicts | How many correction candidates conflict with a nearby school or a country offset? | 27 of 54 (50%): 21 with a nearby school, 12 in the LKA offset country | Holds added |
| E7 check: event and identity edge cases | Do fix events cross schools, or do rows with no identity add support? | One cross-school event (KEN); zero rows with neither ID in this build | Event fix and missing-identity guard added |

### Method Changes

| Change | Reason |
| --- | --- |
| A separate `evidence_device_key` uses hardware first, then `browser_id`; `device_id` stays nullable and unchanged | Rows without hardware IDs carried usable evidence, but replacing the hardware column would change what correction eligibility means |
| Rows with neither ID get an isolated `nullrow:` key that adds no device-days | Such rows must not create support or identities |
| Within one facility and window, a browser is attached to a hardware ID only when exactly one hardware ID maps to it | Ambiguous mappings would merge different devices (observed collision rate 0.34%). Recovery never creates a second hardware contributor |
| A school change starts a new fix event, not a new run; carried-fix detection continues across schools | One event in KEN merged observations from two schools |
| Timestamp ties are broken by stable observation content; observed and recovered contributions are kept separately in mixed events | Arrival order is not reproducible, and the first non-null value would hide where each observation came from |
| Score clusters report `support_basis` (`device_id`, `standin`, `mixed`, `none`), `real_device_count` and `evidence_device_count`; facility `distinct_devices` stays hardware-only | Two browsers on one computer can double consensus from 12.5 to 25 and duplicate device-days. `HIGH` on `standin` or `mixed` support **has not been validated against multi-browser inflation** |
| A `HIGH` `GOVT_PIN_MISMATCH` returns `SUBMIT_CORRECTION` only when no hold applies; otherwise `FIELD_VERIFY` | Half of the hardware-qualified candidates conflicted with a nearby school or a country offset |
| Workdays are set per country: UZB Monday–Saturday, Monday–Friday elsewhere | UZB activity on Saturday matches weekday activity |
| `methodology_version`, `code_git_sha` and `config_hash` are recorded together with `country_iso3` and `effective_workdays` | A settings hash alone cannot identify the code or the country settings behind a result |

**Correction holds.** [ADR 0020](/gigameter-research/adr/0020-correction-eligibility/) evaluates every hold in `FacilityValidator._recommended_action` and records all that apply in `action_hold_reasons`, in this order; the first is `action_hold_reason`. Holds change the action only, never analytical flags, scores or tiers. `FIELD_VERIFY` means **not auto-actionable**: it is an abstention, not a promise of field capacity.

1. `PINS_INCOMPLETE`: the country's pin snapshot is not verified. `entity_pins_source` is not verification. The exact, nonempty snapshot must match the manifest on country, build ID, SHA-256 of the loaded bytes and row count. An arbitrary frame cannot set `entity_pins_verified`, and replay cannot substitute live Delta.
2. `COUNTRY_PIN_OFFSET`: the frozen BWA, KEN and LKA advisory from the offset scan, a **coherent shared discrepancy (cause undetermined)**. `pin_offset_advisory` is set on every row in those countries; pins are never shifted, and other countries report “not detected”. LKA flags are sensitive to it: about 212 m exceeds `verified_max_m` (200 m), and a +50 m sensitivity check flipped 34.63% of rows. Because the scan's criterion B remains falsified, this is a conservative hold, not a diagnosis.
3. `OTHER_ENTITY_NEARBY`: another school's pin is nearby. Only actual hardware observations can support the matching-SSID exemption. A browser-only match may still give analytical Track 3 `CONSISTENT`, even with another pin 11.1 m away, but cannot lift this hold.
4. `STANDIN_ONLY_SUPPORT`: the mismatch would meet the device rule by counting evidence identities, but not by counting hardware, including mixed support that depends on stand-ins. Separately, `g2_priority` marks two stand-ins sharing at least two facility-local dates in the score cluster. Priority never lifts a hold.
5. `HARDWARE_GATE`: fewer than two distinct hardware IDs actually observed in the score cluster. Count this from its own predicate, not from the primary reason, because it overlaps with the stand-in-only hold.

### Config and Schema Changes

| Setting or field | v0.3 | v0.4 |
| --- | --- | --- |
| `methodology_version` | `0.3` | `0.4` |
| `workdays_by_country` | not present; Mon–Fri everywhere | UZB Mon–Sat (provisional); Mon–Fri elsewhere |
| `pin_offset_hold_countries` | not present | BWA, KEN, LKA (frozen; never recomputed per build) |
| `min_correction_real_devices` | not a setting; hard-coded two devices supporting the anchor | 2 observed hardware IDs in the score cluster, excluding stand-ins and inferred IDs |
| `g2_min_shared_days` | not present | 2 (review priority only) |
| `bssid_full_days` | 3 | 3 (kept; two days deferred) |
| `operational_hours` | 08:00–19:59 local | unchanged |
| `config_hash` coverage | scalar settings | also the new settings and tables above |
| Loader identity column | `device_id` only | adds `evidence_device_key`; `device_id` unchanged |
| Audit identity fields | `distinct_devices` | adds score-cluster `support_basis`, `real_device_count`, `evidence_device_count` |
| Audit action fields | `recommended_action`, `entity_pins_source` | adds `action_hold_reasons`, `action_hold_reason`, `pin_offset_advisory`, `entity_pins_verified`, `g2_priority` |
| Audit provenance fields | `config_hash`, `methodology_version` | adds `code_git_sha`, `country_iso3`, `effective_workdays` |

The 14 swept defaults are unchanged; see their [dispositions](parameters.md#sweep-dispositions-d7). Eight are not identifiable from the Track 1 endpoint, two were unexercised, and `other_entity_radius_m`, `device_min_samples` and `min_cluster_device_days` remain under calibration. `operational_hours` stays in use (sweep result `keep_base`). The 50/70 confidence cut-offs also need calibration. The sweep used a one-day BSSID rule, not v0.4's three days, and its late-versus-full agreement uses overlapping samples, not independent temporal validation.

Time handling is unchanged: the ledger's `created_timestamp` is parsed as UTC and converted to facility-local time. Coalescing with `ndt_start_time` is excluded, and [ADR 0015](/gigameter-research/adr/0015-test-timestamp-offline-synced-rows/) remains Proposed.

### Deferred to v0.5+

*   **Wrong-facility deployment rule** (`WRONG_FACILITY_DEPLOYMENT`). Its feasibility study failed. A nearby school warrants review; it does not establish a wrong deployment.
*   **Two-day BSSID rule.** `bssid_full_days` stays at 3, the frozen v0.3 default.
*   **Country school calendars** (stage 2 of the school-week study). The UZB Monday–Saturday week is derived from activity, not a term calendar.
*   **Timestamp clock under [ADR 0015](/gigameter-research/adr/0015-test-timestamp-offline-synced-rows/).** `ndt_start_time` coalescing stays out until that ADR is decided.
*   **Hotspot-share anchor selection.** A finding from the missing-`device_id` study, not acted on in v0.4.

### Validation and Freeze-Gate Results

!!! note "Freeze certification and earlier reference"
    The results below come from the **clean-tree freeze gate run** of 20 December 2026 on commit `e63517f` (`git_clean: true`, pinned build `20261214T161056Z-775def5`, config hash `8c3ac3bfb569`, protocol SHA-256 `4f8ad1125df7570f919f8b38f6dfa9526e7d62d519b574711752ecb30b38a9dc`), plus a separate `v0.3.2` replay on the same commit. The [earlier in-memory reference](#earlier-in-memory-reference) came from the 33-country safety replay, which projected the holds onto in-memory candidates and did not run the v0.4 code.

**Headline numbers.** All full-window counts cover 33 countries; stability covers the eight Tier 1 countries.

| Measure | v0.4 (frozen) | Frozen v0.3 | Difference [95% CI] |
| --- | --- | --- | --- |
| Conditional stability (each method's decisive pairs) | 2,442/2,625 (93.03%) | 2,383/2,568 (92.80%) | +0.23 pp [−0.29, +0.63] |
| Paired-intersection stability | 2,369/2,549 (92.94%) | 2,367/2,549 (92.86%) | +0.08 pp [−0.38, +0.46] |
| Fixed-population stable-decision yield | 2,442/4,743 (51.49%) | 2,383/4,743 (50.24%) | +1.24 pp [+0.22, +2.14] |

A stable decision has the same flag and final action in the early and late windows, excluding `INSUFFICIENT_DATA` or `AWAIT_DATA` in either. Intervals are paired 95% bootstrap intervals. The fixed population is all 4,743 Tier 1 facilities. Only the yield interval excludes zero: more facilities receive a stable decision, but stability among decided facilities did not measurably improve. The event and identity changes left 2,436 stable decisions; the holds added six, because the same abstention in both windows counts as agreement. These are agreement and coverage measures, not independent validation of the recommendations.

*   **Corrections.** 27 `SUBMIT_CORRECTION` and 1,918 `FIELD_VERIFY` abstentions in full windows. Of the 54 hardware-qualified candidates, 27 were held: 15 for a nearby school only, six for the country offset only and six for both.
*   **Confidence.** Full-window `HIGH` rose from 2,941 to 4,521: 1,581 promotions and one loss, net **+1,580**. Of the 1,581 promoted facilities, 233 reached `HIGH` through multi-identity consensus without two hardware contributors; across all 4,521 `HIGH` facilities the count is 376 (378 facilities at any tier).
*   **Contributors.** Of 6,180 contributing dominant centroids, 3,949 were hardware-backed; among `HIGH` facilities, 5,637 and 3,530.
*   **Overlapping holds.** All 44 stand-in-only cases fell inside the 647 hardware-gate cases across 33 countries; 25 of the 44 had `g2_priority`. Final hardware-gate counts were 234 in UZB and 71 in LKA, with 36 and four stand-in-only overlaps. The original 232 UZB and 71 LKA gate-bound cases all remained at `FIELD_VERIFY`. Identity recovery left one observed hardware identity in each of three former stand-in-only cases (ALB, BIH, UZB); all three stayed held.
*   **Hardware-only rebuild.** Of 54 full, 43 early and 37 late pre-hold candidates, **0** had an adverse hardware-only rebuild: no expected adverse holds and no failed unheld corrections. These are window observations, not distinct facilities across windows.

**How the freeze gate was run.** [ADR 0022](/gigameter-research/adr/0022-provenance-and-freeze-gate/) fixes the protocol before replay: 33 full windows plus separate early and late windows for each Tier 1 country (49 slices), with the early/late cut frozen at 60% of non-carried events, ties early. Each window starts cold, with no shared mappings, carried state, mobility or anchors. Four checks run in order, stopping at the first failure. All four passed, and all 5,344 full-window audit rows matched in a separate `v0.3.2` replay on commit `e63517f` on flags, scores, tiers, attribution, actions and primary holds.

1. **Reproduce the reference.** All 49 slices reproduced frozen v0.3 and the in-memory v0.4 reference.
2. **Identity refactor alone.** Zero analytical differences.
3. **Event fixes and identity recovery, separately and together.** Every change was traced:
    *   The cross-school event split in KEN changed one trajectory from `STATIONARY` to `HIGH_MOBILITY`, three facility scores and two tiers (medium to low), but no flags or actions. Timestamp ties and the missing-identity guard changed nothing further.
    *   Identity recovery changed the evidence key of 753 full-window measurements, the carried status of 47 and the audit fields of 44 facilities. Fourteen scores changed. One South African trajectory became `COMMUTER` rather than `STATIONARY`, taking one facility from `HIGH` to `MEDIUM`. Full-window flags and actions did not change. In early/late slices seven/eleven scores changed, and one late LKA mismatch became `INSUFFICIENT_DATA`, moving from `FIELD_VERIFY` to `AWAIT_DATA`.
    *   Combining both produced no additional interaction or unexplained changes.
4. **Holds.** No analytical field changed. Every pre-hold candidate was rebuilt from hardware only, with the results above.

The run manifest records build, input and output digests, settings, source and tree state, environment, protocol and reference hashes.

#### Earlier in-memory reference

Before the implementation, the 33-country safety replay compared the candidate's hardware-gated action (`action_hardware`) with frozen v0.3 in memory. Its numbers differ slightly from the freeze gate run because it did not include the event fixes, identity-recovery boundaries or the implemented holds:

*   Conditional stability **92.76% vs 92.80%**, each on its own eligible population. Fixed-population yield **51.36% vs 50.24%**, a difference of **+1.12 pp [+0.07, +2.12]**, with a lower bound near zero.
*   Projected holds left the same 27 corrections and 1,918 abstentions. It counted 47 stand-in-only cases.
*   The hardware-only check found no failures among the 54 candidates. Two precision components changed, by −0.2 and +0.1; their median, −0.05, is neither a per-facility delta nor a maximum, because `_raw_score()` rounds each component to tenths. All 54 already had at least two observed devices, so this check says nothing about browser inflation in the wider `HIGH` population.
*   `HIGH` rose by a net +1,581, without separating gains and losses; the freeze gate run supplies that split.

#### Evidence limits

*   **Missing-`device_id` criterion B(iii) remains FAIL.** Adopting stand-in evidence anyway rests on a **post-hoc spot check of four facilities** with anchor changes. Do not rescore the study. For v0.5, preregister a broader criterion per eligible country: at least 80% of lost matches must follow the original carried-fix pathway or an anchor change reproducible by toggling stand-in evidence alone at fixed cuts and pins. Count overlapping explanations once, keep unexplained losses in the denominator and treat an empty denominator as unevaluable.
*   **Multi-browser inflation is unvalidated.** `HIGH` on `standin` or `mixed` support has not been checked against one computer running two browsers; the 376 `HIGH` facilities without two hardware contributors are the exposed set.
*   **No ground truth.** Replay measures agreement, coverage and stability. It cannot show where a facility is physically located or whether a correction is right.

## v0.3

**Historical, frozen.** The [validation results](#validation) and [Worked Examples](../spatial/examples.md) below describe v0.2/v0.3 rules and inputs, before v0.4 evidence identities and holds. Do not use their action counts as v0.4 results.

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
