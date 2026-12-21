# MobilityAnalyzer

Pillar 1 classifies trajectories from non-carried fix events at all hours. The facility anchor is a later displacement reference, not a classification input. See [Blueprint Section 4](../blueprint/technical_blueprint.md#4-pillar-1-mobilityanalyzer-logic).

In the v0.4 candidate, use `evidence_device_key` for grouping, lookups and drill-downs. Browser-only trajectories keep `device_id` null. Joining on that nullable column would lose or conflate them. `evidence_device_days` counts distinct facility-local dates for an identity; missing-identity sentinels add no support.

::: src.spatial_intelligence.mobility_analyzer.MobilityAnalyzer
    options:
      filters: ["!^_", "!^plot_"]

## Plots

Each returns a `plotly.graph_objects.Figure`.

::: src.spatial_intelligence.mobility_analyzer.MobilityAnalyzer.plot_device_mobility_map
    options:
      heading_level: 3

::: src.spatial_intelligence.mobility_analyzer.MobilityAnalyzer.plot_cluster_calendar
    options:
      heading_level: 3

::: src.spatial_intelligence.mobility_analyzer.MobilityAnalyzer.plot_displacement_timeline
    options:
      heading_level: 3

::: src.spatial_intelligence.mobility_analyzer.MobilityAnalyzer.plot_commuter_time_of_day_scatter
    options:
      heading_level: 3

::: src.spatial_intelligence.mobility_analyzer.MobilityAnalyzer.plot_national_mobility_distribution
    options:
      heading_level: 3
