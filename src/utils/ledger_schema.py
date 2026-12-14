"""
Module: src/utils/ledger_schema.py
Purpose: The ledger's columns and types, declared once. A country's rows are
         cast to this schema before any other ledger check runs.

Usage:
    table = cast_to_ledger_schema(rows)
"""

import hashlib
import json
from datetime import datetime
from decimal import Decimal

import pandas as pd
import pyarrow as pa

LEDGER_SCHEMA = pa.schema(
    [
        ("measurement_id", pa.int64()),
        ("school_id_giga", pa.string()),
        ("school_id_govt", pa.string()),
        ("school_name", pa.string()),
        ("country", pa.string()),
        ("iso3_code", pa.string()),
        ("device_id", pa.string()),
        ("browser_id", pa.string()),
        ("created_timestamp", pa.timestamp("us", tz="UTC")),
        ("detected_latitude", pa.float64()),
        ("detected_longitude", pa.float64()),
        ("detected_location_accuracy", pa.float64()),
        ("bssid_count", pa.int64()),
        ("app_version", pa.string()),
        ("offline_synced", pa.bool_()),
        ("ndt_start_time", pa.timestamp("us", tz="UTC")),
        ("backend_device_id", pa.string()),
        ("app_instance_id", pa.string()),
        ("wifi_unavailable_reason", pa.string()),
        ("ssid_source", pa.string()),
        ("detected_wifi_ssid", pa.string()),
        ("detected_wifi_bssid", pa.string()),
        ("wifi_signal_dbm", pa.float64()),
        ("govt_latitude", pa.float64()),
        ("govt_longitude", pa.float64()),
    ]
)
SORT_KEY = "created_timestamp"
DERIVED_COLUMNS = ("date", "tz_name", "is_operational_hours")
DERIVED_PREFIX = "local_"


class LedgerContractError(ValueError):
    """A country's rows break the ledger contract; the message is the reason."""


def schema_sha256(schema: pa.Schema = LEDGER_SCHEMA) -> str:
    """A sha256 over each field's name, type, and nullability, in order. Schema metadata is ignored."""
    fields = [[field.name, str(field.type), field.nullable] for field in schema]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _has_naive_timestamps(column: pd.Series) -> bool:
    """Whether `column` holds any timestamp without a time zone."""
    if isinstance(column.dtype, pd.DatetimeTZDtype):
        return False
    if pd.api.types.is_datetime64_dtype(column.dtype):
        return True
    return any(isinstance(value, datetime) and value.tzinfo is None for value in column.dropna())


def _cast_column(column: pd.Series, field: pa.Field) -> pa.Array:
    """
    Cast one column to its declared type.

    Pandas string columns go through Python objects so that strings never
    parse into numbers or booleans, matching pandas 2 on pandas 3. Trino
    returns DECIMAL as `Decimal`, which Arrow will not convert to a float.
    """
    if pa.types.is_timestamp(field.type) and _has_naive_timestamps(column):
        raise LedgerContractError(f"{field.name} has timestamps without a time zone")
    values = column.astype(object) if isinstance(column.dtype, pd.StringDtype) else column
    if pa.types.is_floating(field.type) and values.dtype == object:
        values = pd.Series(
            [float(value) if isinstance(value, Decimal) else value for value in values],
            dtype=object,
        )
    try:
        return pa.array(values, type=field.type, from_pandas=True)
    except (pa.ArrowInvalid, pa.ArrowTypeError) as exc:
        raise LedgerContractError(
            f"{field.name} does not cast to {field.type} ({type(exc).__name__})"
        ) from exc


def cast_to_ledger_schema(rows: pd.DataFrame) -> pa.Table:
    """
    Cast one country's rows to `LEDGER_SCHEMA`.

    Raw dtypes may differ from the schema, as Trino's do; only values that
    cannot take the declared type fail.

    Args:
        rows: One country's ledger rows with govt pins merged.

    Returns:
        The rows as an Arrow table with exactly the declared columns and types,
        in declared order.

    Raises:
        LedgerContractError: A derived column is present, a column is missing
            or extra, a timestamp has no time zone, or a value does not cast.
    """
    derived = [
        name for name in rows.columns
        if name in DERIVED_COLUMNS or str(name).startswith(DERIVED_PREFIX)
    ]
    if derived:
        raise LedgerContractError("derived columns in the ledger: " + ", ".join(derived))
    missing = [name for name in LEDGER_SCHEMA.names if name not in rows.columns]
    extra = [str(name) for name in rows.columns if name not in LEDGER_SCHEMA.names]
    if missing or extra:
        raise LedgerContractError(
            "columns off the declared schema: "
            f"missing {', '.join(missing) or 'none'}; extra {', '.join(extra) or 'none'}"
        )
    arrays = [_cast_column(rows[field.name], field) for field in LEDGER_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=LEDGER_SCHEMA)
