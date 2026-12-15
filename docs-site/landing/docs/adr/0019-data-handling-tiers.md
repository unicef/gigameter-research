# 0019. Data handling tiers: public and private data

- Status: Proposed
- Date: 2026-12-14
- Deciders: Utku Can Ozturk

## Context

[ADR 0007](0007-data-handling-public-repo.md) bans real school IDs, device IDs, SSIDs, BSSIDs, coordinates, and ledger country codes from code, tests, docs, pull requests, issues, and rules. It treats every field the same way.

Giga Maps (maps.giga.global) already publishes the school name, the Giga ID, the official latitude and longitude, the admin area, the connectivity status, the weekly average download speed, and the data sources. It does not show BSSIDs, IP addresses, or device IDs. Hiding fields that anyone can read on Giga Maps makes worked examples, issues, and docs harder to follow and protects no one. Once a Giga ID may appear, the country can be derived from it, so country codes and per-country statistics need no protection either.

What does need protection is anything that traces a device or a person:

- A `device_id` is a persistent pseudonymous ID for a device that is often one person's laptop. With timestamps and measured coordinates it shows where that device goes, and the mobility classification detects exactly that, including a laptop that goes home at night.
- A BSSID can be turned into a street address through public Wi-Fi databases, and an SSID (network name) can carry a person's name.
- An IP address locates a connection and is personal data.
- A cluster or anchor far from the official pin may be someone's home.

The official pins come from Delta Sharing ([ADR 0006](0006-official-pins-delta-sharing.md)). That source may hold more schools or fields than the public Giga Maps layer.

This repository and its docs site are public. "Private" below means places outside the repository: the gitignored `data/` folder, ledger builds, the dashboard host, and Pages that are not shared.

## Decision

Classify every field as public or private.

| Tier | Fields | Where it may appear |
| --- | --- | --- |
| Public | Giga Maps registry fields as Giga Maps publishes them: school name, Giga ID (`school_id_giga`), official latitude and longitude (the pin), admin area, country.<br>Per-school findings: flags, pin offset (`govt_displacement_m`), Track 1 status and score, mobility class, Track 2 tags, Track 3 status, `WRONG_FACILITY_DEPLOYMENT`, `SUBMIT_CORRECTION`, `FIELD_VERIFY`, confidence scores, including next to the school name.<br>Per-country aggregate ledger statistics, with real country codes and names.<br>`device_id`, `browser_id`, SSID, and BSSID as plain SHA-256 hashes.<br>Cluster and anchor coordinates that fall within the school's geofence radius (`geofence_radius_m`) of the official pin. | Anywhere, including code, tests, docs, examples, issues, pull requests, and shared Pages |
| Private | Raw `device_id`, `browser_id`, SSID, and BSSID.<br>IP addresses in any form, including hashed.<br>Measured device coordinates (the per-test latitude and longitude from the app, as opposed to the official pin).<br>Cluster and anchor coordinates outside the geofence radius of the official pin. | Only in private data folders: `data/`, ledger builds, and the dashboard host |

Apply these rules with the tiers:

- A registry field is public only as Giga Maps publishes it, not as "anything Delta Sharing returns". Before you use a school's registry values in public, check that Giga Maps shows them.
- A hash is plain SHA-256 of the raw value, with no salt, so the same device or network has the same hash everywhere. Never publish the raw value next to its hash.
- IP addresses stay private even when hashed. A hashed IPv4 address can be reversed by hashing all 2^32 possible addresses.
- A cluster or anchor coordinate is public only when its distance to the official pin is within `geofence_radius_m`. Check the distance before the coordinate leaves a private folder.
- No full datasets or bulk extracts go in the repository, and `data/` stays gitignored. A small excerpt, such as one row or a few rows in an issue, a doc, or a test, is fine once private fields are removed, hashed where allowed, or replaced with synthetic values.
- A field that is not listed is private. When in doubt, keep it private.

## Consequences

- Public docs and issues may name a school and state a finding about it, and may name a country next to its aggregate statistics.
- An unsalted hash of a BSSID, an SSID, or a device ID can be reversed by guessing candidates and hashing them. A hash here is a pseudonym that lets a reader match rows, not anonymisation. This is accepted.
- Worked examples, the Research Log, and replay reports that are already anonymised stay as they are. This ADR does not require rewriting them.
- Raw `device_id`, BSSID, SSID, and all IP handling are as strict as in ADR 0007.
- When this ADR is accepted, it replaces the decision in ADR 0007, and ADR 0007 is marked superseded by 0019. While it is Proposed, ADR 0007 stays Accepted, and the agent rules and `README.md` already follow this ADR.

### What stays the same

- `data/`, CSV, and Parquet stay gitignored. Ledgers, pins snapshots, and manifests stay on the laptop and the dashboard host.
- Tests use synthetic fixtures with invented country codes (`QQA`, `QQB`) and invented IDs. Real values are not needed there.
- Docs and rules say "dashboard host", not a machine name or address.
- No Trino query IDs in the repository.
- Facility location comes only from Wi-Fi geolocation, never from IP.

## Alternatives considered

Keeping ADR 0007 as it is. Rejected: it hides fields Giga Maps already publishes, which makes examples and issues harder to read without protecting anyone.

Allowing every value Delta Sharing returns. Rejected: Delta Sharing may hold schools or fields that are not public.

A middle tier for per-school findings, and a keyed (salted) hash for identifiers. Both were considered and rejected as more rules than the risk justifies.

## Evidence

- External, not verifiable in this repo: Giga Maps school detail panels, checked on 2026-12-14, show the name, Giga ID, coordinates, admin area, connectivity status, weekly average download speed, and data sources, and no BSSID, IP address, or device ID.
- [ADR 0006](0006-official-pins-delta-sharing.md): official pins come from Delta Sharing.
- [ADR 0007](0007-data-handling-public-repo.md): the rule this ADR would replace.
- `src/spatial_intelligence/config.py`: `geofence_radius_m`, 200 m by default.
- [ADR 0017](0017-ledger-build-pipeline.md), Consequences: notes that ledger country codes may also appear if this ADR is accepted.
