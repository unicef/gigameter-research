"""
Module: src/utils/ledger_manifest.py
Purpose: The manifest every ledger build writes, declared once as a JSON
         Schema (draft 2020-12) in Python. `.gitignore` ignores `*.json`, so
         a schema file would go untracked.

Every field is required and non-null except:
    - `pins.delta_table_version`, null when the server reports no version;
    - `warnings.previous_build_id`, `rows_vs_previous`, `pins_moved`,
      `pins_added`, and `pins_removed`, null together on a country's first
      build or when its previous build is unreadable;
    - `git.diff_sha256`, present only on a dirty build.

Usage:
    jsonschema.Draft202012Validator(MANIFEST_SCHEMA).validate(manifest)
"""

from typing import Any, Dict, Iterable

from src.utils.ledger_schema import SORT_KEY

MANIFEST_VERSION = 1
MONTH_UTC_NOTE = (
    "month_utc is a UTC calendar month, for coverage and provenance only, "
    "never an analysis window. Analysis months are facility-local."
)
COMPARISON_FIELDS = (
    "previous_build_id",
    "rows_vs_previous",
    "pins_moved",
    "pins_added",
    "pins_removed",
)
VERSIONED_DISTRIBUTIONS = {
    "pandas": "pandas",
    "pyarrow": "pyarrow",
    "timezonefinder": "timezonefinder",
    "pytz": "pytz",
    "delta_sharing": "delta-sharing",
    "trino": "trino",
}
NOT_INSTALLED = "not installed"

_BUILD_ID = {"type": "string", "pattern": r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]+(-dirty)?$"}
_DIRTY_BUILD_ID = {"pattern": r"-dirty$"}
_UTC = {"type": "string", "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"}
_SHA256 = {"type": "string", "pattern": r"^[0-9a-f]{64}$"}
_TEXT = {"type": "string", "minLength": 1}
_APP_VERSION = {"type": "string", "pattern": r"^[0-9]+(\.[0-9]+)*$"}
_COUNT = {"type": "integer", "minimum": 0}
_SECONDS = {"type": "number", "minimum": 0}


_VERSION = {
    "type": "string",
    "pattern": rf"^({NOT_INSTALLED}|[0-9]\S*)$",
    "description": f"The installed version, or {NOT_INSTALLED!r} when the library is missing.",
}


def _nullable(schema: Dict[str, Any], description: str) -> Dict[str, Any]:
    """`schema` that also accepts null, with `description` saying when it is null."""
    return {**schema, "type": [schema["type"], "null"], "description": description}


def _record(fields: Dict[str, Any], *, optional: Iterable[str] = ()) -> Dict[str, Any]:
    """An object with exactly `fields`, each required unless named in `optional`."""
    optional = set(optional)
    return {
        "type": "object",
        "properties": fields,
        "required": [name for name in fields if name not in optional],
        "additionalProperties": False,
    }


_NULL_ON_FIRST_BUILD = (
    "Null together on a country's first build or when its previous build is unreadable."
)

_WARNINGS = {
    **_record(
        {
            "schools_without_pin": _COUNT,
            "rows_without_pin": _COUNT,
            "null_device_id_rows": _COUNT,
            "zero_zero_rows": _COUNT,
            "rows_vs_previous": _nullable(
                {"type": "integer"},
                "This build's ledger rows minus the previous build's (current - previous), "
                "so a drop is negative. " + _NULL_ON_FIRST_BUILD,
            ),
            "pins_moved": _nullable(
                _COUNT, "Schools whose pin moved more than PIN_MATCH_M. " + _NULL_ON_FIRST_BUILD
            ),
            "pins_added": _nullable(_COUNT, "Schools new to the pins snapshot. " + _NULL_ON_FIRST_BUILD),
            "pins_removed": _nullable(
                _COUNT, "Schools gone from the pins snapshot. " + _NULL_ON_FIRST_BUILD
            ),
            "previous_build_id": _nullable(
                _BUILD_ID, "The LATEST build compared against. " + _NULL_ON_FIRST_BUILD
            ),
            "pins_version_unavailable": {
                "type": "boolean",
                "description": "True exactly when pins.delta_table_version is null.",
            },
        }
    ),
    "oneOf": [
        {"properties": {name: {"type": "null"} for name in COMPARISON_FIELDS}},
        {"properties": {name: {"not": {"type": "null"}} for name in COMPARISON_FIELDS}},
    ],
}

