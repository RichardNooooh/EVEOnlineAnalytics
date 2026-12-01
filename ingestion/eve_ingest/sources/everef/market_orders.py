from __future__ import annotations

import logging
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from eve_ingest.sources.everef.market_history import build_storage_backend
from eve_ingest.sources.everef.order_snapshots_client import (
    EverefOrderSnapshotsClient,
    ListedOrderSnapshot,
)
from eve_ingest.sources.everef.order_snapshots_validation import (
    parse_and_validate_market_orders_archive,
    parse_snapshot_timestamp,
    write_order_snapshot_parquet,
)
from eve_ingest.storage import (
    StorageBackend,
    market_orders_original_key,
    market_orders_typed_key,
)
from eve_ingest.util import iter_dates

if TYPE_CHECKING:
    from datetime import date

    from eve_ingest.cli.config import EverefOrderSnapshotsCliConfig

logger = logging.getLogger(__name__)

MARKET_ORDERS_URL_PREFIX = "market-orders/history"
_SNAPSHOT_RE = re.compile(r'href="[^"]*(market-orders-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.v3\.csv\.bz2)"')


@dataclass
class OrderSnapshotSummary:
    discovered_snapshots: int = 0
    skipped_snapshots: list[str] = field(default_factory=list)
    published_snapshots: dict[str, int] = field(default_factory=dict)
    failed_snapshots: dict[str, str] = field(default_factory=dict)


def parse_market_orders_snapshot_time(filename: str) -> str:
    prefix = "market-orders-"
    suffix = ".v3.csv.bz2"
    if not filename.startswith(prefix) or not filename.endswith(suffix):
        raise ValueError(f"Unexpected Everef market-orders filename: {filename!r}")
    return filename.removeprefix(prefix).removesuffix(suffix)


def _process_single_market_orders_snapshot(
    *,
    snapshot: ListedOrderSnapshot,
    storage: StorageBackend,
    client: EverefOrderSnapshotsClient,
    scratch_root: Path | None,
) -> tuple[str, int, bool]:
    snapshot_time = parse_market_orders_snapshot_time(snapshot.filename)
    snapshot_ts = parse_snapshot_timestamp(snapshot_time)
    original_key = market_orders_original_key(snapshot.source_date, snapshot_time)
    typed_key = market_orders_typed_key(snapshot.source_date, snapshot_time)

    has_original = storage.exists(original_key)
    has_typed = storage.exists(typed_key)
    if has_original and has_typed:
        return snapshot_time, 0, True

    with tempfile.TemporaryDirectory(
        prefix=f"market-orders-{snapshot_time}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)
        archive_path = scratch / snapshot.filename
        downloaded = False
        if has_original:
            if not storage.read_to_file(original_key, archive_path):
                client.download_snapshot(snapshot.url, archive_path)
                downloaded = True
        else:
            client.download_snapshot(snapshot.url, archive_path)
            downloaded = True

        table = parse_and_validate_market_orders_archive(archive_path, snapshot_ts=snapshot_ts)
        parquet_path = scratch / f"market-orders-{snapshot_time}.parquet"
        write_order_snapshot_parquet(table, parquet_path)

        if downloaded:
            storage.write_file(original_key, archive_path)
        storage.write_file(typed_key, parquet_path)

        logger.info(
            "Published Everef market-orders snapshot snapshot_time=%s rows=%d downloaded=%s",
            snapshot_time,
            table.num_rows,
            downloaded,
        )
        return snapshot_time, table.num_rows, False


def acquire_market_order_snapshots(
    *,
    storage: StorageBackend,
    client: EverefOrderSnapshotsClient,
    start_date: date,
    end_date: date,
    download_workers: int = 4,
    scratch_root: Path | None = None,
) -> OrderSnapshotSummary:
    """Acquire Everef v3 market-order snapshots and publish typed Parquet without DuckLake."""
    if start_date > end_date:
        raise ValueError("start_date must be on or before end_date")
    if download_workers < 1:
        raise ValueError("download_workers must be at least 1")

    summary = OrderSnapshotSummary()
    candidates: list[ListedOrderSnapshot] = []
    for d in iter_dates(start_date, end_date):
        candidates.extend(
            client.list_day_snapshots(
                url_prefix=MARKET_ORDERS_URL_PREFIX,
                source_date=d,
                filename_pattern=_SNAPSHOT_RE,
            )
        )
    summary.discovered_snapshots = len(candidates)

    if download_workers == 1 or len(candidates) <= 1:
        for snapshot in candidates:
            try:
                snapshot_id, rows, skipped = _process_single_market_orders_snapshot(
                    snapshot=snapshot,
                    storage=storage,
                    client=client,
                    scratch_root=scratch_root,
                )
                if skipped:
                    summary.skipped_snapshots.append(snapshot_id)
                else:
                    summary.published_snapshots[snapshot_id] = rows
            except Exception as exc:
                logger.exception("Failed market-orders snapshot filename=%s url=%s", snapshot.filename, snapshot.url)
                summary.failed_snapshots[snapshot.filename] = str(exc)
    else:
        with ThreadPoolExecutor(max_workers=download_workers) as executor:
            future_to_snap = {
                executor.submit(
                    _process_single_market_orders_snapshot,
                    snapshot=snapshot,
                    storage=storage,
                    client=client,
                    scratch_root=scratch_root,
                ): snapshot
                for snapshot in candidates
            }
            for future in as_completed(future_to_snap):
                snapshot = future_to_snap[future]
                try:
                    snapshot_id, rows, skipped = future.result()
                    if skipped:
                        summary.skipped_snapshots.append(snapshot_id)
                    else:
                        summary.published_snapshots[snapshot_id] = rows
                except Exception as exc:
                    logger.exception(
                        "Failed market-orders snapshot filename=%s url=%s",
                        snapshot.filename,
                        snapshot.url,
                    )
                    summary.failed_snapshots[snapshot.filename] = str(exc)

    summary.skipped_snapshots.sort()
    logger.info(
        "Everef market-orders summary storage=%s discovered=%d skipped=%d published=%d failed=%d",
        storage.describe(),
        summary.discovered_snapshots,
        len(summary.skipped_snapshots),
        len(summary.published_snapshots),
        len(summary.failed_snapshots),
    )
    return summary


def run_pipeline(config: EverefOrderSnapshotsCliConfig) -> int:
    storage = build_storage_backend(config.storage)
    with EverefOrderSnapshotsClient(
        base_url=config.everef_base_url,
        timeout_seconds=config.http_timeout_seconds,
        max_retries=config.http_max_retries,
    ) as client:
        summary = acquire_market_order_snapshots(
            storage=storage,
            client=client,
            start_date=config.start_date,
            end_date=config.end_date,
            download_workers=config.download_workers,
        )
    return 1 if summary.failed_snapshots else 0
