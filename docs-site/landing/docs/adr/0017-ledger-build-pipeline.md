# 0017. Ledger build pipeline

- Status: Proposed
- Date: 2026-12-11
- Deciders: Utku Can Ozturk

## Context

Ledgers are CSV exports of `sql/fetch_spatial_confidence_ledger.sql`, pulled by hand per country and already merged with official pins and local time. Their windows, pins, and app versions differ by file, and nothing records how a file was made. The dashboard picks the newest file in each `{ISO3}/` folder by modification time, then loads live Delta pins for Track 3 only, so one run can mix two pin versions ([ADR 0014](0014-pin-ownership.md), open question).

The ledgers now serve the dashboard, notebooks, replays against v0.3, and research runs by agents, on a laptop and on the dashboard host. They need one build command, a recorded provenance, and a layout every consumer resolves the same way.

Settled before this record: the build runs the repository SQL through Trino with parameters filled in, and committed SQL holds no country codes or dates. Trino is reached through a port-forward, configured by `TRINO_HOST`, `TRINO_PORT`, and `TRINO_USER`. The grain is one row per measurement. Storage is Parquet plus a manifest, split by country. Official pins come from Delta Sharing ([ADR 0006](0006-official-pins-delta-sharing.md)), are merged into `govt_latitude` / `govt_longitude` at build time, and are saved as a pins snapshot next to the ledger. App versions start at 2.0.2. The first run covers every country in the GigaMeter database. The app redesign (country index, date range, version filter) is a later change; this layout must serve it. It is recorded in [ADR 0018](0018-dashboard-index-and-run-gated-audits.md).

The work ships as two changes: the **ledger build** and the **ledger consumers**.

## Decision

### Command and source

Add a console script, `gigameter-build-ledger [--country XXX] [--allow-dirty]`, pointing at a module inside `src`. `python -m` on that module also works. Do not add a new package.

Put the Trino client in an optional `build` extra so the dashboard host and the tests do not need it. The build requires `TRINO_HOST`, `TRINO_PORT`, `TRINO_USER`, `GIGAMETER_LEDGER_DIR`, and the existing `API_*` Delta Sharing variables, from the process environment or `.env`. Fail before querying, and name every missing variable.

Read rows through a source interface. Ship one implementation, `TrinoSource`. Tests use a fake source. A Superset source, if ever needed, is a separate implementation that pages in chunks of 100,000 rows. Do not add `--from-csv`.

On the shared cluster, set the Trino `source` to `gigameter-build-ledger` and put the `build_id` in the client tags. Do not retry a failed query; a failed query fails the run.

Allow one build at a time: a `.build.lock` file at the ledger root holds the PID and `build_id`. Report a stale lock; do not break it automatically.

### What a build pulls

Run one all-country query by default and split the result into per-country ledgers locally. `--country` filters that result; it still pulls full history and moves `LATEST` for that country.

Do not take a date window. Every build pulls full history for `app_version >= 2.0.2` (integer-array comparison, [ADR 0009](0009-sql-conventions.md)) up to one cutoff: `created_at <` the build start in UTC. All countries in a run share the cutoff, and the manifest records it as `data_as_of`. Date windows are applied in the app, on `local_date`. Do not add `--since` or `--until`.

Drop rows without detected coordinates in the SQL, as the current query does. Detected coordinates come only from Google Wi-Fi geolocation ([ADR 0007](0007-data-handling-public-repo.md), project rules).

Store raw facts plus pins. Do not store `date`, `tz_name`, any `local_*` column, or `is_operational_hours`. The loader computes local time on every load with the reading code's clock rules ([ADR 0012](0012-time-basis.md)). Keep `bssid_count`: it is the length of `wifi_connections`, which the unnest would otherwise lose, and ambient-scan detection depends on it.

Add five columns to the ledger: `offline_synced`, `backend_device_id`, `app_instance_id`, `wifi_unavailable_reason`, and `ssid_source`. The loader passes every column through unchanged. The Data Loading page lists `offline_synced` as an optional column carried for [ADR 0015](0015-test-timestamp-offline-synced-rows.md); no loader or analyzer code reads the other four. Any change to device identity stays a v0.4 decision. A sixth column, `ndt_start_time`, was added after the benchmark; see Benchmark results. Do not add `detected_location_distance` or `detected_location_is_flagged`.

