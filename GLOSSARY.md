# GigaMeter research

Spatial research on GigaMeter telemetry: where devices measure from, and whether that agrees with the official school locations.

## Ledgers and builds

**Ledger**:
One country's measurements with detected coordinates, one row per measurement, holding raw facts plus the official pins of a **Pins snapshot**.
_Avoid_: export, extract, dataset

**Build**:
One immutable set of a **Ledger**, its **Pins snapshot**, and its **Manifest** for one country, pulled as full history up to a **data_as_of** cutoff.
_Avoid_: pull, refresh, run (a run can produce builds for many countries)

**build_id**:
The name of a **Build**, made from its UTC start time and the code commit, with a `-dirty` suffix for a **Dirty build**. Every **Build** from one run shares it.
_Avoid_: version, snapshot ID

**LATEST**:
The per-country pointer to the **build_id** consumers read by default. Only a complete, checked, non-**Dirty build** can become **LATEST**.
_Avoid_: newest file, current

**data_as_of**:
The UTC instant a **Build** stops at: it holds measurements written before it and none after.
_Avoid_: end date, until, as-of date

**Pins snapshot**:
The official school pins from Delta Sharing, frozen at **Build** time and stored with the **Ledger**, for every school in the country: only the school ID, latitude, and longitude, under Delta's own column names.
_Avoid_: live pins, school master

**Manifest**:
The provenance record of one **Build**: what code, query, cutoff, and **Pins snapshot** produced it, with its coverage counts and warnings.
_Avoid_: metadata, sidecar

**Dirty build**:
A **Build** made from code with uncommitted changes. It is marked as such and never becomes **LATEST**.
_Avoid_: dev build, partial build

**month_utc**:
A UTC calendar month used for coverage counts in a **Manifest**, never an analysis window. Analysis months are facility-local.
_Avoid_: month, local month

## Dashboard

**Full-build audit**:
The facility audit of every row in a **Build**, for one configuration.
_Avoid_: national audit (a tab that can also show a **Slice**), default audit

**Slice**:
The rows of one **Build** between two facility-local dates (`local_date`), both included, and with chosen app versions, audited on their own. A **Slice** that narrows the **Build** is badged `Filtered slice`; one that covers every row is the **Full-build audit**.
_Avoid_: window, filter, subset
