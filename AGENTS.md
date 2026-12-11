## Agent skills

### Issue tracker

Issues and specs live as local markdown files under `.scratch/<feature>/`. See `docs/agents/issue-tracker.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` and `docs/adr/` at the repo root). See `docs/agents/domain.md`.

### Ledgers

Read ledgers through `src.utils.ledger_store`: `resolve_ledger(iso3)` follows `LATEST`, and `resolve_ledger(iso3, build_id)` pins one build for a reproducible result. Pass the build's `pins.parquet` as Track 3 `entity_pins`. In a worktree, set `GIGAMETER_LEDGER_DIR`: the fallback is that worktree's own `data/`, which holds no builds. See [ADR 0017](docs/adr/0017-ledger-build-pipeline.md).

### Running tests

Use `~/miniforge3/envs/py311/bin/python -m pytest -q`; plain pytest and the `.venv` are not set up.
