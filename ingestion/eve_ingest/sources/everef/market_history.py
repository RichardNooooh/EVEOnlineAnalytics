from __future__ import annotations

import io
import json
import logging
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pyarrow.parquet as pq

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

    import pyarrow as pa

    from eve_ingest.cli.config import EverefMarketHistoryCliConfig, StorageCliConfig

logger = logging.getLogger(__name__)

MARKET_HISTORY_MIN_DATE = date(2022, 6, 1)


class MarketHistoryShrinkError(ValueError):
    """Raised when a candidate archive would shrink accepted or already-published history."""


@dataclass
class MarketHistoryBackfillSummary:
    requested_dates: int = 0
    listed_dates: list[str] = field(default_factory=list)
    unlisted_dates: list[str] = field(default_factory=list)
    already_accepted_dates: list[str] = field(default_factory=list)
    unchanged_recheck_dates: list[str] = field(default_factory=list)
    published_dates: dict[str, int] = field(default_factory=dict)
    failed_dates: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _PreparedCandidate:
    archive_path: Path
    table: pa.Table
    write_original: bool
    mismatch_warned: bool = False


@dataclass(frozen=True)
class _DateProcessResult:
    published: bool
    validated_rows: int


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
    start_date: date | None = None,
    end_date: date | None = None,
    storage: StorageBackend,
    client: EverefMarketHistoryClient,
    scratch_root: Path | None = None,
) -> MarketHistoryBackfillSummary:
    """Refresh or backfill missing and growing Everef market-history dates without shrinking history."""
    if (start_date is None) != (end_date is None):
        raise ValueError(
            "Provide both start_date and end_date for a bounded backfill, "
            "or omit both for a full refresh from 2022-06-01"
        )
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ValueError("start_date must be on or before end_date")

    accepted_counts = load_accepted_counts(storage)
    totals = client.fetch_totals()
    summary = MarketHistoryBackfillSummary()

    if start_date is None and end_date is None:
        candidate_dates = sorted(
            parsed for raw_date in totals if (parsed := date.fromisoformat(raw_date)) >= MARKET_HISTORY_MIN_DATE
        )
    else:
        assert start_date is not None and end_date is not None
        candidate_dates = list(iter_dates(start_date, end_date))

    for market_date in candidate_dates:
        summary.requested_dates += 1
        date_str = market_date.isoformat()

        if date_str not in totals:
            logger.info("Skipping unlisted market date market_date=%s", date_str)
            summary.unlisted_dates.append(date_str)
            continue

        summary.listed_dates.append(date_str)
        advertised_rows = totals[date_str]
        accepted_rows = accepted_counts.get(date_str)

        if accepted_rows is not None:
            if advertised_rows == accepted_rows:
                logger.info(
                    "Skipping unchanged accepted market date market_date=%s accepted_rows=%d",
                    date_str,
                    accepted_rows,
                )
                summary.already_accepted_dates.append(date_str)
                continue
            if advertised_rows < accepted_rows:
                logger.warning(
                    "Skipping market date where totals.json count is lower than accepted count "
                    "market_date=%s advertised_rows=%d accepted_rows=%d",
                    date_str,
                    advertised_rows,
                    accepted_rows,
                )
                summary.already_accepted_dates.append(date_str)
                continue

        try:
            result = _process_selected_date(
                market_date=market_date,
                advertised_rows=advertised_rows,
                accepted_rows=accepted_rows,
                storage=storage,
                client=client,
                accepted_counts=accepted_counts,
                scratch_root=scratch_root,
            )
        except MarketHistoryShrinkError as exc:
            logger.error("%s", exc)
            summary.failed_dates[date_str] = str(exc)
            continue
        except Exception as exc:
            logger.exception("Failed market history backfill market_date=%s", date_str)
            summary.failed_dates[date_str] = str(exc)
            continue

        if result.published:
            accepted_counts[date_str] = result.validated_rows
            summary.published_dates[date_str] = result.validated_rows
        else:
            summary.unchanged_recheck_dates.append(date_str)

    logger.info(
        "Market history backfill summary storage=%s requested=%d listed=%d unlisted=%d "
        "already_accepted=%d unchanged_recheck=%d published=%d failed=%d",
        storage.describe(),
        summary.requested_dates,
        len(summary.listed_dates),
        len(summary.unlisted_dates),
        len(summary.already_accepted_dates),
        len(summary.unchanged_recheck_dates),
        len(summary.published_dates),
        len(summary.failed_dates),
    )
    return summary


