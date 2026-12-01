from typing import TypedDict

from eve_market_airflow.dag_utils import (
    build_parquet_backfill_dag,
    build_parquet_reference_backfill_dag,
)


class BackfillDagConfig(TypedDict):
    dag_id: str
    command_name: str
    tags: list[str]
    has_date_range: bool


_DAG_CONFIGS: list[BackfillDagConfig] = [
    {
        "dag_id": "backfill_market_history",
        "command_name": "market-history",
        "tags": ["ingestion", "everef", "market-history", "backfill"],
        "has_date_range": True,
    },
    {
        "dag_id": "sync_references",
        "command_name": "references",
        "tags": ["ingestion", "everef", "references", "sync"],
        "has_date_range": False,
    },
]

for config in _DAG_CONFIGS:
    dag_id = config["dag_id"]
    globals()[dag_id] = build_parquet_backfill_dag(
        dag_id=dag_id,
        command_name=config["command_name"],
        tags=config["tags"],
        has_date_range=config["has_date_range"],
    )

backfill_references = build_parquet_reference_backfill_dag(
    dag_id="backfill_references",
    tags=["ingestion", "everef", "references", "backfill"],
)
