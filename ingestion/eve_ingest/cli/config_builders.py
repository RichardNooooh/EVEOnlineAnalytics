from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from eve_ingest.cli.config import (
    DuckLakeBootstrapCliConfig,
    DuckLakeCliConfig,
    EverefCliConfig,
    EverefMarketHistoryCliConfig,
    EverefOrderSnapshotsCliConfig,
    EverefReferencesCliConfig,
    RawFilesCliConfig,
    StorageCliConfig,
)
from eve_ingest.sources.everef.market_history_client import DEFAULT_EVEREF_BASE_URL
from eve_ingest.sources.everef.reference_client import DEFAULT_REFERENCE_HISTORY_START_DATE
from eve_ingest.util import DEFAULT_DATA_ROOT, parse_iso_date

if TYPE_CHECKING:
    import argparse


def build_storage_config(args: argparse.Namespace) -> StorageCliConfig:
    local = bool(getattr(args, "local", False))
    explicit_s3_bucket = getattr(args, "s3_bucket", None)

    if local:
        if explicit_s3_bucket is not None and str(explicit_s3_bucket).strip():
            raise ValueError("--s3-bucket cannot be combined with --local")
        data_root = str(
            getattr(args, "data_root", None) or os.environ.get("EVE_MARKET_DATA_ROOT") or DEFAULT_DATA_ROOT
        ).strip()
        if not data_root:
            raise ValueError("data_root must not be empty when --local is set")
        return StorageCliConfig(local=True, data_root=data_root)

    s3_bucket = str(explicit_s3_bucket or os.environ.get("EVE_MARKET_S3_BUCKET", "")).strip()
    if not s3_bucket:
        raise ValueError("S3 mode requires --s3-bucket or EVE_MARKET_S3_BUCKET (or pass --local for filesystem mode)")

    raw_prefix = getattr(args, "s3_prefix", None)
    s3_prefix = str(raw_prefix if raw_prefix is not None else os.environ.get("EVE_MARKET_S3_PREFIX", "")).strip()

    raw_endpoint = getattr(args, "s3_endpoint_url", None)
    endpoint_candidate = raw_endpoint if raw_endpoint is not None else os.environ.get("EVE_MARKET_S3_ENDPOINT_URL", "")
    s3_endpoint_url = str(endpoint_candidate).strip() or None

    raw_region = getattr(args, "s3_region", None)
    region_candidate = raw_region if raw_region is not None else os.environ.get("EVE_MARKET_S3_REGION", "")
    s3_region = str(region_candidate).strip() or None

    return StorageCliConfig(
        local=False,
        s3_bucket=s3_bucket,
        s3_prefix=s3_prefix,
        s3_endpoint_url=s3_endpoint_url,
        s3_region=s3_region,
    )


def build_everef_market_history_config(args: argparse.Namespace) -> EverefMarketHistoryCliConfig:
    raw_start = getattr(args, "start_date", None)
    raw_end = getattr(args, "end_date", None)
    start_str = str(raw_start).strip() if raw_start is not None else ""
    end_str = str(raw_end).strip() if raw_end is not None else ""

    if end_str and not start_str:
        raise ValueError("--end-date requires --start-date")

    start_date = parse_iso_date(start_str, field_name="start_date") if start_str else None
    end_date = parse_iso_date(end_str, field_name="end_date") if end_str else None
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ValueError("start_date must be on or before end_date")

    raw_base_url = getattr(args, "everef_base_url", None)
    base_url = (
        str(raw_base_url or os.environ.get("EVE_MARKET_EVEREF_BASE_URL") or DEFAULT_EVEREF_BASE_URL).strip().rstrip("/")
    )
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("everef_base_url must start with http:// or https://")

    http_timeout_seconds = float(getattr(args, "http_timeout_seconds", 30.0))
    if http_timeout_seconds <= 0:
        raise ValueError("http_timeout_seconds must be greater than 0")

    http_max_retries = int(getattr(args, "http_max_retries", 3))
    if http_max_retries < 0:
        raise ValueError("http_max_retries must be non-negative")

    return EverefMarketHistoryCliConfig(
        start_date=start_date,
        end_date=end_date,
        storage=build_storage_config(args),
        everef_base_url=base_url,
        http_timeout_seconds=http_timeout_seconds,
        http_max_retries=http_max_retries,
    )


def build_everef_config(args: argparse.Namespace) -> EverefCliConfig:
    start_date = parse_iso_date(args.start_date, field_name="start_date")
    end_date = parse_iso_date(args.end_date, field_name="end_date")
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")

    return EverefCliConfig(
        start_date=start_date,
        end_date=end_date,
        data_root=args.data_root,
        raw_files=build_raw_files_config(args),
        ducklake=build_ducklake_config(args),
    )


def build_raw_files_config(args: argparse.Namespace) -> RawFilesCliConfig:
    if not args.raw_ledger_url:
        raise ValueError("raw_ledger_url must not be empty")
    if not str(args.raw_ledger_url).startswith(("postgresql://", "postgres://")):
        raise ValueError("raw_ledger_url must be a PostgreSQL URL")
    raw_download_workers = int(args.raw_download_workers)
    if raw_download_workers < 1:
        raise ValueError("raw_download_workers must be at least 1")
    return RawFilesCliConfig(
        raw_root=str(Path(args.data_root) / "raw"),
        raw_ledger_url=args.raw_ledger_url,
        raw_download_workers=raw_download_workers,
    )


