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
    load_analysis_marts_manifest,
    load_curated_marts_manifest,
    publish_analysis_marts,
    publish_market_marts,
)
from transform.storage import (
    ANALYSIS_MARTS_LATEST_KEY,
    CURATED_MARTS_LATEST_KEY,
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    REFERENCE_DATA_EXTRACTS_KEY,
    REFERENCE_DATA_LATEST_KEY,
    REFERENCE_MANUFACTURING_HISTORY_PREFIX,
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


def test_publish_analysis_marts_publishes_manifest_and_validates_inputs(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    seed_typed_market_history(
        data_root,
        {
            date(2026, 1, 1): [
                (date(2026, 1, 1), 10000002, 34, 4.5, 4.8, 4.2, 100, 1000),
            ],
        },
    )
    storage = LocalFilesystemStorage(data_root)

    with pytest.raises(MartPublishError, match="Reference-data manifest not found"):
        publish_analysis_marts(storage=storage, project_dir=PROJECT_DIR, threads=2)
    assert not storage.exists(ANALYSIS_MARTS_LATEST_KEY)

    dims: dict[str, str] = {}
    con = duckdb.connect(":memory:")
    try:
        for dim_name in ("types", "regions", "groups", "categories", "market_groups"):
            rel_key = f"typed/everef/reference-data/dimensions/test/{dim_name}.parquet"
            dest = storage.resolve_path(rel_key)
            dest.parent.mkdir(parents=True, exist_ok=True)
            con.execute(f"COPY (SELECT 1 AS id) TO '{dest}' (FORMAT PARQUET)")
            dims[dim_name] = rel_key
        extracts_dest = storage.resolve_path(REFERENCE_DATA_EXTRACTS_KEY)
        extracts_dest.parent.mkdir(parents=True, exist_ok=True)
        con.execute(
            f"COPY (SELECT DATE '2026-01-01' AS archive_date, 'h1' AS manufacturing_hash) TO '{extracts_dest}' (FORMAT PARQUET)"
        )
        for tbl in ("activities", "materials", "products"):
            mfg_dest = storage.resolve_path(
                f"{REFERENCE_MANUFACTURING_HISTORY_PREFIX}/manufacturing_hash=h1/{tbl}.parquet"
            )
            mfg_dest.parent.mkdir(parents=True, exist_ok=True)
            con.execute(f"COPY (SELECT 1 AS id) TO '{mfg_dest}' (FORMAT PARQUET)")
    finally:
        con.close()

    storage.write_bytes(
        REFERENCE_DATA_LATEST_KEY,
        json.dumps(
            {
                "archive_date": "2026-01-01",
                "extract_hash": "test",
                "dimensions": dims,
            }
        ).encode("utf-8"),
    )

    def fake_dbt_runner(
        *,
        project_dir: Path,
        work_db: Path,
        scratch_dir: Path,
        threads: int,
        selectors: tuple[str, ...],
    ) -> None:
        assert "+dim_types" in selectors
        assert "+int_study_panel_history" in selectors
        work_con = duckdb.connect(str(work_db))
        try:
            work_con.execute("CREATE TABLE main.dim_types AS SELECT 34::BIGINT AS type_id, 'Tritanium' AS type_name")
            work_con.execute(
                "CREATE TABLE main.int_forge_market_history AS "
                "SELECT DATE '2026-01-01' AS market_date, 10000002::BIGINT AS region_id, 34::BIGINT AS type_id, 4.5::DOUBLE AS average"
            )
            work_con.execute(
                "CREATE TABLE main.int_study_panel AS SELECT 34::BIGINT AS type_id, 'Tritanium' AS type_name, 'Minerals' AS study_category"
            )
            work_con.execute(
                "CREATE TABLE main.int_study_panel_history AS "
                "SELECT DATE '2026-01-01' AS market_date, 10000002::BIGINT AS region_id, 34::BIGINT AS type_id, 'Tritanium' AS type_name, 'Minerals' AS study_category, 4.5::DOUBLE AS average, 1000::BIGINT AS volume"
            )
            work_con.execute(
                "CREATE TABLE main.int_manufacturing_state_spans AS "
                "SELECT 1::BIGINT AS span_id, 'h1' AS manufacturing_hash, DATE '2026-01-01' AS valid_from_date, NULL::DATE AS valid_to_date, DATE '2026-01-01' AS last_observed_archive_date, 1::BIGINT AS extract_count"
            )
            work_con.execute(
                "CREATE TABLE main.int_blueprint_manufacturing_recipes AS "
                "SELECT 'h1' AS manufacturing_hash, 687::BIGINT AS blueprint_type_id, 587::BIGINT AS product_type_id, 1::BIGINT AS product_quantity, 34::BIGINT AS material_type_id, 100::BIGINT AS material_quantity, 3600::BIGINT AS manufacturing_time, 10::BIGINT AS max_production_limit, 1::BIGINT AS material_count"
            )
        finally:
            work_con.close()

    result = publish_analysis_marts(
        storage=storage,
        project_dir=PROJECT_DIR,
        threads=2,
        dbt_runner=fake_dbt_runner,
    )
    manifest = load_analysis_marts_manifest(storage)
    assert manifest is not None
    assert manifest.build_id == result.manifest.build_id
    assert result.row_counts == {
        "dim_types": 1,
        "int_forge_market_history": 1,
        "int_study_panel": 1,
        "int_study_panel_history": 1,
        "int_manufacturing_state_spans": 1,
        "int_blueprint_manufacturing_recipes": 1,
    }
    for rel_key in manifest.marts.values():
        assert storage.exists(rel_key)
