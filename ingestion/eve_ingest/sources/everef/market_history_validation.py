from __future__ import annotations

import bz2
from typing import TYPE_CHECKING

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pac
import pyarrow.parquet as pq

if TYPE_CHECKING:
    from datetime import date
    from pathlib import Path

MARKET_HISTORY_COLUMNS: tuple[str, ...] = (
    "date",
    "region_id",
    "type_id",
    "average",
    "highest",
    "lowest",
    "order_count",
    "volume",
)

MARKET_HISTORY_SCHEMA: pa.Schema = pa.schema(
    [
        pa.field("date", pa.date32(), nullable=False),
        pa.field("region_id", pa.int64(), nullable=False),
        pa.field("type_id", pa.int64(), nullable=False),
        pa.field("average", pa.float64(), nullable=False),
        pa.field("highest", pa.float64(), nullable=False),
        pa.field("lowest", pa.float64(), nullable=False),
        pa.field("order_count", pa.int64(), nullable=False),
        pa.field("volume", pa.int64(), nullable=False),
    ]
)

_ARROW_CSV_COLUMN_TYPES: dict[str, pa.DataType] = {field.name: field.type for field in MARKET_HISTORY_SCHEMA}
_FLOAT_COLUMNS: tuple[str, ...] = ("average", "highest", "lowest")


class MarketHistoryValidationError(ValueError):
    """Raised when an Everef market-history archive violates the typed input contract."""


def parse_and_validate_market_history_archive(
    archive_path: Path,
    *,
    expected_date: date,
) -> pa.Table:
    """Parse a compressed Everef market-history CSV and enforce all row contracts."""
    convert_options = pac.ConvertOptions(
        column_types=_ARROW_CSV_COLUMN_TYPES,
        include_columns=list(MARKET_HISTORY_COLUMNS),
        include_missing_columns=False,
        strings_can_be_null=False,
    )
    try:
        with bz2.open(archive_path, "rb") as stream:
            table = pac.read_csv(stream, convert_options=convert_options)
    except (OSError, EOFError, pa.ArrowException) as exc:
        raise MarketHistoryValidationError(
            f"Failed to parse market history archive for {expected_date.isoformat()}: {exc}"
        ) from exc

    for col_name in MARKET_HISTORY_COLUMNS:
        null_count = table[col_name].null_count
        if null_count > 0:
            raise MarketHistoryValidationError(
                f"Archive for {expected_date.isoformat()} has {null_count} null value(s) in column '{col_name}'"
            )

    if table.num_rows > 0:
        for col_name in _FLOAT_COLUMNS:
            finite_mask = pc.call_function("is_finite", [table[col_name]])
            if not bool(pc.call_function("all", [finite_mask]).as_py()):
                raise MarketHistoryValidationError(
                    f"Archive for {expected_date.isoformat()} has non-finite value(s) in column '{col_name}'"
                )

        expected_scalar = pa.scalar(expected_date, type=pa.date32())
        mismatched = pc.call_function("not_equal", [table["date"], expected_scalar])
        if bool(pc.call_function("any", [mismatched]).as_py()):
            mismatch_count = int(pc.call_function("sum", [mismatched]).as_py() or 0)
            raise MarketHistoryValidationError(
                f"Archive for {expected_date.isoformat()} has {mismatch_count} row(s) whose date does not match filename date"
            )

    if table.num_rows > 1:
        grouped = table.group_by(["region_id", "type_id"]).aggregate([("date", "count")])
        duplicates = pc.call_function("greater", [grouped["date_count"], pa.scalar(1, type=pa.int64())])
        if bool(pc.call_function("any", [duplicates]).as_py()):
            duplicate_key_count = int(pc.call_function("sum", [duplicates]).as_py() or 0)
            raise MarketHistoryValidationError(
                f"Archive for {expected_date.isoformat()} has {duplicate_key_count} duplicate (region_id, type_id) key(s)"
            )

    ordered = table.select(list(MARKET_HISTORY_COLUMNS))
    return ordered.cast(MARKET_HISTORY_SCHEMA)


def write_market_history_parquet(table: pa.Table, dest_path: Path) -> None:
    """Write a validated market-history Arrow table to a compact Parquet file."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, dest_path, compression="zstd")
