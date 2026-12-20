# Python API Overview

The spatial methodology lives in `src.spatial_intelligence`, with data loading in `src.utils`. These pages describe the **v0.4 candidate (C4)**. The generated signatures and docstrings reflect the checked-out source; the candidate contract is not a frozen release.

Code is imported from the repository root, for example `from src.spatial_intelligence.facility_validator import FacilityValidator`. Run notebooks and scripts with the repository root as the working directory.

## Quick Start

`FacilityValidator` runs the whole chain. For an exploratory comparison of analytical flags, resolve the exact build and supply its country pin table. This example passes a plain DataFrame; **it does not verify the snapshot or authorize corrections**.

```python
import pandas as pd

from src.spatial_intelligence.facility_validator import FacilityValidator
from src.utils.ledger_store import resolve_ledger

build = resolve_ledger("UZB", "20261214T161056Z-775def5")
validator = FacilityValidator(
    file_path=build.ledger_path,
    country_iso3=build.iso3,
    entity_pins=pd.read_parquet(build.pins_path),
)

audit = validator.run_national_facility_audit()   # one row per facility
audit["location_verification_flag"].value_counts()

one = validator.evaluate_facility_location_confidence(audit["school_id_giga"].iloc[0])
one["entity_attribution_flag"], one["score_breakdown"]
```

The [candidate audit](../blueprint/technical_blueprint.md#7-output-schema) records `methodology_version`, `code_git_sha`, `config_hash`, `country_iso3` and `effective_workdays`. Pass the country explicitly even if the ledger already includes official pins.

Telemetry can come from three sources; give exactly one:

| Argument | Source |
| --- | --- |
| `telemetry_df` | A pandas DataFrame already in memory |
| `file_path` | A `.csv` or `.parquet` ledger |
| `query_name` and `query_params` | A SQL template under `sql/`, run against the database configured in `.env` |

The ledger carries each school's own pin. Track 3 also needs schools without telemetry, so use the **same build's** `pins.parquet`. Build-backed audits must verify the country, build ID, pin bytes and row count against the manifest before preparing the table. `resolve_ledger` finds files but does not verify them. An unverified audit holds correction candidates with `PINS_INCOMPLETE`; v0.4 replay rejects unverified inputs and never falls back to live Delta. See [Data Loading](loading.md).

## Processing Order

Constructing a `FacilityValidator` runs these steps once. Results are cached, so later calls are cheap.

| Step | Component | What it produces |
| --- | --- | --- |
| 1 | [`TelemetryLoader`](loading.md) | Canonical columns, typed evidence identities, official pins, facility-local time |
| 2 | [`SpatialProfiler`](profiler.md) (on construction) | Fix events with observed and recovered support, hotspot and BSSID mobility tags |
| 3 | [`MobilityAnalyzer`](mobility.md) | One mobility class per evidence identity |
| 4 | [`SpatialProfiler.build_facility_spatial_summary`](profiler.md) | Observation clusters and an anchor when resolved |
| 5 | [`FacilityValidator`](validator.md) | Score and three analytical tracks, then action, overlapping holds and review priority |

The intermediate objects stay available on the validator:

| Attribute | Contents |
| --- | --- |
| `validator.df` | The canonical telemetry frame |
| `validator.valid_geo_df` | Rows with Wi-Fi coordinates (the no-IP rule applied) |
| `validator.spatial_profiler` | The `SpatialProfiler`, with `fix_events` and `build_bssid_profiles()` |
| `validator.mobility_analyzer` | The `MobilityAnalyzer`, with `generate_facility_mobility_report()` for device classes |
| `validator.facility_summary` | One row per facility from anchor selection |
| `validator.config` | The `SpatialConfig` used |

## Changing Settings

All numeric settings live in one [`SpatialConfig`](config.md). To try a different value, derive a copy and pass it in:

```python
from src.spatial_intelligence.config import DEFAULT_CONFIG

config = DEFAULT_CONFIG.with_overrides(anchor_eps_m=200.0)
validator = FacilityValidator(
    file_path=build.ledger_path,
    country_iso3=build.iso3,
    entity_pins=pd.read_parquet(build.pins_path),
    config=config,
)
```

The copy is validated when it is created, and its `config_hash` differs from the default, so its outputs are stamped accordingly. The defaults and their reasons are on the [Parameters](../blueprint/parameters.md) page.

## Using the Components Separately

`MobilityAnalyzer` and `SpatialProfiler` accept the same data arguments as `FacilityValidator` and can be used on their own, for example to study devices without scoring facilities:

```python
from src.spatial_intelligence.mobility_analyzer import MobilityAnalyzer

mobility = MobilityAnalyzer(file_path=build.ledger_path, country_iso3=build.iso3)
devices = mobility.generate_facility_mobility_report()   # one row per evidence identity
```

Run alone, `MobilityAnalyzer` measures displacement against each identity's dominant supported cluster when available. For independent windows, slice before identity recovery and start a new analysis for each slice.

## Plots

Classes also provide Plotly figures used by the research dashboard. They are listed under **Plots** on each class page and return a `plotly.graph_objects.Figure`.
