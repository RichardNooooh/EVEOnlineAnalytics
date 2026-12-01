from __future__ import annotations

import bz2
import gzip
import hashlib
import json
from datetime import date
from typing import TYPE_CHECKING

import duckdb
import pytest
from eve_ingest.cli.config import (
    EverefMarketHistoryCliConfig,
    EverefOrderSnapshotsCliConfig,
    EverefReferencesCliConfig,
    StorageCliConfig,
)
from eve_ingest.sources.everef import fuzzwork_orders, market_history, market_orders, reference_data
from eve_ingest.storage import (
    REFERENCE_ARCHIVES_INDEX_KEY,
    REFERENCE_EXTRACTS_INDEX_KEY,
    REFERENCE_LATEST_MANIFEST_KEY,
    reference_original_key,
)

if TYPE_CHECKING:
    from pathlib import Path


def _write_history_file(path: Path) -> None:
    path.write_bytes(
        bz2.compress(
            b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
            b"9.99,2026-01-01,9.99,9.99,1,24,2026-01-02T11:01:55Z,10000001,19\n"
        )
    )


def _orders_bz2_bytes() -> bytes:
    return bz2.compress(
        b"duration,is_buy_order,issued,location_id,min_volume,order_id,price,range,system_id,type_id,volume_remain,volume_total,http_last_modified,station_id,region_id,constellation_id\n"
        b"30,True,2026-01-01T00:00:00Z,60000001,1,1,9.99,0,30000001,34,10,100,2026-01-01T00:00:00Z,60000001,10000001,20000001\n"
    )


def _fuzzwork_gz_bytes() -> bytes:
    return gzip.compress(b"1\t34\t2026-01-01T00:00:00Z\tTrue\t10\t100\t1\t9.99\t60000001\t0\t30\t10000002\t161676\n")


@pytest.mark.real_duckdb
def test_market_history_pipeline_smoke(tmp_path: Path) -> None:
    from tests.sources.everef.test_market_history import _EverefFixtureServer

    archive_path = tmp_path / "market-history-2026-01-01.csv.bz2"
    _write_history_file(archive_path)
    data_root = tmp_path / "parquet-root"

    with _EverefFixtureServer(
        totals={"2026-01-01": 1},
        archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": archive_path.read_bytes()},
    ) as server:
        config = EverefMarketHistoryCliConfig(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 1),
            storage=StorageCliConfig(local=True, data_root=str(data_root)),
            everef_base_url=server.base_url,
        )
        assert market_history.run_pipeline(config) == 0

    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{data_root}/typed/everef/market-history/2026-01-01.parquet')"
        ).fetchone()
    finally:
        con.close()
    assert rows == (1,)


@pytest.mark.real_duckdb
def test_market_orders_pipeline_smoke(tmp_path: Path) -> None:
    from tests.sources.everef.test_market_orders import OrderSnapshotFixtureServer

    filename = "market-orders-2026-01-01_00-00-00.v3.csv.bz2"
    data_root = tmp_path / "parquet-root"

    with OrderSnapshotFixtureServer(
        listings={"/market-orders/history/2026/2026-01-01/": [filename]},
        archives={f"/market-orders/history/2026/2026-01-01/{filename}": _orders_bz2_bytes()},
    ) as server:
        config = EverefOrderSnapshotsCliConfig(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 1),
            storage=StorageCliConfig(local=True, data_root=str(data_root)),
            everef_base_url=server.base_url,
            download_workers=1,
            http_max_retries=0,
        )
        assert market_orders.run_pipeline(config) == 0

    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{data_root}/typed/everef/market-orders/source_date=*/*.parquet', hive_partitioning=true)"
        ).fetchone()
    finally:
        con.close()
    assert rows == (1,)


@pytest.mark.real_duckdb
def test_fuzzwork_orders_pipeline_smoke(tmp_path: Path) -> None:
    from tests.sources.everef.test_market_orders import OrderSnapshotFixtureServer

    filename = "fuzzwork-orderset-161676-2026-01-01_12-06-49.csv.gz"
    data_root = tmp_path / "parquet-root"

    with OrderSnapshotFixtureServer(
        listings={"/fuzzwork/ordersets/2026/2026-01-01/": [filename]},
        archives={f"/fuzzwork/ordersets/2026/2026-01-01/{filename}": _fuzzwork_gz_bytes()},
    ) as server:
        config = EverefOrderSnapshotsCliConfig(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 1),
            storage=StorageCliConfig(local=True, data_root=str(data_root)),
            everef_base_url=server.base_url,
            download_workers=1,
            http_max_retries=0,
        )
        assert fuzzwork_orders.run_pipeline(config) == 0

    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{data_root}/typed/everef/fuzzwork-orders/source_date=*/*.parquet', hive_partitioning=true)"
        ).fetchone()
    finally:
        con.close()
    assert rows == (1,)


@pytest.mark.real_duckdb
def test_references_pipeline_smoke(tmp_path: Path) -> None:
    from tests.sources.everef.test_references import (
        EverefReferenceFixtureServer,
        make_complete_reference_tar_xz,
    )

    payload = make_complete_reference_tar_xz(build_time=None)
    expected_hash = hashlib.sha256(payload).hexdigest()
    data_root = tmp_path / "parquet-root"

    year_files = {
        2026: [
            {
                "name": "reference-data-2026-11-26.tar.xz",
                "url": "https://data.everef.net/reference-data/history/2026/reference-data-2026-11-26.tar.xz",
                "size": len(payload),
                "etag": "etag-smoke",
                "last_modified": "2026-11-26T12:00:00Z",
            }
        ]
    }
    archives = {"/reference-data/history/2026/reference-data-2026-11-26.tar.xz": payload}

    with EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server:
        config = EverefReferencesCliConfig(
            storage=StorageCliConfig(local=True, data_root=str(data_root)),
            everef_base_url=server.base_url,
            history=False,
            http_max_retries=0,
        )
        assert reference_data.run_pipeline(config) == 0

    assert (data_root / reference_original_key(date(2026, 11, 26))).read_bytes() == payload
    assert (data_root / REFERENCE_LATEST_MANIFEST_KEY).is_file()
    assert (data_root / REFERENCE_EXTRACTS_INDEX_KEY).is_file()
    index = json.loads((data_root / REFERENCE_ARCHIVES_INDEX_KEY).read_text(encoding="utf-8"))
    assert index["archives"]["2026-11-26"]["extract_hash"] == expected_hash
    assert index["archives"]["2026-11-26"]["time_basis"] == "archive_date"
