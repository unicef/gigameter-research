# Geofencing: Technical Blueprint & Research Methodology

!!! note "v0.4 (Frozen on commit e63517f)"
    v0.4 extends evidence coverage to rows without hardware IDs and adds holds on candidate corrections. A browser can contribute to an anchor without counting as hardware. See [Parameters](parameters.md) for settings and [Research Log](research-log.md) for reference experiments and earlier versions.

## 1\. Objective

Compare a school's registered pin with the locations supported by GigaMeter Wi-Fi telemetry. A discrepancy can reflect the registry, the installation or the measurements. Distance bands, confidence, coverage and replay stability are operational proxies; none establishes the school's true location.

### 1.1 The 3 Research Pillars

| Pillar Name | Primary Input Data | Core Methodologies | Primary Output / Operational Value |
| ---| ---| ---| --- |
| Pillar 1: Entity Geofencing & Mobility | Fix events, `evidence_device_key`, local timestamps | Per-identity DBSCAN on fix events, support by device-days, cluster transitions | Mobility classification (`STATIONARY`, `COMMUTER`, `RELOCATED`, `HIGH_MOBILITY`, or `INSUFFICIENT_EVIDENCE`) with a separate evidence level. |
| Pillar 2: Geolocation Quality & Confidence | Google API resolved lat/lon, accuracy, BSSIDs, SSIDs | Fix events, BSSID mobility test, facility observation clusters, inverse-variance centroids, 5-factor score, BSSID Coherence Penalty | Facility anchor cluster, unpenalized location score (S\_raw), mobile hotspot tags, hardware health score. |
| Pillar 3: Government Data Validation | Anchor centroid, official registry pins, registry names | Haversine displacement (D\_govt), strategy agreement, Three-Track Engine | Separate distance flag and confidence tier, hardware anomaly tags, entity attribution and action. |

### 1.2 Multi-Track Engine

A facility can be correctly located while its monitoring hardware is unreliable, and the reverse. A single combined flag would hide one answer behind the other, so the engine reports independent tracks. No track's output is folded into another track's flag.

1. **Track 1: Pin agreement (Pillar 3):** Where is the facility anchor relative to the official pin, and how much evidence supports that answer?
2. **Track 2: Hardware Integrity Engine (Pillars 1 & 2):** Are the monitoring devices a trustworthy installation (stationary, fixed infrastructure, no splits)?
3. **Track 3: Entity Attribution Engine (Pillar 3):** Is the anchor plausibly the registered entity, rather than another facility or a private location?

The action is a separate decision. A hold can change `SUBMIT_CORRECTION` to `FIELD_VERIFY` without changing any analytical flag, score or tier.

## 2\. Evidence Unit: Fix Events

The client scans associated and nearby Wi-Fi access points. Only Google Wi-Fi geolocation supplies `detected_latitude`, `detected_longitude` and `detected_location_accuracy`.

**Evidence identity (D1).** `TelemetryLoader` preserves `device_id` as nullable raw hardware. It derives `evidence_device_key` from hardware when present, otherwise from `browser_id` when available. The two key types cannot collide even when their values coincide. A missing browser column is allowed. With neither ID, a `nullrow:` sentinel is for row bookkeeping only: it cannot supply device-days, identities or hardware.

**Recovery.** Slice first. Within one facility and window, attach browser-only observations to a hardware key only if that browser maps to exactly one observed hardware ID there. Leave ambiguous or unmapped browsers as stand-ins (E1 observed 0.34% collision). Never write recovered values into `device_id`. An event combining observed and recovered rows must retain both origins and which observations supplied matching SSIDs; taking the first non-null value would lose that distinction. Recovery cannot create a second observed hardware contributor.

The `early` and `late` windows start independently: no mapping, carried state, cluster or mobility history is inherited from `full` or another window. Below, “device” in clustering and support means an evidence identity unless explicitly labelled hardware.

Many consecutive rows from one device still carry exactly the same `(lat, lon, accuracy)`. Three situations produce this:

*   **Bursts:** several tests seconds or minutes apart.
*   **Unchanged environment:** a later test sees the same access points and Google returns the same answer. This is genuine repeated evidence.
*   **Carried fixes:** the same coordinates appear under a different associated network, sometimes kilometres from that network's other fixes. The cause is not confirmed (see [Known Limitations](#9-known-limitations)).

Counting rows overstates evidence, and carried fixes attach coordinates to the wrong network.

Order each identity's rows by `created_timestamp_utc`, breaking ties by stable observation content and measurement identity, never input order. Distinguish events from runs:

