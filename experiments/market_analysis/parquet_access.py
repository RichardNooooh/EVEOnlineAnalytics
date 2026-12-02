"""Read-only in-memory DuckDB access to published Parquet marts and reference dimensions."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb

if TYPE_CHECKING:
    from collections.abc import Iterator

CURATED_MARTS_LATEST_REL = Path("curated/market-marts/latest.json")
ANALYSIS_MARTS_LATEST_REL = Path("curated/analysis-marts/latest.json")
REFERENCE_DATA_LATEST_REL = Path("typed/everef/reference-data/latest.json")


def find_repo_root(start_path: Path | str | None = None) -> Path:
    start = Path.cwd() if start_path is None else Path(start_path)
    for path in (start, *start.parents):
        if (path / "transformation" / "dbt_project.yml").is_file():
            return path
    raise FileNotFoundError("Could not locate the repository root containing transformation/dbt_project.yml.")


def resolve_data_root(data_root: Path | str | None = None) -> Path:
    if data_root is not None:
        return Path(data_root).expanduser().resolve()
    env_root = os.environ.get("EVE_MARKET_DATA_ROOT", "").strip()
    if env_root:
        return Path(env_root).expanduser().resolve()
    return (find_repo_root() / ".local" / "data").resolve()


def _read_manifest(root: Path, rel_path: Path, label: str) -> dict[str, Any]:
    manifest_path = root / rel_path
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"{label} manifest not found at {manifest_path}. "
            "Run the corresponding ingestion/transformation publish command first."
        )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{label} manifest at {manifest_path} must be a JSON object.")
    return payload


def _resolve_parquet(root: Path, rel_key: str) -> Path:
    path = (root / rel_key).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Published Parquet file referenced by manifest is missing: {path}")
    return path


def _sql_quote(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def load_manifests(data_root: Path | str | None = None) -> dict[str, dict[str, Any]]:
    """Read curated market, analysis, and reference latest.json manifests once."""
    root = resolve_data_root(data_root)
    return {
        "market_marts": _read_manifest(root, CURATED_MARTS_LATEST_REL, "Curated market marts"),
        "analysis_marts": _read_manifest(root, ANALYSIS_MARTS_LATEST_REL, "Analysis marts"),
        "reference_data": _read_manifest(root, REFERENCE_DATA_LATEST_REL, "Reference data"),
    }


@contextmanager
def open_analysis_connection(data_root: Path | str | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open a read-only in-memory DuckDB connection with views over published Parquet outputs."""
    root = resolve_data_root(data_root)
    manifests = load_manifests(root)

    views: dict[str, Path] = {}
    for mart_name, rel_key in manifests["market_marts"]["marts"].items():
        views[mart_name] = _resolve_parquet(root, rel_key)
    for mart_name, rel_key in manifests["analysis_marts"]["marts"].items():
        views[mart_name] = _resolve_parquet(root, rel_key)
    for dim_name, rel_key in manifests["reference_data"]["dimensions"].items():
        dim_path = _resolve_parquet(root, rel_key)
        views[f"ref_{dim_name}"] = dim_path
        views[f"stg_everef_ref_{dim_name}"] = dim_path

    con = duckdb.connect(":memory:")
    try:
        for view_name, parquet_path in sorted(views.items()):
            con.execute(
                f"CREATE OR REPLACE VIEW main.{view_name} AS SELECT * FROM read_parquet({_sql_quote(parquet_path)})"
            )
        yield con
    finally:
        con.close()
