# GigaMeter Research

Research code for [GigaMeter](https://github.com/unicef/project-connect-daily-check-app) (the Daily Check App), UNICEF Giga's application that monitors internet connectivity in schools, health facilities, and refugee camps. The repository turns GigaMeter telemetry into evidence about where facilities are, how their monitoring devices behave, and how well they are connected.

**Documentation:** [unicef.github.io/gigameter-research](https://unicef.github.io/gigameter-research/) holds the landing index, ADRs, and per-track sites. The [Geofencing docs](https://unicef.github.io/gigameter-research/geofencing/latest/) hold the methodology, research log, and Python API reference, and are the source of truth for how every result is computed.

**Current version:** v0.4 of the spatial methodology (`geofencing-v0.4.0`).

## Research Areas

| Area | Status |
| --- | --- |
| Spatial geofencing and location validation | Implemented (v0.4) |
| Outages and connectivity | Research in progress |
| Network diagnostics and routing | Research in progress |

### Spatial geofencing (v0.4)

Each GigaMeter speedtest carries a Wi-Fi geolocation result. The spatial methodology uses these readings to answer three questions per facility:

1. **Location truth:** Where is the facility, and how far is it from the official government pin? Each facility gets a distance flag, a confidence tier, and a recommended action such as `FIELD_VERIFY` or `SUBMIT_CORRECTION`.
2. **Hardware integrity:** Are the monitoring devices fixed installations, or laptops and hotspots that move?
3. **Entity attribution:** Is the telemetry plausibly from the registered facility, rather than a neighbour or a staff member's home?

The three answers are reported separately and never merged into one flag. The method is described in the [Blueprint](https://unicef.github.io/gigameter-research/geofencing/latest/blueprint/technical_blueprint/), its settings on the [Parameters](https://unicef.github.io/gigameter-research/geofencing/latest/blueprint/parameters/) page, and its validation in the [Research Log](https://unicef.github.io/gigameter-research/geofencing/latest/blueprint/research-log/).

## Repository Layout

| Path | Contents |
| --- | --- |
| `src/spatial_intelligence/` | The spatial methodology: configuration, fix events, device mobility, facility anchors, and scoring |
| `src/utils/` | Telemetry loading, local-time enrichment, the ledger build, and the ledger store |
| `sql/` | Queries that build telemetry ledgers from the GigaMeter database |
| `app.py`, `views/`, `tabs/` | Streamlit research dashboard |
| `scripts/` | Research tools, such as replaying two methodology versions on one build, and syncing builds to the dashboard host |
| `tests/` | Test suite |
| `docs-site/` | Per-track MkDocs documentation sites (`landing`, `geofencing`, `outage`, `routing`); `docs/adr` and `docs/api` symlink into it |

## Installation

Python 3.11 or newer is required.

```bash
git clone git@github.com:unicef/gigameter-research.git
cd gigameter-research
pip install -e ".[dashboard,docs,dev]"
```

The extras are optional: `dashboard` adds Streamlit, `docs` adds MkDocs and `mike`, `dev` adds pytest, and `build` adds the Trino and Delta Sharing clients for [ledger builds](#ledger-builds). Code is imported from the repository root, for example `from src.spatial_intelligence.facility_validator import FacilityValidator`.

## Configuration

Analyses on a ledger build need no credentials. Credentials are needed only to build ledgers, to run the SQL templates, or to load official pins from Delta Sharing in library code. Settings are read from the process environment or a `.env` file in the repository root. Never commit it.

| Variable | Needed for |
| --- | --- |
| `GIGAMETER_LEDGER_DIR` | The ledger root: builds are written there, and the dashboard, notebooks, and replays read from it. Required by the build; elsewhere it defaults to `data/spatial_confidence_ledger` under the repository |
| `TRINO_HOST`, `TRINO_PORT`, `TRINO_USER` | Building ledgers, through the Trino port-forward |
| `API_PROFILE_FILE_PATH`, `API_SHARE_NAME`, `API_SCHEMA_NAME` | Building ledgers, and loading official facility pins from Delta Sharing in library code (`country_iso3=...`) |
| `GIGAMETER_SYNC_DEST` | `scripts/sync_ledgers.sh` only: the dashboard host's ledger root as an rsync destination. Read from the process environment, never from `.env` |
| `DB_CONFIG` | Running the SQL templates in `sql/` (`query_name=...`) |

The dashboard needs only `GIGAMETER_LEDGER_DIR`. It takes official pins from each build's pins snapshot, so the dashboard host needs no Delta Sharing credentials.

### Ledger builds

A build needs the `build` extra and the Trino port-forward:

```bash
pip install -e ".[build]"
gigameter-build-ledger                  # every country, from one all-country query
gigameter-build-ledger --country XXX    # one country, still full history
```

`python -m src.utils.ledger_build` runs the same command. Each run writes one immutable build per country, `{ISO3}/{build_id}/` with `ledger.parquet`, `pins.parquet`, and `manifest.json`, and moves the country's `LATEST` only after the build passes its checks. Uncommitted changes in `sql/` or `src/` stop the build unless `--allow-dirty` is passed; a dirty build gets a `-dirty` `build_id` and never becomes `LATEST`. The run summary names every country it skipped or failed, with the reason, and the command exits non-zero when any country fails. The design is in [ADR 0017](docs-site/landing/docs/adr/0017-ledger-build-pipeline.md).

## Quick Start

```python
from src.spatial_intelligence.facility_validator import FacilityValidator
from src.spatial_intelligence.snapshots import verified_pins
from src.utils.ledger_store import resolve_ledger

build = resolve_ledger("XXX")   # the country's LATEST build; resolve_ledger("XXX", build_id) pins one
validator = FacilityValidator(
    file_path=build.ledger_path,
    country_iso3=build.iso3,
    entity_pins=verified_pins(build, build.iso3),   # verifies pins snapshot against build manifest
    entity_pins_verified=True,
)
audit = validator.run_national_facility_audit()   # one row per facility
audit["location_verification_flag"].value_counts()
```

A ledger is one country's measurements with Wi-Fi coordinates, written by a [ledger build](#ledger-builds) together with its pins snapshot and manifest. Find builds through `src.utils.ledger_store`, never by file date, and pass `country_iso3` explicitly so country workdays and pin-offset holds apply. Passing an unverified pin DataFrame still runs analytical flags, but holds correction candidates with `PINS_INCOMPLETE`. Telemetry can also be passed as a DataFrame or fetched with a SQL template. The [API overview](https://unicef.github.io/gigameter-research/geofencing/latest/api/) explains the inputs, the processing order, and how to change settings, and the output columns are listed in [Blueprint Section 7](https://unicef.github.io/gigameter-research/geofencing/latest/blueprint/technical_blueprint/#7-output-schema).

## Research Dashboard

```bash
streamlit run app.py
```

The dashboard reads each country's `LATEST` build from `GIGAMETER_LEDGER_DIR` as it is, runs every track on that build's pins, and shows the build's `data_as_of`, `build_id`, and the schools and rows without a pin. It makes no Delta Sharing call. It has two pages:

* **Country coverage index**: one row per country from its build manifest, with coverage, pins, warnings, and whether its audit is cached. Select a row to open the country.
* **Country audit**: pick facility-local dates and app versions, then click **Run**. An uncached audit of the largest builds takes a few minutes; a cached one shows at once. A run that narrows the build is marked **Filtered slice**. It has four tabs: ledger governance, national audit, facility inspector, and device mobility.

It is built to inspect research results, not to act on them, so it has no export or correction features.

## Data Handling

Ledgers and audit outputs contain facility and device identifiers.

* `data/`, CSV, and Parquet files are gitignored. Keep ledgers and analysis outputs out of the repository. Ledger builds stay on the laptop and the dashboard host.
* What may appear in this public repo, its docs, and its issues follows two tiers ([ADR 0019](docs/adr/0019-data-handling-tiers.md), Proposed). Public: Giga Maps registry fields as Giga Maps publishes them, per-school findings, per-country aggregate statistics, plain SHA-256 hashes of `device_id`, `browser_id`, SSID, and BSSID, and cluster or anchor coordinates within the geofence radius of the official pin. Private, never leaving `data/`, the ledger builds, and the dashboard host: raw `device_id`, `browser_id`, SSID, and BSSID, IP addresses in any form (a hashed IPv4 address is easy to reverse), measured device coordinates, and cluster or anchor coordinates outside the geofence radius. No full datasets go in the repo; a small excerpt is fine once private fields are removed, hashed where allowed, or replaced with synthetic values.
* Facility locations come only from the Wi-Fi geolocation result (`detected_latitude`, `detected_longitude`). The coarse IP location in `client_info` is never used as a facility position.

## Development

```bash
pytest                              # test suite
scripts/docs.sh build-all           # strict build of every site into site/
scripts/docs.sh serve-landing       # preview one site (also serve-geofencing, serve-outage, serve-routing)
```

A test fails when a public class or function is missing from the API reference, so new code needs a docstring and an entry in `docs/api/` (a symlink to `docs-site/geofencing/docs/api/`). Pull requests and pushes to `main` run `.github/workflows/ci.yml` (`git diff --check`, `pytest -q`, and strict MkDocs builds for all four sites); publishing to `gh-pages` remains manual.

**Versioning.** The landing site is unversioned. Geofencing is published per minor version with `mike` under its own prefix. Outage and routing stay unversioned drafts until their first release. Every `mike` command includes `--deploy-prefix`. There must never be a `versions.json` at the site root. Do not use `mkdocs gh-deploy`; it would replace `gh-pages` and wipe the geofencing tree.

Each command below commits on local `gh-pages` and prints the push. Push once, after the last commit. A rehearsal sets `DOCS_PAGES_BRANCH` to another local branch and skips the push.

```bash
mike deploy -F docs-site/geofencing/mkdocs.yml --deploy-prefix geofencing --update-aliases --title "v0.4" v0.4 latest
mike set-default -F docs-site/geofencing/mkdocs.yml --deploy-prefix geofencing latest

scripts/docs.sh publish landing
scripts/docs.sh publish outage
scripts/docs.sh publish routing
scripts/docs.sh publish redirects

git push origin gh-pages
```

`publish` commits only when that site's files changed. Geofencing versions stay on the `mike` commands above, and `set-default` runs under `geofencing/` so the site root stays the landing page.

Releases use track-prefixed tags (`geofencing-vX.Y.Z`, `outage-vX.Y.Z`, `routing-vX.Y.Z`), starting with `geofencing-v0.4.0`. Earlier tags (`v0.2.0`, `v0.3.0`, `v0.3.1`, `v0.3.2`) stay as they are. `pyproject.toml` remains the package version.

Links inside one site stay relative, so they remain on that version. Links that cross sites are root-absolute, for example `/gigameter-research/adr/0011-operational-hours/` and `/gigameter-research/geofencing/latest/blueprint/research-log/`. `scripts/redirect_legacy_docs.py` writes refresh stubs for the old `/v0.2/`, `/v0.3/`, and `/latest/` URLs. Methodology changes and their reasons are recorded in the [Research Log](https://unicef.github.io/gigameter-research/geofencing/latest/blueprint/research-log/).

## License

Licensed under the [GNU Affero General Public License v3.0](LICENSE).
