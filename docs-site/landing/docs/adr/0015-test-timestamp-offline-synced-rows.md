# 0015. Test timestamp for offline-synced rows

- Status: Proposed
- Date: 2026-11-19
- Deciders: Utku Can Ozturk

## Context

[ADR 0012](0012-time-basis.md) turns `created_at` into local time. A row that sat in the offline queue carries write time, so its local hour can fall outside the window that the test actually ran in. Changing the clock is a methodology change for v0.4, not a patch. Roadmap priority P3.

## Decision

Do not adopt this yet. The candidate is:

`test_timestamp_utc = COALESCE(NDT S2C StartTime, created_at)`, plus a `test_time_source` flag.

Derive local time from `test_timestamp_utc`. Keep `created_at` as the write time.

StartTime is at `$["NDTResult.S2C"].LastServerMeasurement.ConnectionInfo.StartTime` in `results`. The M-Lab server sets it just before the download measurement loop starts, after the WebSocket accept, and it is the zero point for `ElapsedTime`. It is an ISO 8601 string with a UTC offset. Parse the offset and convert to UTC; never assume a trailing `Z`.

## Consequences

Accept this only after replaying tag `v0.3.1` against the candidate and counting changed anchor events. `created_at` is the time the row arrives in the database, so a queued row carries its sync time. That `created_at` is never updated after the insert is not confirmed in writing.

## Evidence

- `sql/fetch_spatial_confidence_ledger_all.sql` extracts `ConnectionInfo.StartTime` as `ndt_start_time`, parsed with its offset and converted to UTC, and the ledger carries it as a nullable column ([ADR 0017](0017-ledger-build-pipeline.md)). Nothing reads it yet. `sql/fetch_measurements.sql` does not extract it.
- M-Lab, in the shared Slack channel on 2026-12-14: StartTime is taken just before the measurement loop, after the WebSocket accept and enabling BBR, and is the zero point for `ElapsedTime` in `TCPInfo` and `BBRInfo`. The code sets no time zone. The ndt-server Docker images run in UTC, so values are UTC today, but M-Lab is moving to a Debian package and expects non-UTC offsets soon. They asked us to parse the offset rather than assume UTC.
- Vipul, reported on 2026-12-14: `created_at` is the time the row arrives in the database.
- External, not verifiable in this repo. One anonymised country, `created_at` from January through March 2026:
  - StartTime is present on about 90–97% of rows from app 1.0.9, and on none before that.
  - The lag from StartTime to `created_at` has a median of 22–24 s on every version. The 95th percentile is 28–45 s.
  - Only app 2.0.3 has a long tail: 99th percentile 2,336 s, mean 1,712 s.
  - The gain is mainly that 2.0.3 offline tail.
- Trino, 2026-12-14, the largest country's ledger rows (app 2.0.2 and later, with coordinates; [ADR 0017](0017-ledger-build-pipeline.md), Benchmark results). StartTime is present on 5.3% of 2.0.2 rows, 57.6% of 2.0.3 rows, and 55.3% of 2.0.4 rows. Every present value parses, and every offset is `Z`. A row without it has `ConnectionInfo` but no `StartTime` key. The lag from StartTime to `created_at` has a median of 23 to 26 s and a 95th percentile of 32 to 43 s on every version. The 99th percentile is 52 to 54 s, except 2.0.3 at 1,676 s. No lag is negative.
- Trino, 2026-12-14, the same rows, split by server. Rows with and without StartTime alike have `ConnectionInfo.UUID` and a non-empty `ConnectionInfo` (98.5% to 100% on every version). On 2.0.3 and 2.0.4 almost every test ran on an M-Lab autojoin server (`server_info.URL` ending in `.autojoin.measurement-lab.org`). StartTime is present on 57.6% (2.0.3) and 55.3% (2.0.4) of those rows, and on all 133 rows from M-Lab's own `mlab-oti` sites. On 2.0.4 it is present on 55.4% of rows with a `scheduled_slot` and 53.3% without; `measurements` has no `trigger_type`. 2.0.2 rows carry no server hostname. Conclusion: where the server is known, presence splits by server, not by app version; the 5.3% on 2.0.2 cannot be attributed.
- M-Lab, in the shared Slack channel on 2026-12-14: a missing StartTime comes from out-of-date ndt-server versions on BYOS (autojoin) nodes. The BYOS pilot ran on docker-compose and left updates to each site host. A `.deb` package with enforced automatic updates will replace it; no release date was given. Past rows from outdated nodes keep no StartTime, so the `created_at` fallback stays permanent for history.