Write `ledger.parquet` sorted by `created_timestamp`, so date filters in DuckDB and pyarrow can skip row groups.

### Pins

Load each country's pins through the existing `delta_store.load_table(iso3)` path ([ADR 0006](0006-official-pins-delta-sharing.md)). Read the Delta table version with `delta_sharing.get_table_version`, wrapped by the injected Delta store so tests can fake it, immediately before and after the load. If the two differ, retry once, then fail that country. If the server does not report versions, record `null`, set `warnings.pins_version_unavailable`, and warn; the snapshot's sha256 still identifies it.

Save `pins.parquet` with only the school ID, `latitude`, and `longitude`, under Delta's own column names, after `prepare_schools_frame` has accepted the table. It holds every school in the country's Delta table, not only schools with rows.

Handle three failure cases:

1. Delta is unreachable or authentication fails: fail the whole run before writing anything, and leave every `LATEST` unchanged.
2. A country has no Delta table, or its table fails the pins contract: skip that country, keep its previous `LATEST`, build the others, and exit non-zero with a summary that names the skipped countries. Never write a ledger with all-null pins.
3. Some schools in a ledger have no Delta pin: write the ledger with null pins for them, record the school and row counts in the manifest, and warn.

The loader never calls Delta for a built ledger: it sees non-null govt pins and keeps them ([ADR 0014](0014-pin-ownership.md)). Track 3 reads `pins.parquet` from the same build. The app makes no live Delta call. Remove `GIGAMETER_LIVE_PINS`.

### Layout and reruns

Under the ledger root, write one immutable folder per country and build:

```
{ISO3}/
  {build_id}/          # <UTC timestamp>-<git short sha>, never modified after write
    ledger.parquet
    pins.parquet
    manifest.json
  LATEST               # one line: the build_id
```

Write each country to a temporary folder, validate it, rename it into place, and only then replace `LATEST` by atomic rename. A failed or interrupted build leaves the previous `LATEST` intact. A rerun writes a new `build_id`; it never overwrites, appends, or deduplicates. One all-country run shares one `build_id`. Keep every build; do not prune automatically. Name country folders `{ISO3}/`, not `country=XXX/`.

Rebuild every country in full on every run. Do not partition by month unless the benchmark below says so.

### Uncommitted changes

Refuse to build when `sql/` or `src/` has uncommitted changes, unless `--allow-dirty` is passed. A dirty build gets a `build_id` ending in `-dirty`, records `"dirty": true` and a hash of the diff, and never moves `LATEST`. A clean build has no diff hash.

### Manifest

Write one `manifest.json` per country build with:

- `manifest_version`, `build_id`, `country_iso3`, `data_as_of`, `min_app_version`;
- git commit and dirty flag; the SQL file, its sha256, and its parameters;
- source kind, Trino query ID, Trino elapsed time from query statistics, and download time;
- coverage query: SQL file, its sha256, Trino query ID, and Trino elapsed time;
- pins: Delta table version, pull time, row count, sha256, and pin warnings;
- ledger: row count, sha256, declared-schema sha256, and sort key;
- `coverage_by_month`: per `month_utc`, `rows_total`, `rows_with_coords`, `schools_any`, `schools_with_coords`;
- `notes.month_utc`: a fixed sentence saying that `month_utc` is a UTC month for coverage and provenance only;
- warnings (listed below), with the previous `build_id` they compare against, and `pins_version_unavailable`, true exactly when the Delta table version is null;
- versions of Python, pandas, pyarrow, timezonefinder, pytz, delta-sharing, and the Trino client.

Take all four coverage counts from a separate aggregate query with the same filters and the same `data_as_of` cutoff. It counts `rows_total` and `schools_any` without the detected-coordinate filter, and `rows_with_coords` and `schools_with_coords` with it. Do not compute coverage from the ledger; the ledger is checked against it (failure check 9).

Declare the manifest schema in Python, not as a JSON file: `.gitignore` ignores `*.json`, and a committed schema must not be silently untracked. `src/utils/ledger_manifest.py` holds it. Only these fields may be null or absent:

- `delta_table_version` is null when the server does not report versions;
- `previous_build_id`, `rows_vs_previous`, `pins_moved`, `pins_added`, and `pins_removed` are null together on a country's first build, or when its previous build is unreadable;
- the git diff hash is present only on a dirty build.

