from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import duckdb

from transform.storage import (
    CURATED_MART_NAMES,
    CURATED_MARTS_BUILDS_PREFIX,
    CURATED_MARTS_LATEST_KEY,
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    StorageBackend,
    curated_mart_build_key,
    market_history_typed_key,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

logger = logging.getLogger(__name__)

MART_BUILD_SELECTORS: tuple[str, ...] = (
    "+mart_curated_daily_prices",
    "+mart_curated_trade_volume",
)


class MartPublishError(RuntimeError):
    """Raised when staging, dbt build/testing, verification, or mart publication fails."""


@dataclass(frozen=True)
class CuratedMartsManifest:
    build_id: str
    built_at: str
    accepted_market_dates: int
    min_market_date: str
    max_market_date: str
    marts: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "build_id": self.build_id,
            "built_at": self.built_at,
            "accepted_market_dates": self.accepted_market_dates,
            "min_market_date": self.min_market_date,
            "max_market_date": self.max_market_date,
            "marts": dict(sorted(self.marts.items())),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> CuratedMartsManifest:
        build_id = raw.get("build_id")
        if not isinstance(build_id, str) or not build_id.strip():
            raise ValueError(f"latest.json has invalid build_id: {build_id!r}")
        built_at = raw.get("built_at")
        if not isinstance(built_at, str) or not built_at.strip():
            raise ValueError(f"latest.json has invalid built_at: {built_at!r}")
        accepted = raw.get("accepted_market_dates")
        if not isinstance(accepted, int) or isinstance(accepted, bool) or accepted <= 0:
            raise ValueError(f"latest.json has invalid accepted_market_dates: {accepted!r}")
        min_date = raw.get("min_market_date")
        max_date = raw.get("max_market_date")
        if not isinstance(min_date, str) or not isinstance(max_date, str):
            raise ValueError("latest.json must contain string min_market_date and max_market_date")
        date.fromisoformat(min_date)
        date.fromisoformat(max_date)

        raw_marts = raw.get("marts")
        if not isinstance(raw_marts, dict):
            raise ValueError("latest.json must contain a 'marts' object")
        marts: dict[str, str] = {}
        for name in CURATED_MART_NAMES:
            path = raw_marts.get(name)
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"latest.json marts missing valid path for {name!r}")
            marts[name] = path

        return cls(
            build_id=build_id,
            built_at=built_at,
            accepted_market_dates=accepted,
            min_market_date=min_date,
            max_market_date=max_date,
            marts=marts,
        )


@dataclass(frozen=True)
class MartPublishResult:
    manifest: CuratedMartsManifest
    daily_prices_rows: int
    trade_volume_rows: int
    pruned_objects: int


def load_curated_marts_manifest(storage: StorageBackend) -> CuratedMartsManifest | None:
    """Read curated/market-marts/latest.json from durable storage, or None if absent."""
    raw = storage.read_bytes(CURATED_MARTS_LATEST_KEY)
    if raw is None:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Curated marts latest.json is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Curated marts latest.json must be a JSON object, got {type(payload).__name__}")
    return CuratedMartsManifest.from_dict(payload)


def save_curated_marts_manifest(storage: StorageBackend, manifest: CuratedMartsManifest) -> None:
    """Persist curated/market-marts/latest.json atomically as deterministic UTF-8 JSON."""
    serialized = json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n"
    storage.write_bytes(CURATED_MARTS_LATEST_KEY, serialized.encode("utf-8"))


