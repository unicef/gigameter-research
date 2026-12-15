## Agent skills

### Issue tracker

Issues and specs live as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` and `docs/adr/` at the repo root). See `docs/agents/domain.md`.

### Ledgers

Read ledgers through `src.utils.ledger_store`: `resolve_ledger(iso3)` follows `LATEST`, and `resolve_ledger(iso3, build_id)` pins one build for a reproducible result. Pass the build's `pins.parquet` as Track 3 `entity_pins`. In a worktree, set `GIGAMETER_LEDGER_DIR`: the fallback is that worktree's own `data/`, which holds no builds. See [ADR 0017](docs/adr/0017-ledger-build-pipeline.md).

### Data handling

The repo and its docs are public. Follow the two tiers in [ADR 0019](docs/adr/0019-data-handling-tiers.md) (Proposed). Public, anywhere: Giga Maps registry fields as Giga Maps publishes them (school name, Giga ID, official pin, admin area, country); per-school findings, even next to the school name; per-country aggregate statistics with real country names; plain SHA-256 hashes of `device_id`, `browser_id`, SSID, and BSSID; cluster and anchor coordinates within `geofence_radius_m` of the official pin. Private, never leaving `data/`, the ledger builds, and the dashboard host: raw `device_id`, `browser_id`, SSID, and BSSID; IP addresses in any form, including hashed; measured device coordinates; cluster and anchor coordinates outside the geofence radius. No full datasets in the repo; a small excerpt is fine once private fields are removed, hashed where allowed, or replaced with synthetic values. Tests use synthetic `QQA` and `QQB` fixtures.

### Running tests

Use `~/miniforge3/envs/py311/bin/python -m pytest -q`; plain pytest and the `.venv` are not set up.