`month_utc` is a UTC calendar month and a coverage and provenance measure only, never an analysis window. Trino has no facility time-zone cascade, and rows without coordinates cannot be shifted locally, so all four counts share the UTC basis. Every manifest repeats this in `notes.month_utc`. The future index page must label these months as UTC.

### Checks

Cast the frame to a schema declared once in code, then check it. A failure skips that country, keeps its previous `LATEST`, and makes the run exit non-zero.

Fail on:

1. a cast failure, or a missing or extra column against the declared schema (raw Trino dtypes may differ);
2. a duplicate `measurement_id`; do not rely on `wifi_connections` having one entry;
3. any derived column: `date`, `tz_name`, `local_*`, or `is_operational_hours`;
4. a null `detected_latitude` or `detected_longitude`;
5. coordinates outside ±90 latitude or ±180 longitude;
6. an `app_version` below 2.0.2 or not parseable;
7. a null `created_timestamp`, one at or after `data_as_of`, or one without a time zone;
8. an `iso3_code` that differs from the country folder;
9. a ledger row count or distinct-school count, per `month_utc`, that differs from the coverage query's `rows_with_coords` or `schools_with_coords` at the same cutoff. Coordinates backfilled between the two queries are the rare false positive; rerun the build;
10. `pins.parquet` with duplicate school IDs or without its ID, latitude, or longitude columns.

Warn, and record in the manifest, on:

1. schools and rows without a pin, also shown in the app's data banner;
2. rows with a null `device_id` ([ADR 0013](0013-canonical-frame-contract.md));
3. rows with detected coordinates of exactly (0, 0);
4. any drop in row count against the previous `LATEST`;
5. pins that moved more than `PIN_MATCH_M` since the previous build, and schools added to or removed from the snapshot;
6. pins out of range or at exactly (0, 0) in `pins.parquet`;
7. countries with no rows with coordinates: write no folder, and list them in the run summary.

There are no warning thresholds yet. A large drop in row count becomes a failure once the first builds show the normal range. The threshold for schools without a pin is set after the first full build.

### Where consumers find ledgers

Read the root from `GIGAMETER_LEDGER_DIR`, from the process environment or `.env`. When it is unset, fall back to `data/spatial_confidence_ledger` under the repository root, resolved from the package location, not the working directory.

Resolve builds through one module, `src/utils/ledger_store.py`: `resolve_ledger(iso3, build_id=None)` returns the ledger, pins, and manifest paths and the parsed manifest, following `LATEST` unless a `build_id` is given. `list_countries()` returns every `{ISO3}/` with a valid `LATEST`. Never pick a file by modification time. The "no ledgers" error names `GIGAMETER_LEDGER_DIR` and the path it resolved to. Load through `TelemetryLoader.load(file_path=...)` as before ([ADR 0005](0005-canonical-frame-and-loader.md)); the resolver only finds files.

The app lists countries with `list_countries()`, caches by `build_id`, and shows `data_as_of`, `build_id`, and the missing-pin counts from the manifest.

`scripts/replay_versions.py` gains `--build ISO3[@build_id]`, resolved through `ledger_store`. The baseline's and the candidate's Track 3 both read that build's `pins.parquet`, so the two versions compare on the same pins. The live-Delta path behind `--country` is removed, and the report records the `build_id`. The default baseline becomes the `v0.3.2` tag.

Do not migrate the legacy CSV ledgers. After the first full build, move them to an archive folder outside the resolver's view. No recorded replay is known to need them; see Open questions for the v0.3 validation ledger.

### Where the build runs

Build by hand on the laptop with the port-forward up. Push builds to the dashboard host with `scripts/sync_ledgers.sh`: rsync the build folders first, then each `LATEST` in a second pass, so the host never sees a pointer to a folder that has not arrived. The destination comes from `GIGAMETER_SYNC_DEST`, which only that script requires. The script has a dry-run mode that prints both passes without transferring. The dashboard host needs Remote Login (SSH) on and no Delta credentials.

### Benchmark

Run once on the laptop, before this record is accepted. Measure Trino time from query statistics (cursor stats, or `system.runtime.queries` by query ID), and download time separately.

1. Time the largest, the smallest, and one mid-size country individually over 1 week, 1 month, and full history, and extrapolate to all countries. Do not run every per-country query: it is a shared production cluster.
2. Run the all-country full-history query 3 times.
3. Record row counts and Parquet sizes.
4. On the largest country, measure the cost of extracting the NDT `StartTime` (`$["NDTResult.S2C"].LastServerMeasurement.ConnectionInfo.StartTime` in `results`) and its parse success rate by `app_version`.

