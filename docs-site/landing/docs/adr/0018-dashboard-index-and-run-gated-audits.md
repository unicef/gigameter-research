# 0018. Dashboard: country index and Run-gated audits

- Status: Proposed
- Date: 2026-12-12
- Deciders: Utku Can Ozturk

## Context

The dashboard was one page: a country picker in the sidebar, an audit built as soon as a country opened, and four tabs. [ADR 0017](0017-ledger-build-pipeline.md) left the redesign (country index, date range, version filter) to a later change and laid out builds to serve it: one immutable build per country behind `LATEST`, a manifest with coverage counts per `month_utc`, and date windows applied in the app on `local_date`.

The ledger root now holds about 32 countries. Loading even the largest ledger is cheap, but its audit is not. Measured on the laptop on the LATEST builds: the largest ledger has 376,285 rows, loads with local time in 0.2 s and about 170 MB, and takes 165 s to audit with about 375 MB more peak memory. The second-largest takes 96 s. Changing the device geofence radius afterwards takes 5 to 14 s.

The cached validator is shared by every session, and the geofence slider used to set its radius on every rerun, so two users with different radii could see each other's value.

## Decision

### Pages and gate

Split the dashboard into two pages with `st.navigation`, shown at the top: the **country coverage index** (the default page) and the **country audit**. Keep the password gate in `app.py`, before navigation, so nothing renders until the user is signed in. Put each page in its own file under `views/`, so `AppTest.switch_page` reaches it. Pages share loaders through `views/common.py`, never by importing `app.py`.

Read only `LATEST`. There is no build picker in the app; a pinned build stays a notebook and replay concern through `resolve_ledger(iso3, build_id)`.

### Country coverage index

Read each country's `LATEST` manifest only; the page reads no ledger. Show `data_as_of` under the title, a summary strip, and one row per country: rows with coordinates, all rows, coordinate coverage, schools with coordinates and schools with any row for the peak month and the latest month, pins, the first and last `month_utc`, warning counts, `data_as_of`, `build_id`, and whether the country's full-build audit is cached for the session's configuration. Split the columns into three views, Overview, Data health, and Provenance, each narrow enough to read on a desktop screen without scrolling sideways. Overview sums up the warnings in one flag column. Label every month as UTC.

Show schools for the peak and latest month, not a total: the manifest counts schools per month, so the distinct count over the whole build cannot be derived from it. Do not change the manifest schema for this.

Treat every three-letter upper-case folder as a country. A folder whose `LATEST`, build, or manifest cannot be read, or whose manifest names another country or build, becomes a status row with the reason, listed in one warning above the table. Stop the page only when the root is missing or no country is readable. Do not validate manifests against the JSON Schema in the app: `jsonschema` is a development dependency.

Open a country from the launcher above the table, a searchable list of readable countries that marks cached audits, or by selecting its row: either switches to the audit with `?country=QQA`. Do not use link columns: a new browser tab is a new session and asks for the password again. The audit's country picker is bound to that query parameter, so the URL is a deep link.

### Country audit

Opening a country loads its ledger and shows the build at once: the manifest banner, the build's row, facility, and device counts, its local date span, and the app versions with their row counts. Do not build the audit on open. Build it on **Run**, unless the same audit is already cached, in which case show it at once.

Stage the facility-local date range, the app versions, and the calibration overrides in one sidebar panel that reruns on its own, so it can say live whether its settings differ from the audit shown. Run commits them. Disable Run when the date range is half picked, no version is selected, the slice has no rows, or the overrides are invalid. On a single-day build, disable the date input. Sort versions numerically; a null `app_version`, which the build rejects, would appear as `(missing)`.

Key a **Slice** by its first and last local date and its versions, or by nothing when it covers the whole **Build**. That one key selects the cached audit and decides the orange `Filtered slice` badge. Apply the slice to the loaded ledger before `FacilityValidator`, so every tab sees the same rows. Label the banner's missing-pin counts as whole-build counts.

Switching country, or a new `build_id` for the same country, resets the date range and versions to the whole build, keeps the active overrides, and drops unsaved edits.

### Audit cache

Keep built audits in one process-wide `AuditCache` with two pools that each drop their least recently used entry: full-build audits, 4 entries expiring after 12 h unused, and slices, 2 entries expiring after 2 h unused. A slice never evicts a full-build audit. Sessions store only the audit key. When the audit has been evicted, the page returns to its pre-run state.

Build one audit at a time behind one build lock, with double-checked locking: look in the cache, take the build lock, look again, then build. Guard the pools with a separate short lock that is never held while building, so a rerun on a cached audit never waits for another session's build. A builder that raises stores nothing.

### Geofence radius

Keep the geofence slider live, outside Run. Give each audit a lock, and hold it while setting the radius and rendering the facility inspector or device mobility tab, the two that read it. The ledger governance and national audit tabs do not take it.

## Consequences

The index opens without reading any ledger. A country opens in about a second; only Run, or a cache miss after Run, costs the full audit time. With 16 GB or more on the dashboard host, the worst case is six large audits cached, about 2.4 GB, plus one build at a time.

Clicks during a build take effect when it finishes. A second user who clicks Run waits for the first build. Two users holding different geofence radii take turns, and each tab render can rebuild the device report.

The methodology, `SpatialConfig`, and the manifest schema do not change, so there is no Research Log entry, no Parameters page change, and no `mike` bump ([ADR 0003](0003-versioning-and-freeze.md)).

## Alternatives considered

Building the audit as soon as a country opens. Rejected: it blocks the page for minutes on the largest builds, and browsing countries would fill the cache.

Two `st.cache_resource` functions, one per pool. Rejected: Streamlit cannot report whether an entry is cached without computing it, so a cached audit could not be shown without Run.

A `st.form` for the staged settings. Rejected: a form returns values only on submit, so it cannot say that its settings differ from the audit shown.

Putting the geofence radius in the audit key. Rejected: every radius change would cost a full audit, while the radius changes only the device mobility results.

A build picker. Rejected: the app follows `LATEST`; pinned builds belong to replays and notebooks.

## Evidence

- `app.py`: the password gate runs before `st.navigation`.
- `views/coverage_index.py`, `views/country_audit.py`, `views/common.py`: the pages, the cached loaders, `audit_key`, and `build_audit`.
- `src/utils/dashboard_data.py`: `scan_countries`, `country_figures`, `index_frame`, `index_summary`, `build_facets`, `slice_key`, `slice_problem`, `apply_slice`.
- `src/utils/audit_cache.py`: `AuditCache`, `PoolLimits`.
- `tests/test_dashboard_data.py`, `tests/test_audit_cache.py`, `tests/test_dashboard.py`: synthetic `QQA` and `QQB` builds.
- `src/spatial_intelligence/mobility_analyzer.py`: `set_geofence_radius` changes the analyzer's config and clears its cache.
- Streamlit 1.68: `AppTest.switch_page` accepts only page files; `st.cache_resource` exposes no lookup without computing; widgets accept `bind="query-params"`.
- Timings and memory: measured on the laptop on 2026-12-11 on the two largest LATEST builds; external to the repository and not reproducible from it.
- Related: [ADR 0003](0003-versioning-and-freeze.md), [ADR 0007](0007-data-handling-public-repo.md), [ADR 0012](0012-time-basis.md), [ADR 0017](0017-ledger-build-pipeline.md).
