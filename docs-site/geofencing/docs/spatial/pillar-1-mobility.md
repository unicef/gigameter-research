## Pillar 1: Entity Geofencing & Mobility Trajectory Detection

!!! note "v0.4 candidate (C4)"
    `MobilityAnalyzer` classifies trajectories of evidence identities. A browser stand-in is not proof of a distinct physical device. See [Parameters](../blueprint/parameters.md) for settings.

### 1\. Why This Pillar Exists

In crowdsourced field telemetry, client monitoring software (the GigaMeter application) runs on hardware devices - such as laptops, tablets, desktop PCs, or smartphones - that are inherently susceptible to physical movement.

In real-world deployment scenarios:

*   Teachers or school staff frequently take laptops home during off-hours or weekends.

*   Hardware equipment is occasionally transferred between facilities or regional offices.

*   Users run speedtests while connected to mobile hotspots or in transit.

Assigning every test from a roaming laptop to a school can mix home and school measurements. Pillar 1 describes movement without assuming the school pin is correct. An apparent relocation is a pattern of observations, not confirmation that equipment was transferred.

### 2\. Core Research Objectives

*   **Isolate Trajectories:** Group fix events by a typed `evidence_device_key`. Use observed hardware first and a browser stand-in only when `device_id` is null. Never write the stand-in into the hardware column.

*   **Classify Without a Facility Prior:** A device is classified from its own clusters and dates. It does not depend on the facility centroid, so a wrong centroid cannot make every device look mobile.

*   **Separate Class From Evidence:** Every device reports a mobility class and, separately, `evidence_device_days`.

*   **Classify Mobility:**

    1. `STATIONARY`: One supported cluster with a low noise share.

    2. `COMMUTER`: Two or more supported clusters, with the device switching between them at least `commuter_min_alternations` times.

    3. `RELOCATED`: Two or more supported clusters with fewer switches, consistent with a move followed by a stay.

    4. `HIGH_MOBILITY`: Enough evidence, but no supported cluster, or too much noise.

    5. `INSUFFICIENT_EVIDENCE`: Too few fix events, or fix events on a single day, so no cluster could be supported. Checked first, so a device seen once is not called mobile.

### 3\. Key Analytical Mechanics

*   **Identity recovery:** Attach a browser-only observation to hardware only when that browser maps to exactly one observed hardware ID in the same facility and window. Start early and late windows independently. Missing both IDs? A `nullrow:` sentinel adds no device-days.

*   **Fix events:** Sort by UTC creation time with deterministic observation tie-breaks. Changing school starts a new event, not a new run. Thus an unchanged fix seen under a different associated network at the next school can still be recognised as carried and excluded. See [Blueprint Section 2](../blueprint/technical_blueprint.md#2-evidence-unit-fix-events).

*   **DBSCAN Clustering:** Haversine DBSCAN on non-carried events from all days and hours with `device_eps_m` and `device_min_samples`. Only anchor selection applies the operational window.

*   **Supported Clusters:** A cluster counts only when it spans at least `min_cluster_device_days` days. Single-day excursions become noise.

*   **Dominant Cluster:** The cluster with the most support. Cluster labels such as `0` carry no meaning.

*   **Geofence Audit:** Each device's displacement from a reference point is reported as an audit and never feeds classification. The reference is the facility anchor (Pillar 2) when known, otherwise the device's dominant cluster; `reference_source` says which. See [Blueprint Section 4.3](../blueprint/technical_blueprint.md#43-geofence-audit).
