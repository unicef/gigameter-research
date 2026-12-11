# 0010. Python and dependencies

- Status: Accepted
- Date: 2026-11-19
- Deciders: Utku Can Ozturk

## Context

The spatial code has to run on the interpreters that are actually tested. Pandas 3 changed `groupby`, and a loader bug showed up only there.

## Decision

Support Python ≥ 3.11 and pandas 3 (`pandas>=3.0,<4`). Run the tests on Python 3.11 and Python 3.14. Take shared distance helpers from `giga-spatial`. Other helpers in `src/spatial_intelligence/geo.py` may move there.

## Amendment, 2026-12-11

Python 3.10 support is dropped and the floor is now Python 3.11. Python 3.10 reached end of life in October 2026, and Streamlit 1.66 and later require Python 3.11 or newer. The pandas floor moves from 2.3 to 3.0, so the tests no longer keep a pandas 2.3 leg. The test pair is now Python 3.11 and Python 3.14, both on pandas 3.

The 2026-11-19 decision supported Python ≥ 3.10 with pandas 2.3 and 3.0.

## Open questions

On 2026-11-19, one test was unaccounted for between Python 3.10 (115 passed) and Python 3.14 (113 passed, 1 skipped). That count is external and was not investigated here. No CI workflow in this repo runs the matrix.

## Evidence

- `pyproject.toml`: `requires-python = ">=3.11"`, `pandas>=3.0,<4`, `giga-spatial>=0.9.8`, and `streamlit>=1.68` in the `dashboard` extra.
- `README.md`: Python 3.11 or newer.
- `src/spatial_intelligence/geo.py`: `haversine_m` calls `gigaspatial.processing.calculate_distance`. Weighted centroids and the DBSCAN wrapper still live in that module.
- [Research Log](/gigameter-research/geofencing/latest/blueprint/research-log/): `TelemetryLoader` lost `tz_name` under pandas 3; the time zone is now mapped per facility.
- No `.github` workflow is in the repository.