def _read_existing_parquet_row_count(
    storage: StorageBackend,
    typed_key: str,
    *,
    market_date: date,
) -> int | None:
    if not storage.exists(typed_key):
        return None
    raw = storage.read_bytes(typed_key)
    if raw is None:
        return None
    try:
        return int(pq.ParquetFile(io.BytesIO(raw)).metadata.num_rows)
    except Exception as exc:
        logger.warning(
            "Existing published Parquet is unreadable and cannot provide a row-count floor "
            "market_date=%s typed_key=%s error=%s",
            market_date.isoformat(),
            typed_key,
            exc,
        )
        return None


def _prepare_candidate_archive(
    *,
    market_date: date,
    advertised_rows: int,
    accepted_rows: int | None,
    original_key: str,
    storage: StorageBackend,
    client: EverefMarketHistoryClient,
    scratch: Path,
) -> _PreparedCandidate:
    date_str = market_date.isoformat()

    if accepted_rows is None and storage.exists(original_key):
        raw_original = storage.read_bytes(original_key)
        if raw_original is not None:
            local_archive_path = scratch / f"existing-market-history-{date_str}.csv.bz2"
            local_archive_path.write_bytes(raw_original)
            local_table = parse_and_validate_market_history_archive(local_archive_path, expected_date=market_date)
            local_rows = local_table.num_rows

            if local_rows == advertised_rows:
                logger.info(
                    "Reusing validated local market history original market_date=%s local_rows=%d",
                    date_str,
                    local_rows,
                )
                return _PreparedCandidate(
                    archive_path=local_archive_path,
                    table=local_table,
                    write_original=False,
                )

            if local_rows > advertised_rows:
                logger.warning(
                    "Validated local market history original has more rows than totals.json; "
                    "reusing local archive without shrinking market_date=%s local_rows=%d advertised_rows=%d",
                    date_str,
                    local_rows,
                    advertised_rows,
                )
                return _PreparedCandidate(
                    archive_path=local_archive_path,
                    table=local_table,
                    write_original=False,
                    mismatch_warned=True,
                )

            logger.info(
                "Validated local market history original has fewer rows than totals.json; "
                "redownloading from Everef market_date=%s local_rows=%d advertised_rows=%d",
                date_str,
                local_rows,
                advertised_rows,
            )
            remote_archive_path = scratch / f"market-history-{date_str}.csv.bz2"
            client.download_archive(market_date, remote_archive_path)
            remote_table = parse_and_validate_market_history_archive(remote_archive_path, expected_date=market_date)
            remote_rows = remote_table.num_rows

            if remote_rows < local_rows:
                raise MarketHistoryShrinkError(
                    f"Rejecting smaller remote market history archive for {date_str}: "
                    f"remote_rows={remote_rows} < local_original_rows={local_rows} "
                    f"(advertised_rows={advertised_rows})"
                )

            if remote_rows > local_rows:
                return _PreparedCandidate(
                    archive_path=remote_archive_path,
                    table=remote_table,
                    write_original=True,
                )

            logger.warning(
                "Redownloaded market history archive matches local original and is below totals.json; "
                "accepting local rows market_date=%s local_rows=%d remote_rows=%d advertised_rows=%d",
                date_str,
                local_rows,
                remote_rows,
                advertised_rows,
            )
            return _PreparedCandidate(
                archive_path=local_archive_path,
                table=local_table,
                write_original=False,
                mismatch_warned=True,
            )

    remote_archive_path = scratch / f"market-history-{date_str}.csv.bz2"
    client.download_archive(market_date, remote_archive_path)
    remote_table = parse_and_validate_market_history_archive(remote_archive_path, expected_date=market_date)
    return _PreparedCandidate(
        archive_path=remote_archive_path,
        table=remote_table,
        write_original=True,
    )