Partition by month if the full rebuild of every country takes longer than 15 minutes end to end, or the largest ledger exceeds 500 MB in Parquet, or the full rebuild fails often. Otherwise keep full rebuilds without month partitions.

### Benchmark results

Run on 2026-12-14 on the laptop, at commit `54aa36e` with the `ndt_start_time` change uncommitted. Trino time is `elapsedTimeMillis` from the cursor's query statistics. Download time is the wall time from submitting the query to the last row, less the Trino time. Trino streams results while the query runs, so its time includes most of the transfer, and download time stays under 1 s. A per-country run is the all-country query with an outer filter on `iso3_code` and `created_timestamp`. Each window ends at the run's `data_as_of`; 1 month is 30 days. Parquet sizes are the ledger cast to the declared schema, with the country's pins merged, sorted by `created_timestamp`.

Step 1, one country at a time, with `StartTime`:

| Country | Window | Rows | Trino s | Download s | Parquet |
| --- | --- | ---: | ---: | ---: | ---: |
| largest | 1 week | 17,128 | 17.2 | 0.4 | 0.94 MB |
| largest | 1 month | 58,054 | 31.2 | 0.3 | 2.58 MB |
| largest | full history | 383,256 | 230.4 | 0.3 | 12.66 MB |
| smallest | 1 week | 5 | 27.3 | 0.2 | 8 KB |
| smallest | 1 month | 5 | 37.8 | 0.2 | 8 KB |
| smallest | full history | 5 | 131.8 | 0.2 | 8 KB |
| mid-size | 1 week | 58 | 12.4 | 0.2 | 13 KB |
| mid-size | 1 month | 532 | 26.0 | 0.2 | 31 KB |
| mid-size | full history | 4,701 | 99.6 | 0.3 | 184 KB |

Trino time does not follow country size. Every full-history query read the same 5.1 million rows and 765 MB, and every 1-week query 2.5 million rows, because the country filter applies after the scan of `measurements`. Extrapolated, 33 per-country full-history queries would take 33 × 100 to 230 s, about 55 to 127 minutes. The all-country query takes about 2.5 minutes.

Step 2, the all-country full-history query:

| Run | Rows | Trino s | Download s |
| ---: | ---: | ---: | ---: |
| 1 | 913,940 | 143.6 | 0.5 |
| 2 | 913,940 | 154.5 | 0.3 |
| 3 | 913,940 | 130.3 | 0.3 |

Step 3, row counts and sizes, from the dirty build of every country (`20261214T125819Z-54aa36e-dirty`):

| Measure | Value |
| --- | --- |
| Countries built | 33; 3 more have no rows with coordinates |
| Rows | 913,971 |
| Parquet, all ledgers | 35.4 MB |
| Largest ledger | 383,279 rows, 12.7 MB |
| Smallest ledger | 4 rows, 8 KB |
| End to end | 651 s: ledger query 143 s, coverage query 38 s, then about 470 s, almost all of it Delta Sharing pins loads |

Step 4, `StartTime` on the largest country. The cost is the same query with and without the extraction, run twice each, alternating:

| Query | Trino s, run 1 | Trino s, run 2 | Trino CPU s, mean | Processed |
| --- | ---: | ---: | ---: | ---: |
| without `StartTime` | 46.1 | 41.2 | 28.3 | 751 MB |
| with `StartTime` | 121.1 | 114.9 | 80.8 | 765 MB |

Presence, parse rate, and offsets by `app_version`, on the ledger's rows. Lag is `created_timestamp` minus `ndt_start_time`:

| app_version | Rows | Raw string present | Parsed | Offsets | Lag median s | Lag p95 s | Lag p99 s |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| 2.0.2 | 162,750 | 5.3% | 5.3% | `Z` | 23.3 | 33.2 | 53.9 |
| 2.0.3 | 215,920 | 57.6% | 57.6% | `Z` | 26.0 | 43.3 | 1,676.2 |
| 2.0.4 | 4,603 | 55.3% | 55.3% | `Z` | 24.5 | 31.8 | 52.3 |
| all | 383,273 | 35.4% | 35.4% | `Z` | 25.9 | 41.7 | 1,433.4 |

