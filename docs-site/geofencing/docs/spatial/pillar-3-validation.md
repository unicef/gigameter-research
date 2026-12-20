## Pillar 3: Government Data Validation & Administrative Map Auditing

!!! note "v0.4 candidate (C4)"
    `FacilityValidator` evaluates the three tracks before deciding whether a correction can proceed. A hold changes the action, never the analytical flags, score or confidence tier. See [Parameters](../blueprint/parameters.md).

### 1\. Why This Pillar Exists

School registry coordinates may differ from the observed anchor for several reasons:

*   School pins are placed at the center of a village, district office, or capital city rather than on the building.
*   New or relocated facilities are registered with estimated coordinates.

Telemetry can also be misleading: a device may be installed at a home or at another facility. Pillar 3 therefore asks two questions separately: does the government pin match where the telemetry is (Track 1), and is that telemetry attributable to this entity (Track 3)? Hardware reliability (Track 2) never hides either answer.

### 2\. Core Research Objectives

*   **Empirical Displacement:** Haversine distance (D\_govt) between the anchor centroid and the official pin, always reported when both exist.
*   **Multi-Track Decoupling:**
    *   **Track 1 (Pin Agreement):** Distance-band flag plus a separate confidence tier.
    *   **Track 2 (Hardware Integrity):** S\_raw x P\_coherence and hardware anomaly tags.
    *   **Track 3 (Entity Attribution):** Registry name match and nearest other registered entity.
*   **Track 1 Flags:**
    *   `VERIFIED_ACCURATE`: Anchor within `verified_max_m` of the pin. This is a distance band, not independent verification.
    *   `CAMPUS_DISPERSION`: Between `verified_max_m` and `mismatch_min_m`.
    *   `GOVT_PIN_MISMATCH`: Beyond `mismatch_min_m`.
    *   `AMBIGUOUS_MULTI_CLUSTER`: Strategies chose different clusters and no name match resolves them.
    *   `UNSTABLE_MOBILE_ONLY`: No supported anchor cluster.
    *   `NO_GOVT_PIN_AVAILABLE`, `INSUFFICIENT_DATA`.

### 3\. Correction Eligibility

Only a `HIGH` `GOVT_PIN_MISMATCH` with at least two distinct hardware IDs **observed in the score cluster** and no holds can receive `SUBMIT_CORRECTION`. `FIELD_VERIFY` means **not auto-actionable**: an abstention, not a scheduled visit. See [Blueprint Section 6.2](../blueprint/technical_blueprint.md#62-track-1-pin-agreement) for the complete action order.

Check every hold in order. `action_hold_reason` gives the first or null; `action_hold_reasons` retains overlaps.

1. `PINS_INCOMPLETE`: require a verified, nonempty country snapshot, including schools without telemetry. Check the build ID, country, pin-file SHA-256 and row count against the manifest. `entity_pins_source` alone does not establish verification.
2. `COUNTRY_PIN_OFFSET`: the frozen E2 advisory applies in BWA, KEN and LKA. Set `pin_offset_advisory` on every row there. This is a coherent shared discrepancy (cause undetermined); never shift pins. Elsewhere report “not detected”.
3. `OTHER_ENTITY_NEARBY`: another school pin is within `other_entity_radius_m` and matching SSIDs lack the required hardware-observed device-days.
4. `STANDIN_ONLY_SUPPORT`: only by counting stand-ins would the evidence meet the device minimum.
5. `HARDWARE_GATE`: observed hardware falls short, independently of the other holds.

Two stand-ins sharing at least two local score-cluster dates can set `g2_priority` for review, never for submission.

**Example:** Two observed devices support a high-confidence mismatch. Another school's pin is 11.1 m away. All matching SSIDs come from browser-only rows. Analytical Track 3 can report `CONSISTENT`, but the nearby-entity hold still requires `FIELD_VERIFY`. If hardware observations alone support the name match, that hold lifts; the others still apply.

See the [audit example](../blueprint/technical_blueprint.md#7-output-schema) and [correction decision](/gigameter-research/adr/0020-correction-eligibility/).
