from __future__ import annotations

import bz2
import gzip
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pac
import pyarrow.parquet as pq

if TYPE_CHECKING:
    from pathlib import Path

MARKET_ORDERS_CSV_COLUMNS: tuple[str, ...] = (
    "duration",
    "is_buy_order",
    "issued",
    "location_id",
    "min_volume",
    "order_id",
    "price",
    "range",
    "system_id",
    "type_id",
    "volume_remain",
    "volume_total",
    "http_last_modified",
    "station_id",
    "region_id",
    "constellation_id",
)

MARKET_ORDERS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("order_id", pa.int64(), nullable=False),
        pa.field("type_id", pa.int64(), nullable=False),
        pa.field("region_id", pa.int64(), nullable=False),
        pa.field("location_id", pa.int64(), nullable=False),
        pa.field("system_id", pa.int64(), nullable=True),
        pa.field("range", pa.string(), nullable=True),
        pa.field("price", pa.float64(), nullable=False),
        pa.field("volume_remain", pa.int64(), nullable=False),
        pa.field("volume_total", pa.int64(), nullable=False),
        pa.field("min_volume", pa.int64(), nullable=False),
        pa.field("issued", pa.timestamp("us"), nullable=True),
        pa.field("duration", pa.int64(), nullable=False),
        pa.field("is_buy_order", pa.bool_(), nullable=False),
        pa.field("http_last_modified", pa.timestamp("us"), nullable=True),
        pa.field("station_id", pa.int64(), nullable=True),
        pa.field("constellation_id", pa.int64(), nullable=True),
        pa.field("snapshot_ts", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)

FUZZWORK_ORDERS_TSV_COLUMNS: tuple[str, ...] = (
    "order_id",
    "type_id",
    "issued",
    "is_buy_order",
    "volume_remain",
    "volume_total",
    "min_volume",
    "price",
    "location_id",
    "range",
    "duration",
    "region_id",
    "order_set_id",
)

FUZZWORK_ORDERS_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("order_id", pa.int64(), nullable=False),
        pa.field("type_id", pa.int64(), nullable=False),
        pa.field("issued", pa.timestamp("us"), nullable=True),
        pa.field("is_buy_order", pa.bool_(), nullable=False),
        pa.field("volume_remain", pa.int64(), nullable=False),
        pa.field("volume_total", pa.int64(), nullable=False),
        pa.field("min_volume", pa.int64(), nullable=False),
        pa.field("price", pa.float64(), nullable=False),
        pa.field("location_id", pa.int64(), nullable=False),
        pa.field("range", pa.string(), nullable=True),
        pa.field("duration", pa.int64(), nullable=False),
        pa.field("region_id", pa.int64(), nullable=False),
        pa.field("order_set_id", pa.int64(), nullable=False),
        pa.field("snapshot_ts", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)

_MARKET_ORDERS_CSV_TYPES: dict[str, pa.DataType] = {
    field.name: field.type for field in MARKET_ORDERS_SCHEMA if field.name != "snapshot_ts"
}
_FUZZWORK_TSV_TYPES: dict[str, pa.DataType] = {
    field.name: field.type for field in FUZZWORK_ORDERS_SCHEMA if field.name != "snapshot_ts"
}
_TIMESTAMP_PARSERS: list[str] = [
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
]


class OrderSnapshotValidationError(ValueError):
    """Raised when an Everef or Fuzzwork order-snapshot archive violates its typed contract."""


def parse_snapshot_timestamp(snapshot_time: str) -> datetime:
    """Parse YYYY-MM-DD_HH-MM-SS filename timestamp into a UTC datetime."""
    try:
        return datetime.strptime(snapshot_time, "%Y-%m-%d_%H-%M-%S").replace(tzinfo=UTC)
    except ValueError as exc:
        raise OrderSnapshotValidationError(f"Invalid snapshot_time {snapshot_time!r}: {exc}") from exc


def _validate_non_null_and_unique_order_id(table: pa.Table, *, label: str, required_cols: tuple[str, ...]) -> None:
    for col in required_cols:
        null_count = table[col].null_count
        if null_count > 0:
            raise OrderSnapshotValidationError(f"{label} has {null_count} null value(s) in required column '{col}'")

    if table.num_rows > 1:
        unique_count = len(pc.call_function("unique", [table["order_id"]]))
        if unique_count != table.num_rows:
            raise OrderSnapshotValidationError(
                f"{label} has {table.num_rows - unique_count} duplicate order_id value(s)"
            )