Every raw string parsed, and no lag is negative. A row without `StartTime` has a `ConnectionInfo` with `Client`, `Server`, and `UUID` but no `StartTime` key; 31 rows on 2.0.4 have no `ConnectionInfo`. The gap is in the M-Lab result, not in the path or the parse.

Partitioning: keep full rebuilds without month partitions. No trigger fires. The full rebuild of every country took 651 s, under 15 minutes. The largest ledger is 12.7 MB, far under 500 MB. No benchmark or build query failed on the cluster. Month partitions would not shorten the slowest part, the pins loads. The margin is about 4 minutes, and the same query varied by up to 2× between runs (115 to 230 s for the largest country), so recheck the end-to-end time on each manual build.

`StartTime`: the ledger carries it as `ndt_start_time`, `timestamp(us, UTC)`, nullable, next to `offline_synced`. The SQL extracts the string once per measurement, before the BSSID unnest, parses it with its own offset, converts it to UTC, and rounds it to the microsecond. A missing or unparseable value is null. A string that does not end in `Z` or a `+hh:mm` or `-hh:mm` offset is also null, so no value takes the session time zone. The loader passes it through, and nothing reads it. Local time still comes from `created_timestamp` ([ADR 0012](0012-time-basis.md)). Using it as the test time stays a v0.4 decision ([ADR 0015](0015-test-timestamp-offline-synced-rows.md)). The extraction adds about 75 s of Trino time per build, for parsing `results`. That is accepted because the build stays under 15 minutes.

### Definition of done

The ledger build is mergeable when:

1. The command builds every country with rows with coordinates and a Delta table, from one all-country query, and the run summary lists every skipped country with its reason.
2. The manifest validates against the Python-declared manifest schema in a test; every field is non-null except the documented nullable ones.
3. Every failure check has a test that triggers it, and every warning has a test that records it.
4. A build that fails midway leaves `LATEST` and the previous build unchanged; a dirty build gets a `-dirty` `build_id` and never moves `LATEST`; a held lock blocks a second build.
5. `ledger_store` resolves a build by `LATEST` or `build_id`, lists countries with a valid `LATEST`, and its errors name `GIGAMETER_LEDGER_DIR` and the resolved path, all under test.
6. Tests run offline with a fake source and a fake Delta store, on synthetic fixtures, with environment variables injected and `.env` never read, on Python 3.11 and Python 3.14, both with pandas 3 ([ADR 0010](0010-python-and-dependencies.md)).

The ledger consumers are mergeable when:

1. The app reads a build as-is through `ledger_store` and `TelemetryLoader`; Track 3 uses that build's `pins.parquet`; a test proves no Delta client is constructed; `GIGAMETER_LIVE_PINS` is gone; the banner shows `data_as_of`, `build_id`, and the missing-pin counts, including a test with some schools missing pins; `tests/test_dashboard.py` uses a build-layout fixture.
2. `replay_versions.py --build` works, with the default baseline at `v0.3.2`.
3. `scripts/sync_ledgers.sh` exists, and a dry-run test verifies that build folders go in the first pass and every `LATEST` only in the second.
4. Docs are updated in the same change: the Data Loading column table (`offline_synced`, the new columns, `date` gone), `.cursor/rules/streamlit-ui.mdc`, the deploy README (Remote Login, no Delta credentials), README Configuration, a pointer from ADR 0014's open question to this record, and ADR 0006's outdated mixed-pin note. There is no Research Log entry and no `mike` bump: the method does not change.

Rollout, after the ledger consumers merge:

1. Run the benchmark and add the partition and `StartTime` decisions here. Done on 2026-12-14; see Benchmark results.
2. Run the first full real build; its warning counts set the first thresholds.
3. Replay a real build against `v0.3.2`, with outputs outside the repository.
4. Archive the legacy CSVs, sync the dashboard host, confirm it shows the new build, and move this record to Accepted.

## Consequences

Full rebuilds keep pins consistent within a ledger: every row carries the same snapshot. Incremental month pulls would leave old months on old pins, the mixed-version problem of ADR 0014 inside one ledger. Full rebuilds also pick up coordinates backfilled onto old rows, which an append-only pull would miss.

ADR 0014's open question is resolved for built ledgers: Track 3 and Tracks 1 and 2 read the same snapshot, and the dashboard makes no live Delta call. ADR 0006's note that one dashboard run can mix two pin versions no longer applies to the dashboard. ADR 0014 and ADR 0006 are edited with the ledger consumers.