def load_accepted_market_dates(storage: StorageBackend) -> list[date]:
    """Load and validate all accepted market dates from accepted-counts.json."""
    raw = storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY)
    if raw is None:
        raise MartPublishError(
            f"Accepted market-history index not found at {MARKET_HISTORY_ACCEPTED_COUNTS_KEY}; "
            "run market-history ingestion before publishing marts."
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MartPublishError(f"Accepted market-history index is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(payload, dict) or not payload:
        raise MartPublishError("Accepted market-history index must be a non-empty JSON object")

    dates: list[date] = []
    for raw_key, raw_count in payload.items():
        if not isinstance(raw_key, str):
            raise MartPublishError(f"Accepted market-history key must be a YYYY-MM-DD string, got {raw_key!r}")
        try:
            parsed = date.fromisoformat(raw_key)
        except ValueError as exc:
            raise MartPublishError(f"Accepted market-history key is not a valid ISO date: {raw_key!r}") from exc
        if parsed.isoformat() != raw_key:
            raise MartPublishError(f"Accepted market-history key must be canonical YYYY-MM-DD, got {raw_key!r}")
        if not isinstance(raw_count, int) or isinstance(raw_count, bool) or raw_count < 0:
            raise MartPublishError(f"Accepted row count for {raw_key} must be a non-negative int, got {raw_count!r}")
        dates.append(parsed)
    dates.sort()
    return dates


def _sql_quote(path: Path | str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _resolve_dbt_executable() -> str:
    # Do not .resolve() sys.executable: in a uv venv it symlinks to the base CPython install.
    sibling = Path(sys.executable).parent / "dbt"
    if sibling.is_file():
        return str(sibling)
    return "dbt"


def _run_dbt_build(
    *,
    project_dir: Path,
    work_db: Path,
    scratch_dir: Path,
    threads: int,
) -> None:
    dbt_bin = _resolve_dbt_executable()
    cmd = [
        dbt_bin,
        "build",
        "--target",
        "parquet",
        "--profiles-dir",
        str(project_dir),
        "--project-dir",
        str(project_dir),
        "--select",
        *MART_BUILD_SELECTORS,
    ]
    env = os.environ.copy()
    env.update(
        {
            "DBT_DUCKDB_PATH": str(work_db),
            "DBT_DUCKLAKE_ALIAS": work_db.stem,
            "CURATED_DUCKLAKE_ALIAS": work_db.stem,
            "CURATED_DUCKLAKE_SCHEMA": "curated",
            "DBT_THREADS": str(threads),
            "DBT_TARGET_PATH": str(scratch_dir / "target"),
            "DBT_LOG_PATH": str(scratch_dir / "logs"),
            "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        }
    )
    logger.info("Running dbt build target=parquet selectors=%s", " ".join(MART_BUILD_SELECTORS))
    completed = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if completed.stdout:
        for line in completed.stdout.splitlines():
            logger.info("dbt | %s", line)
    if completed.stderr:
        for line in completed.stderr.splitlines():
            logger.warning("dbt stderr | %s", line)
    if completed.returncode != 0:
        raise MartPublishError(f"dbt build failed with exit code {completed.returncode}; latest.json was not modified.")


def _export_and_verify_marts(
    *,
    work_db: Path,
    out_dir: Path,
) -> tuple[Path, Path, int, int, str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    prices_path = out_dir / "curated_daily_prices.parquet"
    volume_path = out_dir / "curated_trade_volume.parquet"

    con = duckdb.connect(str(work_db), read_only=True)
    try:
        con.execute(
            f"""
            COPY (
                SELECT * FROM curated.curated_daily_prices
                ORDER BY market_date, region_id, type_id
            ) TO {_sql_quote(prices_path)} (FORMAT PARQUET, COMPRESSION ZSTD)
            """
        )
        con.execute(
            f"""
            COPY (
                SELECT * FROM curated.curated_trade_volume
                ORDER BY market_date, region_id, type_id
            ) TO {_sql_quote(volume_path)} (FORMAT PARQUET, COMPRESSION ZSTD)
            """
        )
    finally:
        con.close()

    # Verify both exported Parquet files independently in a clean in-memory DuckDB
    verify_con = duckdb.connect(":memory:")
    try:
        prices_stats = verify_con.execute(
            f"""
            SELECT COUNT(*), MIN(market_date), MAX(market_date), COUNT(*) FILTER (WHERE vwap_price IS NULL)
            FROM read_parquet({_sql_quote(prices_path)})
            """
        ).fetchone()
        volume_stats = verify_con.execute(
            f"""
            SELECT COUNT(*), MIN(market_date), MAX(market_date), COUNT(*) FILTER (WHERE traded_units IS NULL)
            FROM read_parquet({_sql_quote(volume_path)})
            """
        ).fetchone()
        assert prices_stats is not None and volume_stats is not None
        prices_rows, prices_min, prices_max, null_vwap = prices_stats
        volume_rows, volume_min, volume_max, null_units = volume_stats

        if prices_rows <= 0 or volume_rows <= 0:
            raise MartPublishError(
                f"Exported mart Parquet must be non-empty (prices={prices_rows}, volume={volume_rows})"
            )
        if null_vwap > 0 or null_units > 0:
            raise MartPublishError(
                f"Exported mart Parquet has unexpected nulls (null_vwap={null_vwap}, null_units={null_units})"
            )
        if prices_rows != volume_rows or prices_min != volume_min or prices_max != volume_max:
            raise MartPublishError(
                "Exported mart pair mismatch: "
                f"prices=({prices_rows}, {prices_min}..{prices_max}) vs "
                f"volume=({volume_rows}, {volume_min}..{volume_max})"
            )

        diff_ab = verify_con.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT market_date, region_id, type_id FROM read_parquet({_sql_quote(prices_path)})
                EXCEPT
                SELECT market_date, region_id, type_id FROM read_parquet({_sql_quote(volume_path)})
            )
            """
        ).fetchone()
        diff_ba = verify_con.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT market_date, region_id, type_id FROM read_parquet({_sql_quote(volume_path)})
                EXCEPT
                SELECT market_date, region_id, type_id FROM read_parquet({_sql_quote(prices_path)})
            )
            """
        ).fetchone()
        if (diff_ab and diff_ab[0] > 0) or (diff_ba and diff_ba[0] > 0):
            raise MartPublishError(
                f"Exported mart key sets differ (prices_only={diff_ab[0] if diff_ab else 0}, "
                f"volume_only={diff_ba[0] if diff_ba else 0})"
            )
    finally:
        verify_con.close()

    return (
        prices_path,
        volume_path,
        int(prices_rows),
        int(volume_rows),
        prices_min.isoformat(),
        prices_max.isoformat(),
    )


def prune_expired_mart_builds(
    storage: StorageBackend,
    *,
    active_build_id: str,
    older_than_hours: float,
    now_utc: datetime | None = None,
) -> int:
    """Delete unreferenced candidate mart build files older than the grace window."""
    if older_than_hours <= 0:
        return 0
    cutoff = (now_utc or datetime.now(UTC)) - timedelta(hours=older_than_hours)
    active_prefix = f"{CURATED_MARTS_BUILDS_PREFIX}/{active_build_id}/"
    pruned = 0
    for obj in storage.list_objects(CURATED_MARTS_BUILDS_PREFIX):
        if obj.key.startswith(active_prefix):
            continue
        if obj.last_modified < cutoff:
            storage.delete(obj.key)
            pruned += 1
    return pruned


def publish_market_marts(
    *,
    storage: StorageBackend,
    project_dir: Path,
    threads: int = 4,
    prune_older_than_hours: float = 24.0,
    scratch_root: Path | None = None,
    dbt_runner: Callable[..., None] | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> MartPublishResult:
    """Stage accepted market history, run dbt build + tests, upload both marts, and update latest.json."""
    if threads < 1:
        raise ValueError("threads must be at least 1")
    if prune_older_than_hours < 0:
        raise ValueError("prune_older_than_hours must be non-negative")

    accepted_dates = load_accepted_market_dates(storage)
    logger.info(
        "Staging %d accepted market-history Parquet file(s) from %s (%s..%s)",
        len(accepted_dates),
        storage.describe(),
        accepted_dates[0].isoformat(),
        accepted_dates[-1].isoformat(),
    )

    with tempfile.TemporaryDirectory(
        prefix="eve-market-marts-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)
        inputs_dir = scratch / "inputs" / "market-history"
        inputs_dir.mkdir(parents=True, exist_ok=True)

        for market_date in accepted_dates:
            key = market_history_typed_key(market_date)
            dest = inputs_dir / f"{market_date.isoformat()}.parquet"
            if not storage.read_to_file(key, dest):
                raise MartPublishError(
                    f"Accepted market-history Parquet missing in storage: {key} "
                    f"(listed in {MARKET_HISTORY_ACCEPTED_COUNTS_KEY})"
                )

        work_db = scratch / "work.duckdb"
        inputs_glob = str(inputs_dir / "*.parquet")
        init_con = duckdb.connect(str(work_db))
        try:
            init_con.execute("CREATE SCHEMA IF NOT EXISTS raw")
            init_con.execute(
                f"CREATE OR REPLACE VIEW raw.raw_market_history AS SELECT * FROM read_parquet({_sql_quote(inputs_glob)})"
            )
        finally:
            init_con.close()

        runner = dbt_runner if dbt_runner is not None else _run_dbt_build
        runner(
            project_dir=project_dir,
            work_db=work_db,
            scratch_dir=scratch,
            threads=threads,
        )

        prices_path, volume_path, prices_rows, volume_rows, min_date, max_date = _export_and_verify_marts(
            work_db=work_db,
            out_dir=scratch / "out",
        )

        now = (now_fn or (lambda: datetime.now(UTC)))().astimezone(UTC)
        build_id = f"{now:%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}"
        prices_key = curated_mart_build_key(build_id, "curated_daily_prices")
        volume_key = curated_mart_build_key(build_id, "curated_trade_volume")

        storage.write_file(prices_key, prices_path)
        storage.write_file(volume_key, volume_path)

        manifest = CuratedMartsManifest(
            build_id=build_id,
            built_at=now.isoformat().replace("+00:00", "Z"),
            accepted_market_dates=len(accepted_dates),
            min_market_date=min_date,
            max_market_date=max_date,
            marts={
                "curated_daily_prices": prices_key,
                "curated_trade_volume": volume_key,
            },
        )
        save_curated_marts_manifest(storage, manifest)

    pruned_objects = prune_expired_mart_builds(
        storage,
        active_build_id=manifest.build_id,
        older_than_hours=prune_older_than_hours,
        now_utc=now,
    )
    logger.info(
        "Published curated market marts build_id=%s dates=%d rows=%d range=%s..%s pruned=%d storage=%s",
        manifest.build_id,
        manifest.accepted_market_dates,
        prices_rows,
        min_date,
        max_date,
        pruned_objects,
        storage.describe(),
    )
    return MartPublishResult(
        manifest=manifest,
        daily_prices_rows=prices_rows,
        trade_volume_rows=volume_rows,
        pruned_objects=pruned_objects,
    )
