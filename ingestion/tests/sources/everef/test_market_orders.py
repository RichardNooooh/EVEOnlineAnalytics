from __future__ import annotations

import bz2
import threading
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import duckdb
import pytest
from eve_ingest.cli.config import EverefOrderSnapshotsCliConfig, StorageCliConfig
from eve_ingest.sources.everef.market_orders import (
    acquire_market_order_snapshots,
    parse_market_orders_snapshot_time,
    run_pipeline,
)
from eve_ingest.sources.everef.order_snapshots_client import EverefOrderSnapshotsClient
from eve_ingest.storage import (
    LocalFilesystemStorage,
    market_orders_original_key,
    market_orders_typed_key,
)

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

_HEADER = (
    "duration,is_buy_order,issued,location_id,min_volume,order_id,price,range,"
    "system_id,type_id,volume_remain,volume_total,http_last_modified,station_id,region_id,constellation_id\n"
)


def make_market_orders_bz2(rows: list[str]) -> bytes:
    csv_text = _HEADER + "".join(f"{row}\n" for row in rows)
    return bz2.compress(csv_text.encode("utf-8"))


class OrderSnapshotFixtureServer:
    """In-process HTTP server serving Everef / Fuzzwork daily directory listings and archives."""

    def __init__(self, *, listings: dict[str, list[str]], archives: dict[str, bytes]) -> None:
        self.listings = listings
        self.archives = archives
        self.requested_paths: list[str] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> OrderSnapshotFixtureServer:
        fixture = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                with fixture._lock:
                    fixture.requested_paths.append(self.path)
                if self.path in fixture.listings:
                    links = "\n".join(f'<a href="{name}">{name}</a>' for name in fixture.listings[self.path])
                    body = f"<html><body>{links}</body></html>".encode()
                    self._send(200, "text/html", body)
                    return
                if self.path in fixture.archives:
                    self._send(200, "application/octet-stream", fixture.archives[self.path])
                    return
                self.send_response(404)
                self.end_headers()

            def _send(self, status: int, content_type: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def test_parse_market_orders_snapshot_time() -> None:
    assert parse_market_orders_snapshot_time("market-orders-2026-01-01_00-05-00.v3.csv.bz2") == "2026-01-01_00-05-00"
    with pytest.raises(ValueError, match="Unexpected Everef market-orders filename"):
        parse_market_orders_snapshot_time("market-orders-2026-01-01_00-05-00.v2.csv.bz2")


def test_market_orders_parquet_replay_idempotency_and_multi_snapshot_duckdb(tmp_path: Path) -> None:
    d = date(2026, 1, 1)
    f1 = "market-orders-2026-01-01_00-05-00.v3.csv.bz2"
    f2 = "market-orders-2026-01-01_00-10-00.v3.csv.bz2"

    # Same order_id=1001 appears in both snapshots with updated volume_remain
    snap1 = make_market_orders_bz2(
        [
            "90,false,2026-01-01T00:00:00Z,60003760,1,1001,4.50,region,30000142,34,1000,1000,2026-01-01T00:04:00Z,60003760,10000002,20000020",
            "30,true,2026-01-01T00:01:00Z,60003760,1,1002,4.10,station,30000142,34,500,500,2026-01-01T00:04:00Z,60003760,10000002,20000020",
        ]
    )
    snap2 = make_market_orders_bz2(
        [
            "90,false,2026-01-01T00:00:00Z,60003760,1,1001,4.50,region,30000142,34,750,1000,2026-01-01T00:09:00Z,60003760,10000002,20000020",
        ]
    )

    listings = {"/market-orders/history/2026/2026-01-01/": [f1, f2]}
    archives = {
        f"/market-orders/history/2026/2026-01-01/{f1}": snap1,
        f"/market-orders/history/2026/2026-01-01/{f2}": snap2,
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

        # Replay same date range: skips both with zero archive downloads and zero duplicate rows
        server.requested_paths.clear()
        assert run_pipeline(config) == 0
        assert server.requested_paths == ["/market-orders/history/2026/2026-01-01/"]

        # Remove one typed Parquet while keeping original: converges without re-downloading
        storage.resolve_path(market_orders_typed_key(d, "2026-01-01_00-05-00")).unlink()
        server.requested_paths.clear()
        assert run_pipeline(config) == 0
        assert not any(p.endswith(".bz2") for p in server.requested_paths)

    assert storage.read_bytes(market_orders_original_key(d, "2026-01-01_00-05-00")) == snap1
    assert storage.read_bytes(market_orders_original_key(d, "2026-01-01_00-10-00")) == snap2

    con = duckdb.connect(":memory:")
    try:
        cols = {
            row[0]
            for row in con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{data_root}/typed/everef/market-orders/source_date=*/*.parquet', hive_partitioning=true)"
            ).fetchall()
        }
        assert "snapshot_ts" in cols
        assert "source_date" in cols
        assert "expires" not in cols
        assert "reported_by" not in cols
        assert "source_ref_id" not in cols

        rows = con.execute(
            f"""
            SELECT order_id, volume_remain, snapshot_ts
            FROM read_parquet('{data_root}/typed/everef/market-orders/source_date=*/*.parquet', hive_partitioning=true)
            WHERE order_id = 1001
            ORDER BY snapshot_ts
            """
        ).fetchall()
        assert rows == [
            (1001, 1000, datetime(2026, 1, 1, 0, 5, 0, tzinfo=UTC)),
            (1001, 750, datetime(2026, 1, 1, 0, 10, 0, tzinfo=UTC)),
        ]
        total = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{data_root}/typed/everef/market-orders/source_date=*/*.parquet', hive_partitioning=true)"
        ).fetchone()
        assert total == (3,)
    finally:
        con.close()


def test_market_orders_rejects_duplicate_order_id_within_snapshot(tmp_path: Path) -> None:
    d = date(2026, 1, 2)
    fname = "market-orders-2026-01-02_01-00-00.v3.csv.bz2"
    dup_payload = make_market_orders_bz2(
        [
            "90,false,2026-01-02T00:00:00Z,60003760,1,5555,4.50,region,30000142,34,100,100,2026-01-02T00:59:00Z,60003760,10000002,20000020",
            "90,false,2026-01-02T00:00:00Z,60003760,1,5555,4.50,region,30000142,34,100,100,2026-01-02T00:59:00Z,60003760,10000002,20000020",
        ]
    )
    storage = LocalFilesystemStorage(tmp_path / "data")
    with (
        OrderSnapshotFixtureServer(
            listings={"/market-orders/history/2026/2026-01-02/": [fname]},
            archives={f"/market-orders/history/2026/2026-01-02/{fname}": dup_payload},
        ) as server,
        EverefOrderSnapshotsClient(base_url=server.base_url, max_retries=0) as client,
    ):
        summary = acquire_market_order_snapshots(
            storage=storage,
            client=client,
            start_date=d,
            end_date=d,
            download_workers=1,
        )

    assert fname in summary.failed_snapshots
    assert "duplicate order_id" in summary.failed_snapshots[fname]
    assert not storage.exists(market_orders_typed_key(d, "2026-01-02_01-00-00"))
