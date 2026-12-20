## Pillar 2: Geolocation Quality, BSSID Fingerprinting & Confidence Scoring

!!! note "v0.4 candidate (C4)"
    `SpatialProfiler` selects anchors and `FacilityValidator` scores their support. The score is an operational proxy, not a probability that the school is at the anchor. See [Parameters](../blueprint/parameters.md).

### 1\. Why This Pillar Exists

Crowdsourced Wi-Fi location resolution depends on environmental scans submitted to Google's Geolocation API. Field environments present significant spatial noise:

*   A scan with few nearby Wi-Fi routers may give a wide reported uncertainty radius.

*   Staff may use mobile hotspots that move across days.

*   Devices are carried between the facility and other places, so one facility's telemetry can describe several locations.

*   Consecutive rows often repeat the same coordinates, sometimes under a different network than the one that produced them.

GigaMeter operates under a Strict No-IP Policy. If Wi-Fi geolocation fails, coordinates stay `NULL`. Pillar 2 selects the observed location that represents the facility, quantifies confidence in it (0–100), and detects mobile tethering.

### 2\. Core Research Objectives

*   **Fix Events as Evidence:** Count distinct pairs of `evidence_device_key` and facility-local date, never raw rows. Browser stand-ins can contribute to support; unidentified rows cannot add device-days. Keep observed hardware distinct from recovered observations within an event.

*   **BSSID Mobility Detection:** Flag a network as mobile when its own accurate, non-carried fixes form two or more supported clusters.

*   **Facility Observation Clusters:** Cluster non-carried events, even without an associated BSSID, when the event starts at 08:00–19:59 local on an effective workday. Use the school's time zone and UTC creation time. The provisional empirically derived operational workdays are Monday–Saturday in UZB and Monday–Friday elsewhere.

*   **No Averaging Across Clusters:** A facility coordinate is always computed inside one cluster.

*   **Strategy Agreement:** Compare government proximity with telemetry dominance. If they disagree, select an anchor only when exactly one candidate meets the registry-name match rule. A match used here need not qualify for the [hardware-only correction exemption](pillar-3-validation.md#3-correction-eligibility).

*   **BSSID Coherence Penalty (P\_coherence):** Scale down hardware health when supported clusters are far apart.

### 3\. Key Analytical Mechanics

*   **Accuracy-Weighted Centroid** (one weight per fix event, inside the anchor cluster):

$$w_i = \frac{1}{\max(A_i, A_{\text{floor}})^2}$$

$$\bar{\phi} = \frac{\sum (w_i \cdot \phi_i)}{\sum w_i}, \quad \bar{\lambda} = \frac{\sum (w_i \cdot \lambda_i)}{\sum w_i}$$

*   **5-Factor Composite Score (S\_raw, 0–100),** computed on the anchor cluster or, for an unresolved disagreement, on the telemetry-dominance candidate:

$$S_{\text{raw}} = \underbrace{S_{\text{stability}}}_{\text{30 pt}} + \underbrace{S_{\text{consensus}}}_{\text{25 pt}} + \underbrace{S_{\text{bssid}}}_{\text{20 pt}} + \underbrace{S_{\text{depth}}}_{\text{15 pt}} + \underbrace{S_{\text{precision}}}_{\text{10 pt}}$$

Full BSSID credit still requires a non-hotspot BSSID active on three local dates (`bssid_full_days = 3`, provisional). Consensus uses contributing identities' dominant centroids, not the number of observed hardware IDs. Two browsers on one phone can raise consensus from 12.5 to 25 and duplicate device-days. `HIGH` on `standin` or `mixed` support has not been validated against this inflation. Read `support_basis`, `real_device_count` and `evidence_device_count` together.

*   **Coherence Multiplier (P\_coherence),** where $D_{\text{split}}$ is the maximum distance between supported facility clusters:

$$P_{\text{coherence}} = 
\begin{cases} 
1.0, & \text{if } D_{\text{split}} \le 1000\text{m} \\[1ex]
1.0 - 0.5 \times \left( \frac{D_{\text{split}} - 1000}{1000} \right), & \text{if } 1000\text{m} < D_{\text{split}} \le 2000\text{m} \\[1ex]
0.1, & \text{if } D_{\text{split}} > 2000\text{m}
\end{cases}$$

Full rules are in [Blueprint Section 5](../blueprint/technical_blueprint.md#5-pillar-2-spatialprofiler-logic).
