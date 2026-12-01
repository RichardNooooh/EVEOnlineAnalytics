from __future__ import annotations

from eve_ingest.storage.backend import StorageBackend, normalize_storage_key
from eve_ingest.storage.layout import (
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    REFERENCE_ARCHIVES_INDEX_KEY,
    REFERENCE_DIMENSION_NAMES,
    REFERENCE_EXTRACTS_INDEX_KEY,
    REFERENCE_LATEST_MANIFEST_KEY,
    REFERENCE_MANUFACTURING_TABLES,
    fuzzwork_orders_original_key,
    fuzzwork_orders_typed_key,
    market_history_original_key,
    market_history_typed_key,
    market_orders_original_key,
    market_orders_typed_key,
    reference_dimension_key,
    reference_group_publication_key,
    reference_manufacturing_key,
    reference_original_key,
    reference_type_publication_key,
)
from eve_ingest.storage.local import LocalFilesystemStorage
from eve_ingest.storage.s3 import S3Storage

__all__ = [
    "MARKET_HISTORY_ACCEPTED_COUNTS_KEY",
    "REFERENCE_ARCHIVES_INDEX_KEY",
    "REFERENCE_DIMENSION_NAMES",
    "REFERENCE_EXTRACTS_INDEX_KEY",
    "REFERENCE_LATEST_MANIFEST_KEY",
    "REFERENCE_MANUFACTURING_TABLES",
    "LocalFilesystemStorage",
    "S3Storage",
    "StorageBackend",
    "fuzzwork_orders_original_key",
    "fuzzwork_orders_typed_key",
    "market_history_original_key",
    "market_history_typed_key",
    "market_orders_original_key",
    "market_orders_typed_key",
    "normalize_storage_key",
    "reference_dimension_key",
    "reference_group_publication_key",
    "reference_manufacturing_key",
    "reference_original_key",
    "reference_type_publication_key",
]