MANIFEST_SCHEMA: Dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Ledger build manifest",
    **_record(
        {
            "manifest_version": {"const": MANIFEST_VERSION},
            "build_id": _BUILD_ID,
            "country_iso3": {"type": "string", "pattern": r"^[A-Z]{3}$"},
            "data_as_of": _UTC,
            "min_app_version": _APP_VERSION,
            "git": _record(
                {
                    "commit": {"type": "string", "pattern": r"^[0-9a-f]{40,64}$"},
                    "dirty": {"type": "boolean"},
                    "diff_sha256": {**_SHA256, "description": "Present only on a dirty build."},
                },
                optional=["diff_sha256"],
            ),
            "sql": _record(
                {
                    "file": _TEXT,
                    "sha256": _SHA256,
                    "params": _record(
                        {
                            "min_app_version": _APP_VERSION,
                            "data_as_of": {
                                "type": "string",
                                "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} UTC$",
                            },
                        }
                    ),
                }
            ),
            "source": _record(
                {
                    "kind": _TEXT,
                    "query_id": _TEXT,
                    "trino_elapsed_s": _SECONDS,
                    "download_s": {
                        **_SECONDS,
                        "description": "Wall time of the query beyond trino_elapsed_s.",
                    },
                }
            ),
            "coverage_query": _record(
                {"file": _TEXT, "sha256": _SHA256, "query_id": _TEXT, "trino_elapsed_s": _SECONDS}
            ),
            "pins": _record(
                {
                    "delta_table_version": _nullable(
                        _COUNT, "Null when the server reports no Delta table version."
                    ),
                    "pulled_at": _UTC,
                    "rows": _COUNT,
                    "sha256": _SHA256,
                    "warnings": _record({"out_of_range": _COUNT, "zero_zero": _COUNT}),
                }
            ),
            "ledger": _record(
                {
                    "rows": _COUNT,
                    "sha256": _SHA256,
                    "schema_sha256": _SHA256,
                    "sorted_by": {"const": SORT_KEY},
                }
            ),
            "coverage_by_month": {
                "type": "array",
                "minItems": 1,
                "items": _record(
                    {
                        "month_utc": {
                            "type": "string",
                            "pattern": r"^[0-9]{4}-[0-9]{2}$",
                            "description": MONTH_UTC_NOTE,
                        },
                        "rows_total": _COUNT,
                        "rows_with_coords": _COUNT,
                        "schools_any": _COUNT,
                        "schools_with_coords": _COUNT,
                    }
                ),
            },
            "notes": _record({"month_utc": {"const": MONTH_UTC_NOTE}}),
            "warnings": _WARNINGS,
            "versions": _record(
                {name: _VERSION for name in ("python", *VERSIONED_DISTRIBUTIONS)}
            ),
        }
    ),
    "allOf": [
        {
            "if": {"properties": {"git": {"properties": {"dirty": {"const": True}}}}},
            "then": {
                "properties": {"build_id": _DIRTY_BUILD_ID, "git": {"required": ["diff_sha256"]}},
            },
            "else": {
                "properties": {
                    "build_id": {"not": _DIRTY_BUILD_ID},
                    "git": {"not": {"required": ["diff_sha256"]}},
                },
            },
        },
        {
            "if": {"properties": {"pins": {"properties": {"delta_table_version": {"type": "null"}}}}},
            "then": {"properties": {"warnings": {"properties": {"pins_version_unavailable": {"const": True}}}}},
            "else": {"properties": {"warnings": {"properties": {"pins_version_unavailable": {"const": False}}}}},
        },
    ],
}
