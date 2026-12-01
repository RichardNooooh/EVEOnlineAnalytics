from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date


@dataclass(frozen=True)
class DateRangeCliConfig:
    start_date: str
    end_date: str


class RawFilesCliConfig:
    def __init__(self, *, raw_root: str, raw_ledger_url: str, raw_download_workers: int) -> None:
        if raw_download_workers < 1:
            raise ValueError("raw_download_workers must be at least 1")
        self.raw_root = raw_root
        self.raw_ledger_url = raw_ledger_url
        self.raw_download_workers = raw_download_workers


@dataclass(frozen=True)
class DuckLakeCliConfig:
    ducklake_catalog: str
    ducklake_metadata_schema: str
    lock_wait_timeout_seconds: float
    pg_pool_max_connections: int
    pg_pool_wait_timeout_millis: int
    pg_pool_acquire_mode: str


@dataclass(frozen=True)
class StorageCliConfig:
    local: bool
    data_root: str | None = None
    s3_bucket: str | None = None
    s3_prefix: str = ""
    s3_endpoint_url: str | None = None
    s3_region: str | None = None


@dataclass(frozen=True)
class EverefMarketHistoryCliConfig:
    storage: StorageCliConfig
    everef_base_url: str
    start_date: date | None = None
    end_date: date | None = None
    http_timeout_seconds: float = 30.0
    http_max_retries: int = 3


@dataclass(frozen=True)
class EverefCliConfig:
    start_date: date
    end_date: date
    data_root: str
    raw_files: RawFilesCliConfig
    ducklake: DuckLakeCliConfig


@dataclass(frozen=True)
class EverefOrderSnapshotsCliConfig:
    storage: StorageCliConfig
    everef_base_url: str
    start_date: date
    end_date: date
    download_workers: int = 4
    http_timeout_seconds: float = 30.0
    http_max_retries: int = 3


@dataclass(frozen=True)
class EverefReferencesCliConfig:
    storage: StorageCliConfig
    everef_base_url: str
    history: bool = False
    replay_originals: bool = False
    start_date: date | None = None
    end_date: date | None = None
    download_workers: int = 1
    http_timeout_seconds: float = 60.0
    http_max_retries: int = 3


@dataclass(frozen=True)
class DuckLakeBootstrapCliConfig:
    data_root: str
    ducklake: DuckLakeCliConfig