A v0.3 replay and a later version read the same build and each applies its own clock. Local-time differences between runs are traced through the timezonefinder and pytz versions in the manifest.

2.0.2 rows have no coordinates from October 2026 on, likely because the geolocation backfill was run manually once and never scheduled (Utku's belief, not confirmed), so coverage for countries still on 2.0.2 is understated until it is rerun.

`detected_location_distance` and `detected_location_is_flagged` are, per Utku, a backend fixed-threshold distance to the govt coordinates. That is redundant with `govt_displacement_m`, so they stay out of the ledger.

`offline_synced` is a default `false`, not null, on 2.0.2 and 2.0.3. It says nothing about queueing before 2.0.4, which leaves the NDT `StartTime` as possibly the only real test time for those versions.

A month shift between UTC and facility-local time affects only rows near month boundaries. The estimate is under 1% of rows; it is unmeasured.

Data handling ([ADR 0007](0007-data-handling-public-repo.md)) is unchanged. Ledgers, pins snapshots, and manifests stay on the laptop and the dashboard host. Tests use synthetic fixtures. Docs show manifests with `XXX` and no real IDs. The relaxation proposed in [ADR 0019](0019-data-handling-tiers.md) would allow school IDs and coordinates already public on Giga Maps, per-country aggregate statistics, and ledger country codes, so a ledger filename may show a real country code. It would matter for `pins.parquet` excerpts and worked examples.

## Alternatives considered

Keeping rows without coordinates. Rejected: the largest country grows about 15 times, and the manifest's coverage counts serve the coverage use.

Month partitions with incremental pulls. Rejected unless the benchmark fails, for the pin-consistency and backfill reasons above.

Storing local time in the ledger. Rejected: it bakes the clock method into data, so a v0.3 replay of a later build would use the later clock.

Keeping `GIGAMETER_LIVE_PINS` as opt-in. Rejected: it keeps the mixed-version path and a Delta client in the UI. Fresh pins are a rebuild away.

Running the per-country query once per country. Rejected as the default: each query rescans `measurements`.

Calling `delta_sharing.load_as_pandas(url, version=v)` directly. Rejected for now: it bypasses the gigaspatial path of ADR 0006.

Saving the full Delta table as the snapshot. Rejected: its schema is outside our control, and it puts more school data on two machines.

Keeping `--since` / `--until` as debug filters, and keeping `--from-csv`. Rejected: both break the rule that every build under `LATEST` is full history from one executed query.

A scheduled build on the dashboard host now. Rejected: the cluster login is interactive (see Open questions).

## Open questions

Pins load one country at a time and take most of a full build; revisit parallel loading if a full build exceeds about 12 minutes.

Automation, in order of preference:

1. A Kubernetes CronJob in the cluster (suggested by the data team), running the build against the Trino service directly and writing builds to cluster storage, with the dashboard host pulling. Needs data team buy-in.
2. A service principal or workload identity for a scheduled build elsewhere.
3. launchd on the dashboard host, relying on a cached interactive cluster login. Least preferred.

Add `version=` support to gigaspatial's `load_table` upstream, then switch to exact version pinning of the pins snapshot.

Warning thresholds: schools without a pin, and the drop in row count that becomes a failure. Set after the first full build.

The v0.3 validation ledger (one country, June to mid-August 2026, 9,189 rows, 245 devices, 165 facilities, 541 BSSIDs) is not among the local files. It was a temporary file outside the repository that no longer exists, so the published v0.3 replay cannot be reproduced from a local file, and no sha256 can be recorded.

The UTC-to-local month shift is estimated, not measured. Measure it on the first build.

Backend `device_id` (stored as `backend_device_id`) and `app_instance_id` may fill rows with a null `device_hardware_id`. That is a v0.4 decision.

## Evidence

- `sql/fetch_spatial_confidence_ledger.sql` and `fetch_spatial_confidence_ledger_all.sql`: `LEFT JOIN UNNEST(wifi_array)`, `date` as a UTC day, `detected_latitude IS NOT NULL`, integer-array version comparison.
- `src/utils/data_loader.py`: `_clock_is_complete`, `_merge_school_pins` (keeps non-null govt pins without calling Delta), `prepare_schools_frame`, `PIN_MATCH_M`. `src/spatial_intelligence/facility_validator.py`: `entity_pins` accepts the school ID, `latitude`, and `longitude` and runs them through `prepare_schools_frame`.
- `app.py`: `discover_ledgers` picks the newest file by modification time; `LIVE_PINS_DEFAULT` and `load_live_pins`.
- `scripts/replay_versions.py`: `--ledger`, `--country` sets `load_entity_pins=True`, `DEFAULT_BASELINE_REF = "66d9596"`. `src/` and `sql/` are identical at `v0.3.2` and at the head of this branch.
- `pyproject.toml`: the package is `src`; no Trino client dependency.
- `.gitignore`: `.env`, `data/`, `*.parquet`, `*.json`, and `.scratch/` are ignored; `.env` has never been tracked.
- `delta-sharing` 1.2.0: `get_table_version(url)` and `load_as_pandas(url, version=...)`. gigaspatial `load_table` takes neither.
- Cluster access goes through an interactive cluster login and a port-forward; the login's lifetime is set by the tenant (external, not verifiable here).
- No notebook, tab, `src/`, `tests/`, or `scripts/` file reads the SQL `date` column (checked 2026-12-10).
- Trino, 2026-12-10, `source = 'DailyCheckApp'`, all countries, all time:

  ```sql
  SELECT app_version, COUNT(*) AS measurements,
         COUNT(detected_latitude) AS with_detected_latitude,
         ROUND(100.0 * COUNT(detected_latitude) / COUNT(*), 1) AS pct_detected,
         CAST(MIN(created_at) AS DATE) AS first_created,
         CAST(MAX(created_at) AS DATE) AS last_created
  FROM gigameter_production_db.public.measurements
  WHERE source = 'DailyCheckApp'
  GROUP BY app_version
  ORDER BY TRY(TRANSFORM(SPLIT(REGEXP_EXTRACT(app_version, '^[0-9]+(\.[0-9]+)*'), '.'),
           x -> CAST(x AS INTEGER))) NULLS FIRST, app_version
  ```

  | app_version | measurements | with detected_latitude | % |
  | --- | ---: | ---: | ---: |
  | null | 103,588 | 0 | 0.0 |
  | 1.0.0 to 1.0.10 | 1,684,476 | 0 | 0.0 |
  | 2.0.0 | 153,317 | 0 | 0.0 |
  | 2.0.1 | 765,148 | 0 | 0.0 |
  | 2.0.2 | 5,874,694 | 269,396 | 4.6 |
  | 2.0.3 | 1,682,647 | 624,107 | 37.1 |
  | 2.0.4 | 15,046 | 5,596 | 37.2 |

- Trino, 2026-12-10, external to the repository:
  - 2.0.2 rows had coordinates on 3–6% of rows per month from November 2025 to May 2026, 0.3% in September 2026, and 0% from October 2026.
  - About 0.1–0.6% of rows per version are written more than a day after the device timestamp.
  - Since November 2025, no row's `id` is beyond the first `id` of the next `created_at` month, so no row is inserted with a past `created_at`.
  - On 2.0.2 and later, `wifi_connections` has 0 or 1 entries: 5,417,207 and 2,155,189 rows, none with more.
  - The largest country's full-history ledger runs in 23 s on the Trino side: 369,977 rows, 369,977 distinct `measurement_id`. 35 countries have rows on 2.0.2 or later; 3 have no rows with coordinates.
  - On rows with coordinates: backend `device_id` never equals `device_hardware_id`. `offline_synced` is non-null on every row and true only on 2.0.4 (40 rows). `wifi_unavailable_reason` and `ssid_source` appear only on 2.0.4.
- Local files, checked 2026-12-10–11: the four summer-2026 CSV ledgers, loaded through the v0.3.2 `TelemetryLoader`, have 8,395 to 45,121 rows. No CSV or Parquet file under `data/` or the repository root matches 9,189 rows and 245 devices. The validation file was a temporary file outside the repository that no longer exists.
- Related: [ADR 0003](0003-versioning-and-freeze.md), [ADR 0005](0005-canonical-frame-and-loader.md), [ADR 0006](0006-official-pins-delta-sharing.md), [ADR 0007](0007-data-handling-public-repo.md), [ADR 0009](0009-sql-conventions.md), [ADR 0012](0012-time-basis.md), [ADR 0013](0013-canonical-frame-contract.md), [ADR 0014](0014-pin-ownership.md), [ADR 0015](0015-test-timestamp-offline-synced-rows.md).
