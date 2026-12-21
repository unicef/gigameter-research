# FacilityValidator

Pillar 3 and the entry point for most analyses: runs the full chain on construction and scores every facility on the three tracks. The rules are in [Blueprint Section 6](../blueprint/technical_blueprint.md#6-facilityvalidator-scoring-tracks), and the output columns in [Section 7](../blueprint/technical_blueprint.md#7-output-schema).

## v0.4 candidate audit

Pass `country_iso3` and use the [verified country snapshot](loading.md#build-pins-and-evidence-identity) for build-backed audits. `entity_pins_source` records origin, not `entity_pins_verified`. An unverified snapshot holds a correction candidate even if the supplied frame appears complete.

Read `run_national_facility_audit()` by facility:

* `distinct_devices` counts hardware across the facility. `real_device_count` counts hardware observed **in the score cluster**. `evidence_device_count` counts distinct evidence identities there. Interpret the score with `support_basis`, including `none` when there is no support.
* `SUBMIT_CORRECTION` requires a `HIGH` mismatch, two or more observed hardware IDs in that cluster and no holds. Check proximity even when analytical attribution is `CONSISTENT`: browser-only SSID support cannot exempt a nearby school.
* `action_hold_reason` is the first applicable [hold](helpers.md#output-values) or null. Read `action_hold_reasons` for overlaps. A held correction becomes `FIELD_VERIFY` (not auto-actionable), without changing the flags, score or tier.
* `pin_offset_advisory` applies to every row in BWA, KEN and LKA. `g2_priority` is independent: two stand-ins sharing at least two local score-cluster dates can raise review priority, never correction eligibility.

::: src.spatial_intelligence.facility_validator.FacilityValidator
    options:
      filters: ["!^_", "!^plot_"]

## Plots

Each returns a `plotly.graph_objects.Figure`.

::: src.spatial_intelligence.facility_validator.FacilityValidator.plot_stationary_facility_percentage
    options:
      heading_level: 3

::: src.spatial_intelligence.facility_validator.FacilityValidator.plot_facility_map
    options:
      heading_level: 3

::: src.spatial_intelligence.facility_validator.FacilityValidator.plot_facility_evidence_timeline
    options:
      heading_level: 3

::: src.spatial_intelligence.facility_validator.FacilityValidator.plot_score_breakdown
    options:
      heading_level: 3

::: src.spatial_intelligence.facility_validator.FacilityValidator.plot_location_triage
    options:
      heading_level: 3

::: src.spatial_intelligence.facility_validator.FacilityValidator.plot_flag_confidence_breakdown
    options:
      heading_level: 3
