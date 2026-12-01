from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    from eve_ingest.cli.config import StorageCliConfig


def build_storage_backend(storage_config: StorageCliConfig) -> StorageBackend:
    """Instantiate the configured durable storage backend without silent fallback."""
    if storage_config.local:
        if not storage_config.data_root:
            raise ValueError("Local mode requires a non-empty data_root")
        return LocalFilesystemStorage(Path(storage_config.data_root))

    if not storage_config.s3_bucket:
        raise ValueError("S3 mode requires a non-empty s3_bucket")
    return S3Storage(
        bucket=storage_config.s3_bucket,
        prefix=storage_config.s3_prefix,
        endpoint_url=storage_config.s3_endpoint_url,
        region_name=storage_config.s3_region,
    )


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
    "build_storage_backend",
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