def _process_selected_date(
    *,
    market_date: date,
    advertised_rows: int,
    accepted_rows: int | None,
    storage: StorageBackend,
    client: EverefMarketHistoryClient,
    accepted_counts: Mapping[str, int],
    scratch_root: Path | None,
) -> _DateProcessResult:
    date_str = market_date.isoformat()
    original_key = market_history_original_key(market_date)
    typed_key = market_history_typed_key(market_date)

    existing_published_rows = _read_existing_parquet_row_count(storage, typed_key, market_date=market_date)
    min_allowed_rows: int | None
    if accepted_rows is not None or existing_published_rows is not None:
        min_allowed_rows = max(
            accepted_rows if accepted_rows is not None else 0,
            existing_published_rows if existing_published_rows is not None else 0,
        )
    else:
        min_allowed_rows = None

    with tempfile.TemporaryDirectory(
        prefix=f"market-history-{date_str}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)
        candidate = _prepare_candidate_archive(
            market_date=market_date,
            advertised_rows=advertised_rows,
            accepted_rows=accepted_rows,
            original_key=original_key,
            storage=storage,
            client=client,
            scratch=scratch,
        )
        validated_rows = candidate.table.num_rows

        if min_allowed_rows is not None and validated_rows < min_allowed_rows:
            raise MarketHistoryShrinkError(
                f"Rejecting smaller market history archive for {date_str}: "
                f"validated_rows={validated_rows} < min_allowed_rows={min_allowed_rows} "
                f"(accepted_rows={accepted_rows}, existing_published_rows={existing_published_rows}, "
                f"advertised_rows={advertised_rows})"
            )

        if (
            accepted_rows is not None
            and validated_rows == accepted_rows
            and existing_published_rows in (None, accepted_rows)
        ):
            logger.warning(
                "Market history archive did not grow on recheck; leaving files and accepted counts unchanged "
                "market_date=%s advertised_rows=%d validated_rows=%d accepted_rows=%d",
                date_str,
                advertised_rows,
                validated_rows,
                accepted_rows,
            )
            return _DateProcessResult(published=False, validated_rows=validated_rows)

        if (
            existing_published_rows is not None
            and validated_rows == existing_published_rows
            and (accepted_rows is None or accepted_rows < validated_rows)
        ):
            if validated_rows != advertised_rows and not candidate.mismatch_warned:
                logger.warning(
                    "Converging interrupted market history publication with row-count mismatch "
                    "market_date=%s advertised_rows=%d validated_rows=%d previous_accepted_rows=%s",
                    date_str,
                    advertised_rows,
                    validated_rows,
                    accepted_rows,
                )
            if candidate.write_original or not storage.exists(original_key):
                storage.write_file(original_key, candidate.archive_path)

            next_counts = dict(accepted_counts)
            next_counts[date_str] = validated_rows
            save_accepted_counts(storage, next_counts)

            logger.info(
                "Converged interrupted market history date market_date=%s validated_rows=%d "
                "original_key=%s typed_key=%s",
                date_str,
                validated_rows,
                original_key,
                typed_key,
            )
            return _DateProcessResult(published=True, validated_rows=validated_rows)

        if validated_rows != advertised_rows and not candidate.mismatch_warned:
            logger.warning(
                "Accepting market history archive whose validated row count differs from totals.json "
                "market_date=%s advertised_rows=%d validated_rows=%d previous_accepted_rows=%s",
                date_str,
                advertised_rows,
                validated_rows,
                accepted_rows,
            )

        parquet_path = scratch / f"{date_str}.parquet"
        write_market_history_parquet(candidate.table, parquet_path)

        if candidate.write_original or not storage.exists(original_key):
            storage.write_file(original_key, candidate.archive_path)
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
        return _DateProcessResult(published=True, validated_rows=validated_rows)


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