def build_everef_order_snapshots_config(args: argparse.Namespace) -> EverefOrderSnapshotsCliConfig:
    start_date = parse_iso_date(args.start_date, field_name="start_date")
    end_date = parse_iso_date(args.end_date, field_name="end_date")
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")

    raw_base_url = getattr(args, "everef_base_url", None)
    base_url = (
        str(raw_base_url or os.environ.get("EVE_MARKET_EVEREF_BASE_URL") or DEFAULT_EVEREF_BASE_URL).strip().rstrip("/")
    )
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("everef_base_url must start with http:// or https://")

    download_workers = int(getattr(args, "download_workers", 4))
    if download_workers < 1:
        raise ValueError("download_workers must be at least 1")

    http_timeout_seconds = float(getattr(args, "http_timeout_seconds", 30.0))
    if http_timeout_seconds <= 0:
        raise ValueError("http_timeout_seconds must be greater than 0")

    http_max_retries = int(getattr(args, "http_max_retries", 3))
    if http_max_retries < 0:
        raise ValueError("http_max_retries must be non-negative")

    return EverefOrderSnapshotsCliConfig(
        storage=build_storage_config(args),
        everef_base_url=base_url,
        start_date=start_date,
        end_date=end_date,
        download_workers=download_workers,
        http_timeout_seconds=http_timeout_seconds,
        http_max_retries=http_max_retries,
    )


def build_everef_references_config(args: argparse.Namespace) -> EverefReferencesCliConfig:
    history = bool(getattr(args, "history", False))
    replay_originals = bool(getattr(args, "replay_originals", False))
    if history and replay_originals:
        raise ValueError("--history and --replay-originals cannot be used together")

    raw_start_date = getattr(args, "start_date", None)
    raw_end_date = getattr(args, "end_date", None)
    start_date_text = raw_start_date.strip() or None if isinstance(raw_start_date, str) else raw_start_date
    end_date_text = raw_end_date.strip() or None if isinstance(raw_end_date, str) else raw_end_date

    if history:
        start_date = (
            parse_iso_date(start_date_text, field_name="start_date")
            if start_date_text is not None
            else DEFAULT_REFERENCE_HISTORY_START_DATE
        )
        end_date = parse_iso_date(end_date_text, field_name="end_date") if end_date_text is not None else None
        if end_date is not None and start_date > end_date:
            raise ValueError("start_date must be on or before end_date")
    elif replay_originals:
        start_date = parse_iso_date(start_date_text, field_name="start_date") if start_date_text is not None else None
        end_date = parse_iso_date(end_date_text, field_name="end_date") if end_date_text is not None else None
        if start_date is not None and end_date is not None and start_date > end_date:
            raise ValueError("start_date must be on or before end_date")
    else:
        if start_date_text is not None:
            raise ValueError("--start-date requires --history or --replay-originals")
        if end_date_text is not None:
            raise ValueError("--end-date requires --history or --replay-originals")
        start_date = None
        end_date = None

    raw_base_url = getattr(args, "everef_base_url", None)
    base_url = (
        str(raw_base_url or os.environ.get("EVE_MARKET_EVEREF_BASE_URL") or DEFAULT_EVEREF_BASE_URL).strip().rstrip("/")
    )
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("everef_base_url must start with http:// or https://")

    download_workers = int(getattr(args, "download_workers", 1))
    if download_workers < 1:
        raise ValueError("download_workers must be at least 1")

    http_timeout_seconds = float(getattr(args, "http_timeout_seconds", 60.0))
    if http_timeout_seconds <= 0:
        raise ValueError("http_timeout_seconds must be greater than 0")

    http_max_retries = int(getattr(args, "http_max_retries", 3))
    if http_max_retries < 0:
        raise ValueError("http_max_retries must be non-negative")

    return EverefReferencesCliConfig(
        storage=build_storage_config(args),
        everef_base_url=base_url,
        history=history,
        replay_originals=replay_originals,
        start_date=start_date,
        end_date=end_date,
        download_workers=download_workers,
        http_timeout_seconds=http_timeout_seconds,
        http_max_retries=http_max_retries,
    )


def build_ducklake_config(args: argparse.Namespace) -> DuckLakeCliConfig:
    timeout_seconds = float(args.ducklake_lock_wait_timeout_seconds)
    if timeout_seconds <= 0:
        raise ValueError("ducklake_lock_wait_timeout_seconds must be greater than 0")
    pg_pool_max_connections = int(args.ducklake_pg_pool_max_connections)
    if pg_pool_max_connections < 0:
        raise ValueError("ducklake_pg_pool_max_connections must be non-negative")
    pg_pool_wait_timeout_millis = int(args.ducklake_pg_pool_wait_timeout_millis)
    if pg_pool_wait_timeout_millis <= 0:
        raise ValueError("ducklake_pg_pool_wait_timeout_millis must be greater than 0")
    pg_pool_acquire_mode = str(args.ducklake_pg_pool_acquire_mode)
    if pg_pool_acquire_mode not in {"force", "wait", "try"}:
        raise ValueError("ducklake_pg_pool_acquire_mode must be one of: force, wait, try")
    return DuckLakeCliConfig(
        ducklake_catalog=args.ducklake_catalog,
        ducklake_metadata_schema=args.ducklake_metadata_schema,
        lock_wait_timeout_seconds=timeout_seconds,
        pg_pool_max_connections=pg_pool_max_connections,
        pg_pool_wait_timeout_millis=pg_pool_wait_timeout_millis,
        pg_pool_acquire_mode=pg_pool_acquire_mode,
    )


def build_ducklake_bootstrap_config(args: argparse.Namespace) -> DuckLakeBootstrapCliConfig:
    return DuckLakeBootstrapCliConfig(
        data_root=args.data_root,
        ducklake=build_ducklake_config(args),
    )
