from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from transform.cli import main
from transform.publish_marts import (
    MartPublishError,
    load_curated_marts_manifest,
    publish_market_marts,
)
from transform.storage import (
    CURATED_MARTS_LATEST_KEY,
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    LocalFilesystemStorage,
    market_history_typed_key,
)

PROJECT_DIR = Path(__file__).resolve().parents[1]


def seed_typed_market_history(
    data_root: Path,
    rows_by_date: dict[date, list[tuple[date, int, int, float, float, float, int, int]]],
) -> None:
    """Write typed market-history Parquet files and accepted-counts.json to local storage."""
    storage = LocalFilesystemStorage(data_root)
    accepted: dict[str, int] = {}
    con = duckdb.connect(":memory:")
    try:
        for market_date, rows in sorted(rows_by_date.items()):
            con.execute(
                """
                CREATE OR REPLACE TABLE tmp_mh (
                    date DATE,
                    region_id BIGINT,
                    type_id BIGINT,
                    average DOUBLE,
                    highest DOUBLE,
                    lowest DOUBLE,
                    order_count BIGINT,
                    volume BIGINT
                )
                """
            )
            con.executemany("INSERT INTO tmp_mh VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            out_path = storage.resolve_path(market_history_typed_key(market_date))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            con.execute(f"COPY tmp_mh TO '{out_path}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            accepted[market_date.isoformat()] = len(rows)
    finally:
        con.close()

    storage.write_bytes(
        MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
        (json.dumps(accepted, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )


def _sample_valid_rows() -> dict[date, list[tuple[date, int, int, float, float, float, int, int]]]:
    d1 = date(2026, 1, 1)
    d2 = date(2026, 1, 2)
    return {
        d1: [
            (d1, 10000002, 34, 4.5, 5.0, 4.0, 120, 100000),
            (d1, 10000002, 35, 10.0, 11.0, 9.0, 50, 20000),
        ],
        d2: [
            (d2, 10000002, 34, 5.0, 5.5, 4.5, 140, 150000),
        ],
    }


def test_publish_marts_end_to_end_local_and_standalone_duckdb_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing-creds"))

    data_root = tmp_path / "data"
    seed_typed_market_history(data_root, _sample_valid_rows())

    exit_code = main(
        [
            "publish-marts",
            "--local",
            "--data-root",
            str(data_root),
            "--project-dir",
            str(PROJECT_DIR),
            "--threads",
            "2",
        ]
    )
    assert exit_code == 0

    storage = LocalFilesystemStorage(data_root)
    manifest = load_curated_marts_manifest(storage)
    assert manifest is not None
    assert manifest.accepted_market_dates == 2
    assert manifest.min_market_date == "2026-01-01"
    assert manifest.max_market_date == "2026-01-02"
    assert sorted(manifest.marts.keys()) == ["curated_daily_prices", "curated_trade_volume"]

    # Standalone DuckDB opens both outputs from one manifest read
    con = duckdb.connect(":memory:")
    try:
        prices_path = data_root / manifest.marts["curated_daily_prices"]
        volume_path = data_root / manifest.marts["curated_trade_volume"]

        prices = con.execute(
            f"""
            SELECT market_date, region_id, type_id, vwap_price, lowest, highest,
                   intraday_price_spread, intraday_volatility_ratio, total_isk_traded
            FROM read_parquet('{prices_path}')
            ORDER BY market_date, region_id, type_id
            """
        ).fetchall()
        assert len(prices) == 3
        assert prices[0][0:6] == (date(2026, 1, 1), 10000002, 34, 4.5, 4.0, 5.0)
        assert prices[0][6] == pytest.approx(1.0)
        assert prices[0][7] == pytest.approx(1.0 / 4.5)
        assert prices[0][8] == pytest.approx(450000.0)

        volume = con.execute(
            f"""
            SELECT market_date, region_id, type_id, traded_units, order_count,
                   total_isk_traded, average_isk_per_order
            FROM read_parquet('{volume_path}')
            ORDER BY market_date, region_id, type_id
            """
        ).fetchall()
        assert len(volume) == 3
        assert volume[0][0:5] == (date(2026, 1, 1), 10000002, 34, 100000, 120)
        assert volume[0][5] == pytest.approx(450000.0)
        assert volume[0][6] == pytest.approx(450000.0 / 120)
    finally:
        con.close()


def test_failing_dbt_test_leaves_previous_latest_and_outputs_readable(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    storage = LocalFilesystemStorage(data_root)
    seed_typed_market_history(data_root, _sample_valid_rows())

    first = publish_market_marts(storage=storage, project_dir=PROJECT_DIR, threads=2)
    manifest_before = load_curated_marts_manifest(storage)
    assert manifest_before == first.manifest

    # Inject a failing dbt test candidate (highest < lowest violates price_volume_invariants)
    bad_rows = _sample_valid_rows()
    d3 = date(2026, 1, 3)
    bad_rows[d3] = [(d3, 10000002, 34, 5.0, 3.0, 9.0, 10, 100)]
    seed_typed_market_history(data_root, bad_rows)

    with pytest.raises(MartPublishError, match="dbt build failed"):
        publish_market_marts(storage=storage, project_dir=PROJECT_DIR, threads=2)

    assert load_curated_marts_manifest(storage) == manifest_before
    for rel_path in manifest_before.marts.values():
        assert (data_root / rel_path).is_file()


def test_mid_upload_failure_leaves_previous_latest_intact(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    base_storage = LocalFilesystemStorage(data_root)
    seed_typed_market_history(data_root, _sample_valid_rows())

    first = publish_market_marts(storage=base_storage, project_dir=PROJECT_DIR, threads=2)
    manifest_v1 = first.manifest

    class _FailSecondMartUpload(LocalFilesystemStorage):
        def write_file(self, key: str, src_path: Path) -> None:
            if key.endswith("curated_trade_volume.parquet"):
                raise OSError("simulated mid-publication upload interruption")
            super().write_file(key, src_path)

    failing_storage = _FailSecondMartUpload(data_root)
    with pytest.raises(OSError, match="simulated mid-publication upload interruption"):
        publish_market_marts(storage=failing_storage, project_dir=PROJECT_DIR, threads=2)

    assert load_curated_marts_manifest(base_storage) == manifest_v1
    for rel_path in manifest_v1.marts.values():
        assert (data_root / rel_path).is_file()


def test_new_publication_preserves_recent_prior_build_and_prunes_expired_builds(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    storage = LocalFilesystemStorage(data_root)
    seed_typed_market_history(data_root, _sample_valid_rows())

    t0 = datetime(2026, 1, 10, 14, 0, 0, tzinfo=UTC)
    r1 = publish_market_marts(
        storage=storage,
        project_dir=PROJECT_DIR,
        threads=2,
        prune_older_than_hours=24.0,
        now_fn=lambda: t0,
    )

    # Publish second build 1 hour later: prior build stays readable for in-flight readers
    t1 = t0 + timedelta(hours=1)
    r2 = publish_market_marts(
        storage=storage,
        project_dir=PROJECT_DIR,
        threads=2,
        prune_older_than_hours=24.0,
        now_fn=lambda: t1,
    )
    assert r2.manifest.build_id != r1.manifest.build_id
    assert r2.pruned_objects == 0
    for rel_path in r1.manifest.marts.values():
        assert storage.exists(rel_path)

    # Backdate r1 files past the 24h grace window and publish r3 -> r1 is pruned, r2 & r3 stay
    old_mtime = (t0 - timedelta(hours=48)).timestamp()
    for rel_path in r1.manifest.marts.values():
        p = storage.resolve_path(rel_path)
        os.utime(p, (old_mtime, old_mtime))

    t2 = t0 + timedelta(hours=2)
    r3 = publish_market_marts(
        storage=storage,
        project_dir=PROJECT_DIR,
        threads=2,
        prune_older_than_hours=24.0,
        now_fn=lambda: t2,
    )
    assert r3.pruned_objects == 2
    for rel_path in r1.manifest.marts.values():
        assert not storage.exists(rel_path)
    for rel_path in r2.manifest.marts.values():
        assert storage.exists(rel_path)
    for rel_path in r3.manifest.marts.values():
        assert storage.exists(rel_path)


def test_missing_accepted_counts_or_missing_parquet_fails_loudly(tmp_path: Path) -> None:
    data_root = tmp_path / "empty"
    storage = LocalFilesystemStorage(data_root)
    with pytest.raises(MartPublishError, match="Accepted market-history index not found"):
        publish_market_marts(storage=storage, project_dir=PROJECT_DIR, threads=2)

    storage.write_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY, b'{"2026-01-01": 10}\n')
    with pytest.raises(MartPublishError, match="Accepted market-history Parquet missing"):
        publish_market_marts(storage=storage, project_dir=PROJECT_DIR, threads=2)
    assert not storage.exists(CURATED_MARTS_LATEST_KEY)
