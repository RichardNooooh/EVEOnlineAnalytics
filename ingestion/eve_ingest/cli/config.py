from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date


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
