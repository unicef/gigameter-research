# SpatialProfiler

Pillar 2 tags hotspots and mobile BSSIDs, builds fix events and selects at most one anchor per facility. See [Blueprint Section 5](../blueprint/technical_blueprint.md#5-pillar-2-spatialprofiler-logic).

In the v0.4 candidate, pass `country_iso3` even for a frame that already has official pins. The anchor window uses the event's first facility-local hour and effective workdays (Monday–Saturday in UZB, Monday–Friday elsewhere). Rank support by evidence device-days, identities and events. Join mobility classes by `evidence_device_key`, not nullable hardware IDs.

An analytical `ssid_name_match` can resolve competing strategies. It is not sufficient for the nearby-entity correction exemption, which requires matching device-days from actual hardware observations. See [FacilityValidator](validator.md).

::: src.spatial_intelligence.spatial_profiler.SpatialProfiler
    options:
      filters: ["!^_", "!^plot_"]

## Plots

Each returns a `plotly.graph_objects.Figure`.

::: src.spatial_intelligence.spatial_profiler.SpatialProfiler.plot_signal_vs_accuracy_density
    options:
      heading_level: 3

::: src.spatial_intelligence.spatial_profiler.SpatialProfiler.plot_accuracy_ecdf
    options:
      heading_level: 3

::: src.spatial_intelligence.spatial_profiler.SpatialProfiler.plot_daily_coverage
    options:
      heading_level: 3

::: src.spatial_intelligence.spatial_profiler.SpatialProfiler.plot_bssid_temporal_profile
    options:
      heading_level: 3
