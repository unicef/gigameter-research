# Configuration

`SpatialConfig` is immutable for the duration of a run. The [Parameters](../blueprint/parameters.md) page lists the v0.4 candidate defaults, their status and the evidence behind them. Inspect `DEFAULT_CONFIG` in the version you import; a frozen Python object is not a release freeze.

```python
from src.spatial_intelligence.config import DEFAULT_CONFIG

custom = DEFAULT_CONFIG.with_overrides(device_eps_m=200.0)
custom.provenance()
```

`with_overrides` returns a new config and checks it: contradictory settings, such as `verified_max_m` not below `mismatch_min_m`, raise `ValueError`.

## Candidate provenance

The v0.4 audit stamps `methodology_version = "0.4"`, `config_hash` and `code_git_sha` separately. The hash covers the canonical immutable settings, including:

* `workdays_by_country`: provisional, empirically derived operational workdays for UZB (Monday–Saturday); use `workdays` (Monday–Friday) elsewhere. Record `country_iso3` and `effective_workdays` on the row. The same table hash can yield different workdays by country.
* `pin_offset_hold_countries`: BWA, KEN and LKA. This advisory table is not recomputed per build.
* `min_correction_real_devices = 2`: distinct observed hardware IDs in the score cluster. `g2_min_shared_days = 2` affects review priority only.
* `bssid_full_days = 3`: the provisional full-credit requirement for a non-hotspot BSSID.

The hash does not verify input snapshots or identify the code revision. See [ADR 0022](/gigameter-research/adr/0022-provenance-and-freeze-gate/) for replay provenance.

## Strategy Names

Values accepted in `strategies`:

| Constant | Value |
| --- | --- |
| `STRATEGY_GOVT_PROXIMITY` | `govt_proximity_anchor` |
| `STRATEGY_TELEMETRY_DOMINANCE` | `telemetry_dominance` |
| `STRATEGY_STATIONARY_FIRST` | `stationary_first` |

The default runs the first two and reports whether they agree ([Blueprint Section 5.4](../blueprint/technical_blueprint.md#54-strategy-candidates-agreement)). Strategies are passed as these strings, for example `FacilityValidator(..., strategies=["govt_proximity_anchor", "stationary_first"])`. The same names are available as an enum; pass a member's `.value`, not the member itself:

::: src.spatial_intelligence.spatial_profiler.ClusterResolutionStrategy
    options:
      heading_level: 3
      show_if_no_docstring: true

## SpatialConfig

The generated reference below reflects the checked-out source.

::: src.spatial_intelligence.config.SpatialConfig
    options:
      show_if_no_docstring: true

::: src.spatial_intelligence.config.in_operational_hours
    options:
      show_if_no_docstring: true