1. **Burst collapse:** Consecutive rows with the same fix within `burst_window_s` at the same school form one event. A change of `school_id_giga` always starts a new event, not a new run.
2. **Fresh repeat:** The same fix under the same BSSID after a longer gap is a new event. It adds support (another session or day) but the centroid weights each event once, not each row.
3. **Carried fix:** Consecutive rows with the same fix form a *run* across school boundaries. The first associated BSSID sets its origin. A different associated BSSID marks a row `fix_carried = True`; exclude it from BSSID mobility tests, centroids and cluster support. Rows without an associated network neither set the origin nor count as carried.

**Support** ranks distinct (evidence key, facility-local date) pairs of non-carried events first, then distinct evidence identities, then events. Hardware eligibility is counted separately ([Section 6.2](#62-track-1-pin-agreement)).

## 3\. Layered Architecture (Device-First)

### 3.1 Layer Overview

```mermaid
graph TD
    L0["<div style='width: 550px; text-align: left;'><b>LAYER 0: Ingestion & Fix Events</b><br/>• Canonical loader, no-IP rule, local time<br/>• Collapse bursts, mark carried fixes<br/>• Tag hotspot SSIDs, test BSSID mobility</div>"]

    L1["<div style='width: 550px; text-align: left;'><b>LAYER 1: Device Trajectories (Pillar 1)</b><br/>• DBSCAN per evidence identity on fix events<br/>• Classify from the identity's own clusters and dates<br/>• No dependency on the facility centroid</div>"]

    L2["<div style='width: 550px; text-align: left;'><b>LAYER 2: Facility Anchor (Pillar 2)</b><br/>• Cluster operational-hours events on effective workdays<br/>• Select one anchor cluster per strategy; report agreement<br/>• Inverse-variance centroid inside the anchor cluster only</div>"]

    L3["<div style='width: 550px; text-align: left;'><b>LAYER 3: Scoring</b><br/>• S_raw computed on the score cluster<br/>• Hardware Health = S_raw * P_coherence</div>"]

    L4["<div style='width: 550px; text-align: left;'><b>LAYER 4: Three-Track Output</b><br/>• Track 1: distance flag + confidence tier<br/>• Track 2: hardware anomaly tags<br/>• Track 3: entity attribution flag<br/>• Then compute action and all holds</div>"]

    L0 --> L1 --> L2 --> L3 --> L4
```

1. **MobilityAnalyzer answers:** _"How does each device move, on its own terms?"_
2. **SpatialProfiler answers:** _"Which observed location is the facility, and how well is it supported?"_
3. **FacilityValidator answers:** _"Does that location match the government map (Track 1), is the hardware reliable (Track 2), and is the telemetry attributable to this entity (Track 3)?"_

### 3.2 Processing Sequence

The chain is one-way. `MobilityAnalyzer` does not need a facility summary; the profiler consumes device classes, which makes `STATIONARY_FIRST` possible. Geofence compliance against the anchor is an audit computed after Layer 2.

```mermaid
graph TD
    S1["<div style='min-width: 550px; text-align: left;'><b>[ Step 1: TelemetryLoader ]</b><br/>• Canonical columns, official pins, local time</div>"]
    S2["<div style='min-width: 550px; text-align: left;'><b>[ Step 2: Fix Events & Hotspot Tagging ]</b><br/>• Burst collapse, carried-fix marking, BSSID mobility</div>"]
    S3["<div style='min-width: 550px; text-align: left;'><b>[ Step 3: MobilityAnalyzer ]</b><br/>• Device clusters, mobility class, evidence level</div>"]
    S4["<div style='min-width: 550px; text-align: left;'><b>[ Step 4: SpatialProfiler ]</b><br/>• Facility clusters, strategy candidates, anchor centroid</div>"]
    S5["<div style='min-width: 550px; text-align: left;'><b>[ Step 5: FacilityValidator ]</b><br/>• Geofence audit, S_raw, Tracks 1-3</div>"]

    S1 --> S2
    S2 -->|Fix events| S3
    S3 -->|Device classes & clusters| S4
    S4 -->|Anchor cluster & candidates| S5
```

## 4\. Pillar 1: MobilityAnalyzer Logic

### 4.1 Processing Passes

*   **Pass 1: Input:** The device's non-carried fix events, all hours. Weekends are kept because they carry commuting and relocation signal.
*   **Pass 2: DBSCAN:** Haversine metric on fix events with `device_eps_m` and `device_min_samples` (counted in events, not rows).
*   **Pass 3: Support:** A cluster is *supported* when it spans at least `min_cluster_device_days` distinct days. Unsupported clusters are treated as noise.
*   **Pass 4: Evidence gate:** A device with fewer than `device_min_samples` fix events, or with fix events on fewer than `min_cluster_device_days` days, cannot form a supported cluster at all. It is classed `INSUFFICIENT_EVIDENCE` instead of being called mobile.
*   **Pass 5: Classification:** Uses the device's own supported clusters and how often the device switches between them. Cluster labels carry no meaning; the dominant cluster is the one with the most support (device-days, then events, then the earliest start), not cluster `0`.

A *transition* is a change of supported cluster between two consecutive fix events of the device, in time order, ignoring noise events. A device that moves once and stays has one transition; a device that goes back and forth has many.

### 4.2 Classification Rules

```mermaid
graph TD
    IN["<div style='min-width: 450px; text-align: left;'><b>[ Device fix events ]</b></div>"]
    E{"Events &ge; device_min_samples<br/>and days &ge; min_cluster_device_days?"}
    K{"Supported clusters?"}
    N{"Noise share &le; max_noise_share?"}
    SEQ{"Transitions &ge; commuter_min_alternations?"}

    O1["<b>STATIONARY</b>"]
    O2["<b>COMMUTER</b>"]
    O3["<b>RELOCATED</b>"]
    O4["<b>HIGH_MOBILITY</b>"]
    O5["<b>INSUFFICIENT_EVIDENCE</b>"]

    IN --> E
    E -->|No| O5
    E -->|Yes| K
    K -->|0| O4
    K -->|1| N
    N -->|Yes| O1
    N -->|No| O4
    K -->|2+| SEQ
    SEQ -->|Yes: interleaved| O2
    SEQ -->|No: sequential| O3
```

| Mobility Class | Rule | Real-World Context |
| ---| ---| --- |
| `STATIONARY` | Exactly one supported cluster and noise share &le; `max_noise_share` | Fixed desktop or router-attached device. |
| `COMMUTER` | Two or more supported clusters and at least `commuter_min_alternations` transitions | Staff laptop moved between the facility and home. |
| `RELOCATED` | Two or more supported clusters and fewer transitions than `commuter_min_alternations` | Equipment transferred, or facility moved. |
| `HIGH_MOBILITY` | Enough evidence, but no supported cluster, or noise share above the limit | Roaming hotspot, personal phone, field kit. |
| `INSUFFICIENT_EVIDENCE` | Fewer than `device_min_samples` fix events, or fix events on fewer than `min_cluster_device_days` days | Device that ran a handful of tests and was not seen again. |

The rules are checked top to bottom in the diagram: the evidence gate comes first. `INSUFFICIENT_EVIDENCE` earns the same stability points as `HIGH_MOBILITY` (the lowest tier). Its events can still contribute to other components, including depth.

Mobility class and amount of evidence are separate fields. Each device also reports `evidence_device_days`, so a stationary device seen on 3 days and one seen on 60 days share a class but not an evidence level.

### 4.3 Geofence Audit

Geofence compliance is reported per device but never feeds its class. It is the share of the device's fix events within `geofence_radius_m` of a reference point. `reference_source` names that point:

*   `facility_anchor`: the facility's anchor centroid (Section 5), used once the anchor is known.
*   `device_dominant_cluster`: the centroid of the device's own dominant cluster, used when no anchor is available.
*   Empty when the device has no supported cluster; compliance and displacement are then not computed.

### 4.4 Device Output

| Field | Meaning |
| ---| --- |
| `evidence_device_key`, `device_id` | Private analytical key and nullable observed hardware ID, respectively. |
| `mobility_class` | One of the five classes above. |
| `total_scans`, `carried_scans` | Telemetry rows with valid coordinates, and how many of them are carried. |
| `total_fix_events` | Non-carried fix events used for clustering. |
| `evidence_device_days` | Distinct local dates with at least one fix event. |
| `cluster_count`, `supported_cluster_count` | DBSCAN clusters found, and how many are supported. |
| `noise_share`, `cluster_transitions` | Inputs to the classification rules. |
| `dominant_cluster_id`, `dominant_cluster_device_days`, `dominant_centroid_lat`, `dominant_centroid_lon` | The best-supported cluster and its accuracy-weighted centroid. |
| `reference_source`, `compliance_rate_pct`, `max_displacement_m`, `median_displacement_m` | Geofence audit (Section 4.3). |
| `methodology_version`, `code_git_sha`, `config_hash` | Method, code revision and settings used. |

## 5\. Pillar 2: SpatialProfiler Logic

### 5.1 Data Ingestion Rules

1. **No-IP Policy:** Rows with missing detected coordinates are excluded from spatial work. Never fill them from `client_info`.
2. **Anchor Window:** Use the first row of each event, 08:00–19:59 inclusive at the school. The provisional, empirically derived operational workdays (D6) are Monday–Saturday for UZB, Monday–Friday otherwise. Resolve them from `country_iso3` and the immutable `SpatialConfig` table, not a generic weekday flag. Device mobility uses all hours and days.
3. **Fix Events:** As defined in Section 2.

### 5.2 Hotspot & BSSID Mobility Signals

*   **SSID regex:** A case-insensitive consumer hotspot pattern (`hotspot_ssid_pattern`, for example `iphone`, `galaxy`, `hotspot`, `mifi`) sets `is_hotspot_ssid`.
*   **BSSID mobility (`is_mobile_bssid`):** Keep fix events for one BSSID with accuracy &le; `bssid_mobility_accuracy_gate_m`, excluding carried fixes. Run DBSCAN with `bssid_mobility_eps_m` and `bssid_mobility_min_samples`. The BSSID is mobile when two or more clusters each span at least `bssid_mobility_min_cluster_days`. A single stray reading cannot mark a fixed router as mobile.
*   **Locally administered MAC bit:** Recorded as `is_laa_bssid`. Phone hotspots commonly randomise their MAC, but mesh routers also set this bit, so it is evidence, not a trigger.
*   `is_mobile_hotspot = is_hotspot_ssid OR is_mobile_bssid`.

### 5.3 Facility Observation Clusters

The facility is located from clusters of observations, not from BSSIDs. A BSSID can appear at more than one place, and many tests have no associated BSSID at all (wired or unassociated devices), so grouping by BSSID cannot separate locations.

1. Run DBSCAN (`anchor_eps_m`, minimum one event) on the facility's anchor-window fix events from all devices, including events without a BSSID. Every event belongs to a cluster; support, not DBSCAN, decides which clusters count.
2. Each cluster records its BSSIDs, SSIDs, devices, device-days, event count, hotspot share, mean accuracy, and distance to the official pin.
3. A cluster is *supported* when it has at least `min_support_device_days` distinct device-days. Candidates are the supported clusters; when none is supported, all clusters are candidates and the anchor is reported with `anchor_supported = false`.
4. Candidates whose hotspot share is at least `hotspot_share_min` are excluded when a non-hotspot candidate exists.
5. **Anti-blending invariant:** a centroid is only ever computed inside one cluster. No facility coordinate is an average across clusters.

### 5.4 Strategy Candidates & Agreement

Each strategy selects one candidate cluster. Ranking within a strategy is by support (device-days, then devices, then events).

*   **`GOVT_PROXIMITY_ANCHOR`:** Highest-support cluster with its centroid within `govt_anchor_radius_m` of the official pin. Distance to the pin only breaks support ties. Falls back to `TELEMETRY_DOMINANCE` when the facility has no pin (`no_govt_pin`) or no cluster is in range (`no_cluster_within_govt_anchor_radius`).
*   **`TELEMETRY_DOMINANCE`:** Highest-support cluster, ignoring the pin.
*   **`STATIONARY_FIRST`:** Highest-support cluster when support is counted only from events of `STATIONARY` devices and the dominant cluster of `COMMUTER` devices. Falls back to `TELEMETRY_DOMINANCE` when device classes are not provided (`no_device_classes`) or no such events exist (`no_stationary_evidence`).

The default run evaluates `GOVT_PROXIMITY_ANCHOR` and `TELEMETRY_DOMINANCE`:

```mermaid
graph TD
    A["Candidates: govt proximity, telemetry dominance"]
    Q{"Same cluster?"}
    NM{"Exactly one candidate's SSIDs<br/>match the registry name?"}
    OK["Anchor = shared cluster<br/>strategy_agreement = true"]
    TB["Anchor = name-matched cluster<br/>anchor_resolved_by = ssid_name_match"]
    AMB["Track 1: AMBIGUOUS_MULTI_CLUSTER<br/>(both candidate distances reported)"]

    A --> Q
    Q -->|Yes| OK
    Q -->|No| NM
    NM -->|Yes| TB
    NM -->|No| AMB
```

**Registry name match:** The registry name and SSID are lowercased, stripped of diacritics, and cleaned of generic tokens (`name_match_generic_tokens`, for example `shkolla`, `school`, grade labels, band suffixes such as `2.4g`). A number written directly before a generic token is dropped with it, so `9-vjeçare` and the `2` of `2.4g` do not count. An SSID matches when it contains every remaining token of the registry name; a registry name with no remaining token never matches.

A cluster *name-matches* when matching SSIDs are seen on at least `min_support_device_days` of its device-days. A single reading therefore does not suffice. This analytical match can resolve a strategy disagreement and inform Track 3. The correction exemption requires a separate hardware-only check.

Every facility reports `anchor_cluster_id`, `anchor_bssids`, `strategy_candidates`, `candidate_govt_displacement_m`, `strategy_agreement`, `anchor_resolved_by`, and `strategy_fallback_reason`. `anchor_resolved_by` is one of:

| Value | Meaning |
| --- | --- |
| `strategy_agreement` | All configured strategies chose the same cluster. |
| `single_strategy` | Only one strategy is configured. |
| `ssid_name_match` | Strategies disagreed; exactly one candidate name-matches. |
| `unresolved` | Strategies disagreed and the name match did not decide. No anchor centroid is reported; candidate distances are. |
| `no_cluster` | The facility has no anchor-window fix events. |

### 5.5 Accuracy-Weighted Centroid

Inside the anchor cluster, each fix event gets one weight:

$$w_i = \frac{1}{\max(A_i, A_{\text{floor}})^2}, \quad \bar{\phi} = \frac{\sum w_i \phi_i}{\sum w_i}, \quad \bar{\lambda} = \frac{\sum w_i \lambda_i}{\sum w_i}$$

Because averaging is confined to one cluster, the planar lat/lon mean is adequate at campus scale.

## 6\. FacilityValidator: Scoring & Tracks

### 6.1 Raw Score (S\_raw)

Five factors use the **score cluster**: the anchor when resolved, otherwise the telemetry-dominance candidate for an ambiguous result. Mobility classes and dominant centroids come from the contributing identities' own trajectories.

$$S_{\text{raw}} = S_{\text{stability}} + S_{\text{consensus}} + S_{\text{bssid}} + S_{\text{depth}} + S_{\text{precision}}$$

| Component | Max | Candidate input |
| --- | --- | --- |
| S\_stability | 30 | Mobility classes of evidence identities contributing to the score cluster |
| S\_consensus | 25 | Maximum pairwise distance between contributing dominant supported centroids (fewer than two centroids: 12.5 for nonempty evidence) |
| S\_bssid | 20 | Active local dates of the most persistent non-hotspot BSSID; `bssid_full_days = 3` remains provisional (D9 S2) |
| S\_depth | 15 | Distinct device-days in the score cluster |
| S\_precision | 10 | Mean reported uncertainty radius of score-cluster fix events |

Components are rounded to tenths. See [Parameters](parameters.md) for breakpoints.

`HIGH` on a `standin` or `mixed` basis has **not been validated against multi-browser inflation**. In E1, G1's false multi-device proxy was 1.42%. Two browsers on one phone can double-count device-days and raise consensus from 12.5 to 25. This is why evidence counts cannot authorize corrections.

### 6.2 Track 1: Pin Agreement

After the support, resolution and pin checks, distance sets the flag. `VERIFIED_ACCURATE` denotes the inner distance band, not independent verification of the pin.

```mermaid
graph TD
    IN["Facility"]
    SUP{"Support &ge; min_support_device_days?"}
    PIN{"Govt pin available?"}
    ANC{"Supported anchor?"}
    AMBQ{"Unresolved strategy disagreement?"}
    D{"D_govt band"}

    F_INS["<b>INSUFFICIENT_DATA</b>"]
    F_NOPIN["<b>NO_GOVT_PIN_AVAILABLE</b>"]
    F_UNS["<b>UNSTABLE_MOBILE_ONLY</b>"]
    F_AMB["<b>AMBIGUOUS_MULTI_CLUSTER</b>"]
    F_ACC["<b>VERIFIED_ACCURATE</b>"]
    F_DIS["<b>CAMPUS_DISPERSION</b>"]
    F_MIS["<b>GOVT_PIN_MISMATCH</b>"]

    IN --> SUP
    SUP -->|No| F_INS
    SUP -->|Yes| AMBQ
    AMBQ -->|Yes| F_AMB
    AMBQ -->|No| ANC
    ANC -->|No| F_UNS
    ANC -->|Yes| PIN
    PIN -->|No| F_NOPIN
    PIN -->|Yes| D
    D -->|"&le; verified_max_m"| F_ACC
    D -->|"verified_max_m < D &le; mismatch_min_m"| F_DIS
    D -->|"> mismatch_min_m"| F_MIS
```

**Confidence tier** (`location_confidence_level`) from S\_raw: `HIGH` from 70, `MEDIUM` from 50, otherwise `LOW`. Both cut-offs remain `calibrate`.

**Recommended action** (`recommended_action`). Rules are checked in order and the first match wins:

| # | Condition | Action |
| --- | --- | --- |
| 1 | `INSUFFICIENT_DATA` or `UNSTABLE_MOBILE_ONLY` | `AWAIT_DATA` |
| 2 | `AMBIGUOUS_MULTI_CLUSTER` | `FIELD_VERIFY` |
| 3 | Confidence `LOW` | `AWAIT_DATA` |
| 4 | `VERIFIED_ACCURATE` | `NONE` |
| 5 | `GOVT_PIN_MISMATCH`, confidence `HIGH`, at least two observed hardware IDs in the score cluster and no holds | `SUBMIT_CORRECTION` |
| 6 | Anything else (`GOVT_PIN_MISMATCH`, `CAMPUS_DISPERSION`, `NO_GOVT_PIN_AVAILABLE`) | `FIELD_VERIFY` |

**Correction holds.** For a `HIGH` mismatch, `FacilityValidator._recommended_action` evaluates all applicable predicates after analytical attribution. Any hold means `FIELD_VERIFY`: **not auto-actionable**, an abstention rather than a promise of field capacity. The first applicable code below is `action_hold_reason` (null if none); `action_hold_reasons` retains every match in this order.

1. `PINS_INCOMPLETE` — the exact country pin snapshot is missing, empty or unverified ([Section 6.4](#64-track-3-entity-attribution)).
2. `COUNTRY_PIN_OFFSET` — the country is in the frozen E2 advisory table.
3. `OTHER_ENTITY_NEARBY` — another pin lies within `other_entity_radius_m` and a hardware-only SSID match does not exempt it. Recompute matching support from observations with raw hardware IDs, not all rows of an event containing hardware. A browser-only match can yield analytical `CONSISTENT` but cannot lift this hold. The radius remains `calibrate`.
4. `STANDIN_ONLY_SUPPORT` (D2) — evidence identities reach the correction threshold but observed hardware does not. This includes mixed evidence when a stand-in is needed to reach the threshold.
5. `HARDWARE_GATE` (D3) — fewer than `min_correction_real_devices = 2` distinct non-null raw hardware IDs were observed in the score cluster, independently of the evidence count.

Count D2 and D3 independently, not by primary code. `g2_priority` is a separate review signal: two distinct stand-ins share at least two facility-local dates in the score cluster (G2, k = 2). It neither removes holds nor authorizes a correction.

`govt_displacement_m` is reported whenever an anchor and a pin exist, whatever the flag. For `AMBIGUOUS_MULTI_CLUSTER`, `candidate_govt_displacement_m` gives each candidate's distance instead.

### 6.3 Track 2: Hardware Integrity

$$\text{Hardware Health} = S_{\text{raw}} \times P_{\text{coherence}}$$

$D_{\text{split}}$ is the maximum distance between **supported** facility clusters. Unsupported stray readings do not contribute.

$$P_{\text{coherence}} = 
\begin{cases} 
1.0, & \text{if } D_{\text{split}} \le \text{coherence\_full\_m} \\[1ex]
1.0 - 0.5 \times \left( \frac{D_{\text{split}} - \text{coherence\_full\_m}}{\text{split\_m} - \text{coherence\_full\_m}} \right), & \text{if } \text{coherence\_full\_m} < D_{\text{split}} \le \text{split\_m} \\[1ex]
\text{coherence\_floor}, & \text{if } D_{\text{split}} > \text{split\_m}
\end{cases}$$

| Anomaly Tag | Trigger |
| --- | --- |
| `BSSID_SPATIAL_SPLIT` | $D_{\text{split}}$ > `split_m` |
| `HOTSPOT_TETHERED_FACILITY` | Share of non-carried fix events tagged `is_mobile_hotspot` &ge; `hotspot_share_min` |
| `COMMUTER_DEVICE` | At least one contributing device is `COMMUTER` |
| `RELOCATED_DEVICE` | At least one device is `RELOCATED` |

### 6.4 Track 3: Entity Attribution

Track 3 reports analytical attribution, not correction eligibility. It shares the registry-name test with the anchor tie-break in Section 5.4 and never rewrites Track 1.

| Field | Meaning |
| --- | --- |
| `ssid_name_match` | Anchor SSIDs match the registered entity name (Section 5.4 rule) |
| `nearest_other_entity_id`, `nearest_other_entity_distance_m` | Closest official pin of a *different* entity in the same country table |

| Attribution Flag | Trigger |
| --- | --- |
| `CONSISTENT` | `ssid_name_match` is true, or this entity's pin is the nearest official pin to the anchor and within `mismatch_min_m` of it |
| `OTHER_ENTITY_NEARBY` | Not `CONSISTENT`, and another entity's pin is within `other_entity_radius_m` of the anchor |
| `UNRESOLVED` | Neither, or the facility has no anchor |

The `mismatch_min_m` condition stops a far-off pin from counting as "nearest" only because no other pin is close.

Track 3 needs all official country pins, including schools without telemetry. `entity_pins_source` describes origin (`entity_pins`, `delta` or `telemetry`); it does not establish `entity_pins_verified`. For a pinned build, use `resolve_ledger(iso3, build_id)` and its `pins.parquet`. The resolver finds files, not evidence of completeness. Check country, build ID, snapshot SHA-256 and row count against the manifest for the actual bytes loaded, before filtering or deduplication. Neither arbitrary frames nor telemetry-only pins qualify. Freeze replay rejects unverified inputs and never substitutes live Delta.

**E2 advisory (D5).** BWA, KEN and LKA showed a coherent shared discrepancy (cause undetermined). `pin_offset_hold_countries` is frozen in `SpatialConfig`, not recomputed per build. Set `pin_offset_advisory` on **every** row in those countries, even `NONE`; never auto-shift pins. Elsewhere report “not detected”. LKA flags are sensitive to the shared discrepancy: about 212 m exceeds `verified_max_m` (200 m). A descriptive +50 m change to that threshold flipped 34.63% of LKA rows; the threshold stays unchanged.

## 7\. Output Schema

Synthetic audit excerpt: two hardware contributors meet the gate, but two overlapping holds prevent submission. No identities or coordinates are shown.

```json title="Facility audit (v0.4, excerpt)"
{
  "methodology_version": "0.4",
  "code_git_sha": "abcdef0",
  "config_hash": "a1b2c3d4e5f6",
  "country_iso3": "LKA",
  "effective_workdays": [0, 1, 2, 3, 4],
  "entity_pins_source": "entity_pins",
  "entity_pins_verified": true,
  "distinct_devices": 3,
  "real_device_count": 2,
  "evidence_device_count": 3,
  "support_basis": "mixed",
  "location_verification_flag": "GOVT_PIN_MISMATCH",
  "location_confidence_score": 82.5,
  "location_confidence_level": "HIGH",
  "hardware_anomaly_tags": "NONE",
  "entity_attribution_flag": "OTHER_ENTITY_NEARBY",
  "recommended_action": "FIELD_VERIFY",
  "action_hold_reason": "COUNTRY_PIN_OFFSET",
  "action_hold_reasons": ["COUNTRY_PIN_OFFSET", "OTHER_ENTITY_NEARBY"],
  "pin_offset_advisory": true,
  "g2_priority": false
}
```

`run_national_facility_audit()` returns one row per facility, flattening `score_breakdown` into `score_<component>` columns and joining `hardware_anomaly_tags` into a string (`NONE` when empty).

* `distinct_devices` counts observed hardware across the facility. Within `score_cluster_id`, `real_device_count` counts observed hardware and `evidence_device_count` counts distinct evidence keys. Do not use facility totals or mobility class counts as the gate.
* `support_basis` records hardware (`device_id`), browser stand-ins (`standin`), both (`mixed`) or no support (`none`). With no score-cluster evidence, both cluster counts are zero. Keep provenance, verification and advisory fields even without a summary.
* `config_hash` covers immutable country overrides, advisory countries and the hardware minimum. Record `code_git_sha` separately, plus resolved `country_iso3` and `effective_workdays` (Monday = 0). A settings hash alone cannot identify the code or snapshot.

## 8\. Data Dictionary Rules

*   **Measurement Source:** `source = 'DailyCheckApp'`. The app-version filter must compare versions numerically, not as strings.
*   **Timezone:** Convert backend `created_timestamp` to `created_timestamp_utc`, then to the school time zone. Never use the device clock or IP time zone. C10 (`ndt_start_time` coalescing) is excluded; [ADR 0015](/gigameter-research/adr/0015-test-timestamp-offline-synced-rows/) remains Proposed.
*   **No-IP Policy:** Never impute `detected_*` from `client_info`. Drop null coordinates before spatial work.
*   **Fix Events:** All spatial evidence is counted in fix events and device-days, never raw rows.
*   **Missing `device_id`:** Keep null. Apply [Section 2](#2-evidence-unit-fix-events) to derive evidence, never hardware.

## 9\. Known Limitations

*   **No term calendar:** School holidays are not modelled. Over a long holiday a staff laptop's home cluster can out-support the facility cluster, which surfaces as a strategy disagreement.
*   **Carried-fix cause:** Operating-system scan caching and backend caching are possible explanations. The ledger lacks the nearby access-point list needed to distinguish them.
*   **Stale but newly computed fixes:** The carried-fix rule only catches a fix that repeats an earlier answer exactly. If the first lookup after arriving at a new place returns a newly computed position for the previous place, nothing in the row tells it apart from a real reading. Such events stay in the evidence; they are usually single events, so support counting in device-days keeps them out of supported clusters.
*   **SSID semantics:** SSIDs are user-set. A match, even on hardware, does not establish where a device was installed.
*   **Score double-count:** S\_bssid and S\_depth both reward active days. Kept unchanged pending calibration.
*   **Scope:** The provisional D8 decision defers `WRONG_FACILITY_DEPLOYMENT` to v0.5 or later. E4 stage 2, E5 and changes to the hotspot selection rule are also outside v0.4. `OTHER_ENTITY_NEARBY` is not a deployment diagnosis.

## 10\. Validation

**Evidence limits.** E1 criterion B(iii) remains **FAIL**: newly detected carried fixes leading to `INSUFFICIENT_DATA` explained 8 of 12 lost UZB flag matches, below 80%. The D1 override rests on a **post-hoc spot check of four facilities**. The [broader v0.5 criterion](/gigameter-research/adr/0021-evidence-identity-and-events/) does not rescore E1. E3 late-versus-full agreement uses overlapping samples, not independent temporal validation. All 14 swept defaults stay in place; see their individual [dispositions](parameters.md#sweep-dispositions-d7).

**E7 reference, not a freeze result.** A stable decision has matching flags and actions in early and late windows, excluding `INSUFFICIENT_DATA` and `AWAIT_DATA` in either. On Tier 1, C4 versus C0 conditional decision stability was 92.76% versus 92.80% on each variant's own eligible set. Stable-decision yield across all 4,743 facilities was 51.36% versus 50.24%, a difference of +1.12 percentage points [+0.07, +2.12]. The lower bound is near zero. More stable decisions in the population need not mean more stability among eligible facilities.

Projecting the holds onto E7's 54 hardware-qualified candidates across 33 countries leaves 27 `SUBMIT_CORRECTION` recommendations. The other 27 were held for proximity alone (15), country advisory alone (six) or both (six). The 1,918 `FIELD_VERIFY` cases are abstentions, not scheduled visits. Separately, compare D2 (47) and D3 (232 UZB and 71 LKA) by their predicates; their counts can overlap.

**Freeze gate.** Compare 33 full and eight pairs of independent early/late slices on the pinned build. Keep E0's UTC cuts at 60% of non-carried events, ties early. Compare event and cluster members, not arbitrary labels. Stop at the first failed stage:

1. Reproduce E7 C0 and C4 with frozen code and C4's hardware action.
2. Require exact analytical equivalence for the identity refactor alone.
3. Trace every change from event fixes and facility/window recovery separately and together.
4. Apply holds without changing analytics. Verify all action predicates and rebuild each pre-hold candidate using hardware only. Lost eligibility on an already held case is an expected hold; an unheld correction failing the rebuild fails the check.

Report final actions on each variant's denominator, their paired intersection and the fixed population. Run ordinary `scripts/replay_versions.py` against `v0.3.2` separately. Record build, ledger and pin digests, country settings, code revision, environment, protocol, reference and output digests in the run manifest. An uncommitted run is a rehearsal; certification requires a clean tree. The clean-tree v0.4 certification run passed on commit `e63517f` (`config_hash` `8c3ac3bfb569`). See [ADR 0022](/gigameter-research/adr/0022-provenance-and-freeze-gate/). The [worked examples](../spatial/examples.md) are historical.
