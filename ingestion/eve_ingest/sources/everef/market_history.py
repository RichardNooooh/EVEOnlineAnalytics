from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from eve_ingest.sources.everef.market_history_client import EverefMarketHistoryClient
from eve_ingest.sources.everef.market_history_validation import (
    parse_and_validate_market_history_archive,
    write_market_history_parquet,
)
from eve_ingest.storage import (
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    LocalFilesystemStorage,
    S3Storage,
    StorageBackend,
    market_history_original_key,
    market_history_typed_key,
)
from eve_ingest.util import iter_dates

if TYPE_CHECKING:
    from collections.abc import Mapping

    from eve_ingest.cli.config import EverefMarketHistoryCliConfig, StorageCliConfig

logger = logging.getLogger(__name__)


@dataclass
class MarketHistoryBackfillSummary:
    requested_dates: int = 0
    listed_dates: list[str] = field(default_factory=list)
    unlisted_dates: list[str] = field(default_factory=list)
    already_accepted_dates: list[str] = field(default_factory=list)
    published_dates: dict[str, int] = field(default_factory=dict)
    failed_dates: dict[str, str] = field(default_factory=dict)


def load_accepted_counts(storage: StorageBackend) -> dict[str, int]:
    """Read accepted market-date row counts from durable storage."""
    raw = storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY)
    if raw is None:
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Accepted row-count index is not valid UTF-8 JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"Accepted row-count index must be a JSON object, got {type(payload).__name__}")

    counts: dict[str, int] = {}
    for raw_key, raw_value in payload.items():
        if not isinstance(raw_key, str):
            raise ValueError(f"Accepted row-count key must be a YYYY-MM-DD string, got {raw_key!r}")
        try:
            parsed = date.fromisoformat(raw_key)
        except ValueError as exc:
            raise ValueError(f"Accepted row-count key is not a valid ISO date: {raw_key!r}") from exc
        if parsed.isoformat() != raw_key:
            raise ValueError(f"Accepted row-count key must be canonical YYYY-MM-DD, got {raw_key!r}")
        if not isinstance(raw_value, int) or isinstance(raw_value, bool) or raw_value < 0:
            raise ValueError(f"Accepted row count for {raw_key} must be a non-negative integer, got {raw_value!r}")
        counts[raw_key] = raw_value
    return counts


def save_accepted_counts(storage: StorageBackend, counts: Mapping[str, int]) -> None:
    """Persist accepted market-date row counts as deterministic UTF-8 JSON."""
    serialized = json.dumps(dict(sorted(counts.items())), indent=2, sort_keys=True) + "\n"
    storage.write_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY, serialized.encode("utf-8"))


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


def backfill_market_history(
    *,
    start_date: date,
    end_date: date,
    storage: StorageBackend,
    client: EverefMarketHistoryClient,
    scratch_root: Path | None = None,
) -> MarketHistoryBackfillSummary:
    """Backfill missing listed Everef market-history dates in [start_date, end_date]."""
    accepted_counts = load_accepted_counts(storage)
    totals = client.fetch_totals()
    summary = MarketHistoryBackfillSummary()

    for market_date in iter_dates(start_date, end_date):
        summary.requested_dates += 1
        date_str = market_date.isoformat()

        if date_str not in totals:
            logger.info("Skipping unlisted market date market_date=%s", date_str)
            summary.unlisted_dates.append(date_str)
            continue

        summary.listed_dates.append(date_str)

        if date_str in accepted_counts:
            logger.info(
                "Skipping already accepted market date market_date=%s accepted_rows=%d",
                date_str,
                accepted_counts[date_str],
            )
            summary.already_accepted_dates.append(date_str)
            continue

        try:
            validated_rows = _publish_missing_date(
                market_date=market_date,
                storage=storage,
                client=client,
                accepted_counts=accepted_counts,
                scratch_root=scratch_root,
            )
        except Exception as exc:
            logger.exception("Failed market history backfill market_date=%s", date_str)
            summary.failed_dates[date_str] = str(exc)
            continue

        accepted_counts[date_str] = validated_rows
        summary.published_dates[date_str] = validated_rows

    logger.info(
        "Market history backfill summary storage=%s requested=%d listed=%d unlisted=%d already_accepted=%d published=%d failed=%d",
        storage.describe(),
        summary.requested_dates,
        len(summary.listed_dates),
        len(summary.unlisted_dates),
        len(summary.already_accepted_dates),
        len(summary.published_dates),
        len(summary.failed_dates),
    )
    return summary


def _publish_missing_date(
    *,
    market_date: date,
    storage: StorageBackend,
    client: EverefMarketHistoryClient,
    accepted_counts: Mapping[str, int],
    scratch_root: Path | None,
) -> int:
    date_str = market_date.isoformat()
    with tempfile.TemporaryDirectory(
        prefix=f"market-history-{date_str}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)
        archive_path = scratch / f"market-history-{date_str}.csv.bz2"
        parquet_path = scratch / f"{date_str}.parquet"

        client.download_archive(market_date, archive_path)
        table = parse_and_validate_market_history_archive(archive_path, expected_date=market_date)
        validated_rows = table.num_rows
        write_market_history_parquet(table, parquet_path)

        original_key = market_history_original_key(market_date)
        typed_key = market_history_typed_key(market_date)

        storage.write_file(original_key, archive_path)
        storage.write_file(typed_key, parquet_path)

        next_counts = dict(accepted_counts)
        next_counts[date_str] = validated_rows
        save_accepted_counts(storage, next_counts)

        logger.info(
            "Published market history date market_date=%s validated_rows=%d original_key=%s typed_key=%s",
            date_str,
            validated_rows,
            original_key,
            typed_key,
        )
        return validated_rows


def run_pipeline(config: EverefMarketHistoryCliConfig) -> int:
    storage = build_storage_backend(config.storage)
    with EverefMarketHistoryClient(
        base_url=config.everef_base_url,
        timeout_seconds=config.http_timeout_seconds,
        max_retries=config.http_max_retries,
    ) as client:
        summary = backfill_market_history(
            start_date=config.start_date,
            end_date=config.end_date,
            storage=storage,
            client=client,
        )
    return 1 if summary.failed_dates else 0