def _attach_snapshot_ts(table: pa.Table, snapshot_ts: datetime, schema: pa.Schema) -> pa.Table:
    ts_utc = snapshot_ts.astimezone(UTC)
    ts_col = pa.array([ts_utc] * table.num_rows, type=pa.timestamp("us", tz="UTC"))
    with_ts = table.append_column("snapshot_ts", ts_col)
    ordered = with_ts.select([field.name for field in schema])
    return ordered.cast(schema)


def parse_and_validate_market_orders_archive(
    archive_path: Path,
    *,
    snapshot_ts: datetime,
) -> pa.Table:
    """Parse a compressed Everef v3 market-orders CSV (.v3.csv.bz2) and enforce typed contracts."""
    convert_options = pac.ConvertOptions(
        column_types=_MARKET_ORDERS_CSV_TYPES,
        include_columns=list(MARKET_ORDERS_CSV_COLUMNS),
        include_missing_columns=False,
        timestamp_parsers=_TIMESTAMP_PARSERS,
        strings_can_be_null=True,
    )
    try:
        with bz2.open(archive_path, "rb") as stream:
            table = pac.read_csv(stream, convert_options=convert_options)
    except (OSError, EOFError, pa.ArrowException) as exc:
        raise OrderSnapshotValidationError(f"Failed to parse market-orders archive {archive_path.name}: {exc}") from exc

    _validate_non_null_and_unique_order_id(
        table,
        label=archive_path.name,
        required_cols=(
            "order_id",
            "type_id",
            "region_id",
            "location_id",
            "price",
            "volume_remain",
            "volume_total",
            "min_volume",
            "duration",
            "is_buy_order",
        ),
    )
    return _attach_snapshot_ts(table, snapshot_ts, MARKET_ORDERS_SCHEMA)


def parse_and_validate_fuzzwork_orders_archive(
    archive_path: Path,
    *,
    expected_order_set_id: int,
    snapshot_ts: datetime,
) -> pa.Table:
    """Parse a compressed Fuzzwork order-set TSV (.csv.gz, headerless) and enforce typed contracts."""
    read_options = pac.ReadOptions(column_names=list(FUZZWORK_ORDERS_TSV_COLUMNS))
    parse_options = pac.ParseOptions(delimiter="\t")
    convert_options = pac.ConvertOptions(
        column_types=_FUZZWORK_TSV_TYPES,
        timestamp_parsers=_TIMESTAMP_PARSERS,
        strings_can_be_null=True,
    )
    try:
        with gzip.open(archive_path, "rb") as stream:
            table = pac.read_csv(
                stream,
                read_options=read_options,
                parse_options=parse_options,
                convert_options=convert_options,
            )
    except (OSError, EOFError, pa.ArrowException) as exc:
        raise OrderSnapshotValidationError(
            f"Failed to parse fuzzwork-orders archive {archive_path.name}: {exc}"
        ) from exc

    _validate_non_null_and_unique_order_id(
        table,
        label=archive_path.name,
        required_cols=(
            "order_id",
            "type_id",
            "is_buy_order",
            "volume_remain",
            "volume_total",
            "min_volume",
            "price",
            "location_id",
            "duration",
            "region_id",
            "order_set_id",
        ),
    )

    if table.num_rows > 0:
        expected_scalar = pa.scalar(expected_order_set_id, type=pa.int64())
        mismatched = pc.call_function("not_equal", [table["order_set_id"], expected_scalar])
        if bool(pc.call_function("any", [mismatched]).as_py()):
            mismatch_count = int(pc.call_function("sum", [mismatched]).as_py() or 0)
            raise OrderSnapshotValidationError(
                f"{archive_path.name} has {mismatch_count} row(s) whose order_set_id != {expected_order_set_id}"
            )

    return _attach_snapshot_ts(table, snapshot_ts, FUZZWORK_ORDERS_SCHEMA)


def write_order_snapshot_parquet(table: pa.Table, dest_path: Path) -> None:
    """Write a validated order-snapshot Arrow table to a compact zstd Parquet file."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, dest_path, compression="zstd")
