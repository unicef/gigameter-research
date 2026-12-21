# Data Loading

Every analysis class loads telemetry through `TelemetryLoader`, so all of them see the same columns. The loader:

1. reads one source: a DataFrame, a `.csv` or `.parquet` file, or a SQL template;
2. renames known synonyms to the canonical names, for example `giga_id_school` to `school_id_giga`;
3. merges official pins as `govt_latitude` and `govt_longitude` when the telemetry does not already have them. A ledger build already carries them from its pins snapshot, so the loader keeps them and does not call Delta Sharing;
4. converts UTC timestamps to local time at the facility on every load: a ledger build stores no local time. The operational-hours window is applied later from `SpatialConfig`;
5. in the v0.4 candidate, derives an `evidence_device_key` separately from the required, nullable raw hardware column.

It never fills `detected_latitude` or `detected_longitude` from IP coordinates in `client_info`. Rows without a Wi-Fi location keep null coordinates and are dropped later by the spatial classes.

## Build pins and evidence identity

Resolve a reproducible build with `src.utils.ledger_store.resolve_ledger(iso3, build_id)`. The resolver locates files and parses the manifest. It does **not** verify the contents. For a build-backed audit, verify country, build ID, SHA-256 of the loaded `pins.parquet` bytes and nonzero row count against the manifest **before** preparing or filtering the table. Pass that snapshot as Track 3 `entity_pins`, including schools absent from telemetry. A bare DataFrame does not prove verification; see [FacilityValidator](validator.md).

Slice before recovering identity. Construct the typed key from hardware, otherwise the optional browser, otherwise an isolated `nullrow:` sentinel that contributes no device-days. Reloading must not wrap an existing key again. Within the same window and facility only, a browser-only row may attach to an observed hardware key when the mapping is unique. This never fills `device_id` or supplies another hardware contributor. Do not reuse full-window mappings for early or late analysis.

## Column Contract

Required after canonicalisation:

| Column | Meaning |
| --- | --- |
| `school_id_giga` | Facility identifier (`giga_id_school` is accepted) |
| `device_id` | Observed hardware identifier; nullable and never populated from a browser |
| `detected_latitude`, `detected_longitude` | Google Wi-Fi geolocation result, or null |
| `created_timestamp` | Backend write time of the result (`created_at`, UTC); the closest available proxy for when the test ran |

Added by the loader:

| Column | Meaning |
| --- | --- |
| `govt_latitude`, `govt_longitude` | Official pin, when one is found |
| `evidence_device_key` | Candidate private analytical key with disjoint hardware, browser and missing-identity namespaces |
| `created_timestamp_utc` | Backend `created_timestamp` normalised to UTC before conversion at the school |
| `tz_name` | IANA time zone of the facility |
| `local_created_timestamp`, `local_date`, `local_hour`, `local_day_of_week` | Local time fields |
| `is_weekday` | Monday to Friday |

`is_operational_hours` is not a loader column. `in_operational_hours` applies `SpatialConfig.operational_hours` to `local_hour`. Recompute any pre-existing flag. Do not use `is_weekday` as the workday mask: the candidate includes Saturday for UZB. Use only the school time zone and UTC creation time, never the device clock or IP time zone. C10 time coalescing is excluded; ADR 0015 remains Proposed.

Optional Wi-Fi columns are renamed when present: `detected_bssid` to `detected_wifi_bssid`, `detected_ssid` to `detected_wifi_ssid`, and `detected_wifi_signal` to `wifi_signal_dbm`.

Other optional columns:

| Column | Meaning |
| --- | --- |
| `browser_id` | Fallback for evidence only. An absent column behaves like an all-null column. |
| `offline_synced` | App flag for a result that waited in the offline queue before it was sent. Carried for [ADR 0015](/gigameter-research/adr/0015-test-timestamp-offline-synced-rows/). Before app 2.0.4 it is a default `false`, not a test of queueing |
| `ndt_start_time` | M-Lab server time, in UTC, taken just before the NDT download loop starts. Parsed with its UTC offset; null when absent or unparseable. A value that does not end in `Z` or a `+hh:mm` or `-hh:mm` offset is also null. Carried for [ADR 0015](/gigameter-research/adr/0015-test-timestamp-offline-synced-rows/); local time still comes from `created_timestamp` |

A ledger build also carries `backend_device_id`, `app_instance_id`, `wifi_unavailable_reason`, and `ssid_source`. The loader passes them through unchanged, and no loader or analyzer code reads them.

## TelemetryLoader

::: src.utils.data_loader.TelemetryLoader

## Helper Functions

::: src.utils.data_loader.canonicalize_telemetry_columns

::: src.utils.data_loader.prepare_schools_frame

::: src.utils.timezone_enricher.enrich_telemetry_with_local_time

::: src.utils.timezone_enricher.build_school_timezone_map
