from __future__ import annotations

import gzip
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

import duckdb
import pytest
from eve_ingest.cli.config import EverefOrderSnapshotsCliConfig, StorageCliConfig
from eve_ingest.sources.everef.fuzzwork_orders import (
    acquire_fuzzwork_order_snapshots,
    parse_fuzzwork_snapshot_identity,
    run_pipeline,
)
from eve_ingest.sources.everef.order_snapshots_client import EverefOrderSnapshotsClient
from eve_ingest.storage import (
    LocalFilesystemStorage,
    fuzzwork_orders_original_key,
    fuzzwork_orders_typed_key,
)
from tests.sources.everef.test_market_orders import OrderSnapshotFixtureServer

if TYPE_CHECKING:
    from pathlib import Path


def make_fuzzwork_orders_gz(rows: list[str]) -> bytes:
    tsv_text = "".join(f"{row}\n" for row in rows)
    return gzip.compress(tsv_text.encode("utf-8"))


def test_parse_fuzzwork_snapshot_identity() -> None:
    assert parse_fuzzwork_snapshot_identity("fuzzwork-orderset-98765-2026-01-01_00-10-00.csv.gz") == (
        98765,
        "2026-01-01_00-10-00",
    )
    with pytest.raises(ValueError, match="Unexpected Fuzzwork orders filename"):
        parse_fuzzwork_snapshot_identity("wrong-file.csv.gz")


def test_fuzzwork_orders_parquet_replay_idempotency_and_multi_snapshot_duckdb(tmp_path: Path) -> None:
    d = date(2026, 1, 1)
    f1 = "fuzzwork-orderset-101-2026-01-01_00-10-00.csv.gz"
    f2 = "fuzzwork-orderset-102-2026-01-01_00-20-00.csv.gz"

    # Same order_id=2001 appears in both order sets with distinct order_set_id + snapshot_ts
    snap1 = make_fuzzwork_orders_gz(
        [
            "2001\t34\t2026-01-01T00:00:00Z\tfalse\t500\t500\t1\t4.50\t60003760\tregion\t90\t10000002\t101",
            "2002\t35\t2026-01-01T00:01:00Z\ttrue\t100\t100\t1\t10.00\t60003760\tstation\t30\t10000002\t101",
        ]
    )
    snap2 = make_fuzzwork_orders_gz(
        [
            "2001\t34\t2026-01-01T00:00:00Z\tfalse\t300\t500\t1\t4.50\t60003760\tregion\t90\t10000002\t102",
        ]
    )

    listings = {"/fuzzwork/ordersets/2026/2026-01-01/": [f1, f2]}
    archives = {
        f"/fuzzwork/ordersets/2026/2026-01-01/{f1}": snap1,
        f"/fuzzwork/ordersets/2026/2026-01-01/{f2}": snap2,
    }

    data_root = tmp_path / "data"
    storage = LocalFilesystemStorage(data_root)
    with OrderSnapshotFixtureServer(listings=listings, archives=archives) as server:
        config = EverefOrderSnapshotsCliConfig(
            storage=StorageCliConfig(local=True, data_root=str(data_root)),
            everef_base_url=server.base_url,
            start_date=d,
            end_date=d,
            download_workers=2,
            http_max_retries=0,
        )
        assert run_pipeline(config) == 0

        # Replay skips both without downloading or duplicating rows
        server.requested_paths.clear()
        assert run_pipeline(config) == 0
        assert server.requested_paths == ["/fuzzwork/ordersets/2026/2026-01-01/"]

        # Remove typed Parquet while keeping original: converges without re-downloading
        storage.resolve_path(fuzzwork_orders_typed_key(d, 101, "2026-01-01_00-10-00")).unlink()
        server.requested_paths.clear()
        assert run_pipeline(config) == 0
        assert not any(p.endswith(".gz") for p in server.requested_paths)

    assert storage.read_bytes(fuzzwork_orders_original_key(d, 101, "2026-01-01_00-10-00")) == snap1
    assert storage.read_bytes(fuzzwork_orders_original_key(d, 102, "2026-01-01_00-20-00")) == snap2

    con = duckdb.connect(":memory:")
    try:
        cols = {
            row[0]
            for row in con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{data_root}/typed/everef/fuzzwork-orders/source_date=*/*.parquet', hive_partitioning=true)"
            ).fetchall()
        }
        assert "order_set_id" in cols
        assert "snapshot_ts" in cols
        assert "source_ref_id" not in cols

        rows = con.execute(
            f"""
            SELECT order_id, order_set_id, volume_remain, snapshot_ts
            FROM read_parquet('{data_root}/typed/everef/fuzzwork-orders/source_date=*/*.parquet', hive_partitioning=true)
            WHERE order_id = 2001
            ORDER BY order_set_id
            """
        ).fetchall()
        assert rows == [
            (2001, 101, 500, datetime(2026, 1, 1, 0, 10, 0, tzinfo=UTC)),
            (2001, 102, 300, datetime(2026, 1, 1, 0, 20, 0, tzinfo=UTC)),
        ]
        total = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{data_root}/typed/everef/fuzzwork-orders/source_date=*/*.parquet', hive_partitioning=true)"
        ).fetchone()
        assert total == (3,)
    finally:
        con.close()


def test_fuzzwork_orders_rejects_mismatched_order_set_id(tmp_path: Path) -> None:
    d = date(2026, 1, 2)
    fname = "fuzzwork-orderset-200-2026-01-02_01-00-00.csv.gz"
    bad_payload = make_fuzzwork_orders_gz(
        [
            "2001\t34\t2026-01-02T00:00:00Z\tfalse\t500\t500\t1\t4.50\t60003760\tregion\t90\t10000002\t999",
        ]
    )
    storage = LocalFilesystemStorage(tmp_path / "data")
    with (
        OrderSnapshotFixtureServer(
            listings={"/fuzzwork/ordersets/2026/2026-01-02/": [fname]},
            archives={f"/fuzzwork/ordersets/2026/2026-01-02/{fname}": bad_payload},
        ) as server,
        EverefOrderSnapshotsClient(base_url=server.base_url, max_retries=0) as client,
    ):
        summary = acquire_fuzzwork_order_snapshots(
            storage=storage,
            client=client,
            start_date=d,
            end_date=d,
            download_workers=1,
        )

    assert fname in summary.failed_snapshots
    assert "order_set_id != 200" in summary.failed_snapshots[fname]
    assert not storage.exists(fuzzwork_orders_typed_key(d, 200, "2026-01-02_01-00-00"))
