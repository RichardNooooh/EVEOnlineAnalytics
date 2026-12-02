from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date

MARKET_HISTORY_ACCEPTED_COUNTS_KEY = "state/everef/market-history/accepted-counts.json"
REFERENCE_ARCHIVES_INDEX_KEY = "state/everef/reference-data/archives.json"
REFERENCE_LATEST_MANIFEST_KEY = "typed/everef/reference-data/latest.json"
REFERENCE_EXTRACTS_INDEX_KEY = "typed/everef/reference-data/extracts.parquet"

REFERENCE_DIMENSION_NAMES: frozenset[str] = frozenset(
    {"types", "regions", "groups", "categories", "market_groups", "meta_groups"}
)
REFERENCE_MANUFACTURING_TABLES: frozenset[str] = frozenset({"activities", "materials", "products"})

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SNAPSHOT_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")


def _validate_sha256_hex(value: str, *, label: str) -> str:
    if not isinstance(value, str) or _SHA256_HEX_RE.fullmatch(value) is None:
        raise ValueError(f"{label} must be a 64-character lowercase SHA-256 hex digest, got {value!r}")
    return value


def _validate_snapshot_time(snapshot_time: str) -> str:
    if not isinstance(snapshot_time, str) or _SNAPSHOT_TIME_RE.fullmatch(snapshot_time) is None:
        raise ValueError(f"snapshot_time must match YYYY-MM-DD_HH-MM-SS, got {snapshot_time!r}")
    return snapshot_time


def _validate_order_set_id(order_set_id: int) -> int:
    if isinstance(order_set_id, bool) or not isinstance(order_set_id, int) or order_set_id < 0:
        raise ValueError(f"order_set_id must be a non-negative integer, got {order_set_id!r}")
    return order_set_id


def market_history_original_key(market_date: date) -> str:
    return f"originals/everef/market-history/{market_date.isoformat()}.csv.bz2"


def market_history_typed_key(market_date: date) -> str:
    return f"typed/everef/market-history/{market_date.isoformat()}.parquet"


def reference_original_key(archive_date: date) -> str:
    return f"originals/everef/reference-data/{archive_date.isoformat()}.tar.xz"


def reference_dimension_key(extract_hash: str, dimension: str) -> str:
    validated_hash = _validate_sha256_hex(extract_hash, label="extract_hash")
    if dimension not in REFERENCE_DIMENSION_NAMES:
        raise ValueError(
            f"Unsupported reference dimension {dimension!r}; expected one of {sorted(REFERENCE_DIMENSION_NAMES)}"
        )
    return f"typed/everef/reference-data/dimensions/{validated_hash}/{dimension}.parquet"


def reference_manufacturing_key(manufacturing_hash: str, table: str) -> str:
    validated_hash = _validate_sha256_hex(manufacturing_hash, label="manufacturing_hash")
    if table not in REFERENCE_MANUFACTURING_TABLES:
        raise ValueError(
            f"Unsupported manufacturing table {table!r}; expected one of {sorted(REFERENCE_MANUFACTURING_TABLES)}"
        )
    return f"typed/everef/reference-data/history/manufacturing/manufacturing_hash={validated_hash}/{table}.parquet"


def reference_type_publication_key(type_publication_hash: str) -> str:
    validated_hash = _validate_sha256_hex(type_publication_hash, label="type_publication_hash")
    return (
        "typed/everef/reference-data/history/type_publication_status/"
        f"type_publication_hash={validated_hash}/data.parquet"
    )


def reference_group_publication_key(group_publication_hash: str) -> str:
    validated_hash = _validate_sha256_hex(group_publication_hash, label="group_publication_hash")
    return (
        "typed/everef/reference-data/history/group_publication_status/"
        f"group_publication_hash={validated_hash}/data.parquet"
    )


def market_orders_original_key(source_date: date, snapshot_time: str) -> str:
    ts = _validate_snapshot_time(snapshot_time)
    return f"originals/everef/market-orders/{source_date.isoformat()}/market-orders-{ts}.v3.csv.bz2"


def market_orders_typed_key(source_date: date, snapshot_time: str) -> str:
    ts = _validate_snapshot_time(snapshot_time)
    return f"typed/everef/market-orders/source_date={source_date.isoformat()}/market-orders-{ts}.parquet"


def fuzzwork_orders_original_key(source_date: date, order_set_id: int, snapshot_time: str) -> str:
    osid = _validate_order_set_id(order_set_id)
    ts = _validate_snapshot_time(snapshot_time)
    return f"originals/everef/fuzzwork-orders/{source_date.isoformat()}/fuzzwork-orderset-{osid}-{ts}.csv.gz"


def fuzzwork_orders_typed_key(source_date: date, order_set_id: int, snapshot_time: str) -> str:
    osid = _validate_order_set_id(order_set_id)
    ts = _validate_snapshot_time(snapshot_time)
    return f"typed/everef/fuzzwork-orders/source_date={source_date.isoformat()}/fuzzwork-orderset-{osid}-{ts}.parquet"
