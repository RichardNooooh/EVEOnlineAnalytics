from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

from airflow.providers.docker.operators.docker import DockerOperator
from airflow.sdk import Param, dag
from docker.types import Mount

from eve_market_airflow.container_logs import ContainerLogLevelRouter

DATA_ROOT = "/opt/eve-market/data"
DLT_SCRATCH_ROOT = "/scratch"
DEFAULT_LOCAL_DATA_HOST_PATH = "/tmp/eve-market-local-data"
DEFAULT_CANONICAL_WRITER_POOL = "canonical_market_writer"
DEFAULT_DAILY_REFRESH_SCHEDULE = "0 14 * * *"
POSTGRES_HOST = os.environ.get("EVE_MARKET_LOCAL_POSTGRES_HOST", "postgres")
INGESTION_IMAGE = os.environ.get("EVE_MARKET_INGESTION_IMAGE", "eve-market-ingestion:local")
TRANSFORMATION_IMAGE = os.environ.get("EVE_MARKET_TRANSFORMATION_IMAGE", "eve-market-transformation:local")
VALID_STORAGE_MODES = frozenset({"s3", "local"})
_S3_FORWARDED_ENV_VARS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "AWS_ENDPOINT_URL",
    "AWS_ENDPOINT_URL_S3",
    "EVE_MARKET_S3_BUCKET",
    "EVE_MARKET_S3_PREFIX",
    "EVE_MARKET_S3_ENDPOINT_URL",
    "EVE_MARKET_S3_REGION",
)


class SeverityAwareDockerOperator(DockerOperator):
    """Preserve severity prefixes from container logs as Airflow log levels."""

    @property
    def log(self) -> Any:
        delegate = super().log
        router = getattr(self, "_container_log_router", None)
        if router is None or not router.wraps(delegate):
            router = ContainerLogLevelRouter(delegate)
            self._container_log_router = router
        return router

    def _run_image(self) -> list[str] | str | None:
        self.log.reset()
        try:
            return super()._run_image()
        finally:
            self.log.reset()


def local_data_host_path() -> str:
    local_data_host_path = os.environ.get("EVE_MARKET_LOCAL_DATA_HOST_PATH")
    if local_data_host_path:
        return local_data_host_path
    return DEFAULT_LOCAL_DATA_HOST_PATH


def should_force_pull() -> bool:
    return os.environ.get("EVE_MARKET_INGESTION_FORCE_PULL", "false").lower() == "true"


def raw_ledger_url() -> str:
    return os.environ.get(
        "EVE_MARKET_RAW_LEDGER_URL",
        (
            "postgresql://raw_files:"
            f"{os.environ.get('RAW_FILES_POSTGRES_PASSWORD', 'password')}"
            f"@{POSTGRES_HOST}:5432/raw_files"
        ),
    )


def ducklake_catalog_url() -> str:
    return os.environ.get(
        "EVE_MARKET_DUCKLAKE_CATALOG",
        (
            f"postgresql://{os.environ.get('POSTGRES_USER', 'airflow')}:"
            f"{os.environ.get('POSTGRES_PASSWORD', 'airflow-local-only')}"
            f"@{POSTGRES_HOST}:5432/{os.environ.get('POSTGRES_DB', 'airflow')}"
        ),
    )


def ducklake_lock_wait_timeout_seconds() -> str:
    return os.environ.get("EVE_DUCKLAKE_LOCK_WAIT_TIMEOUT_SECONDS", "60")


def ducklake_pg_pool_max_connections() -> str:
    return os.environ.get("EVE_DUCKLAKE_PG_POOL_MAX_CONNECTIONS", "32")


def ducklake_pg_pool_wait_timeout_millis() -> str:
    return os.environ.get("EVE_DUCKLAKE_PG_POOL_WAIT_TIMEOUT_MILLIS", "120000")


def ducklake_pg_pool_acquire_mode() -> str:
    return os.environ.get("EVE_DUCKLAKE_PG_POOL_ACQUIRE_MODE", "wait")


def docker_network() -> str:
    return os.environ.get("EVE_MARKET_DOCKER_NETWORK", "eve-market-airflow-local")


def canonical_writer_pool() -> str:
    pool = os.environ.get("EVE_MARKET_WRITER_POOL", DEFAULT_CANONICAL_WRITER_POOL).strip()
    return pool or DEFAULT_CANONICAL_WRITER_POOL


def daily_refresh_schedule() -> str:
    schedule = os.environ.get("EVE_MARKET_DAILY_SCHEDULE", DEFAULT_DAILY_REFRESH_SCHEDULE).strip()
    return schedule or DEFAULT_DAILY_REFRESH_SCHEDULE


def storage_mode() -> str:
    mode = os.environ.get("EVE_MARKET_STORAGE_MODE", "s3").strip().lower()
    if mode not in VALID_STORAGE_MODES:
        raise ValueError(f"EVE_MARKET_STORAGE_MODE must be one of {sorted(VALID_STORAGE_MODES)}, got {mode!r}")
    return mode


def parquet_storage_command_args() -> list[str]:
    mode = storage_mode()
    if mode == "local":
        return ["--local", "--data-root", DATA_ROOT]
    args: list[str] = []
    s3_bucket = os.environ.get("EVE_MARKET_S3_BUCKET", "").strip()
    if s3_bucket:
        args.extend(["--s3-bucket", s3_bucket])
    s3_prefix = os.environ.get("EVE_MARKET_S3_PREFIX", "").strip()
    if s3_prefix:
        args.extend(["--s3-prefix", s3_prefix])
    s3_endpoint_url = os.environ.get("EVE_MARKET_S3_ENDPOINT_URL", "").strip()
    if s3_endpoint_url:
        args.extend(["--s3-endpoint-url", s3_endpoint_url])
    s3_region = os.environ.get("EVE_MARKET_S3_REGION", "").strip()
    if s3_region:
        args.extend(["--s3-region", s3_region])
    return args


def parquet_ingestion_command_args() -> list[str]:
    args = parquet_storage_command_args()
    everef_base_url = os.environ.get("EVE_MARKET_EVEREF_BASE_URL", "").strip()
    if everef_base_url:
        args.extend(["--everef-base-url", everef_base_url])
    return args


def parquet_transform_command_args() -> list[str]:
    return parquet_storage_command_args()


def parquet_ingestion_environment() -> dict[str, str]:
    env = {
        "HOME": f"{DLT_SCRATCH_ROOT}/home",
        "TMPDIR": f"{DLT_SCRATCH_ROOT}/tmp",
        "INGEST_LOG_LEVEL": os.environ.get("INGEST_LOG_LEVEL", "DEBUG"),
    }
    if storage_mode() == "s3":
        for name in _S3_FORWARDED_ENV_VARS:
            value = os.environ.get(name, "").strip()
            if value:
                env[name] = value
    return env


def parquet_ingestion_mounts() -> list[Mount]:
    if storage_mode() == "local":
        return [
            Mount(
                source=local_data_host_path(),
                target=DATA_ROOT,
                type="bind",
            )
        ]
    return []


def build_parquet_ingestion_task(
    *,
    task_id: str,
    command: list[str],
    pool: str | None = None,
    pool_slots: int = 1,
    retries: int = 0,
) -> DockerOperator:
    operator_kwargs: dict[str, Any] = {
        "task_id": task_id,
        "image": INGESTION_IMAGE,
        "command": command,
        "docker_url": "unix://var/run/docker.sock",
        "network_mode": docker_network(),
        "environment": parquet_ingestion_environment(),
        "mount_tmp_dir": False,
        "mounts": parquet_ingestion_mounts(),
        "force_pull": should_force_pull(),
        "auto_remove": "success",
        "retries": retries,
        "retry_delay": timedelta(minutes=5),
        "execution_timeout": timedelta(hours=2),
    }
    if pool is not None:
        operator_kwargs["pool"] = pool
        operator_kwargs["pool_slots"] = pool_slots
    return SeverityAwareDockerOperator(**operator_kwargs)


def build_parquet_mart_publish_task(
    *,
    task_id: str = "publish_market_marts",
    pool: str | None = None,
    pool_slots: int = 2,
    retries: int = 0,
) -> DockerOperator:
    operator_kwargs: dict[str, Any] = {
        "task_id": task_id,
        "image": TRANSFORMATION_IMAGE,
        "command": ["publish-marts", *parquet_transform_command_args()],
        "docker_url": "unix://var/run/docker.sock",
        "network_mode": docker_network(),
        "environment": parquet_ingestion_environment(),
        "mount_tmp_dir": False,
        "mounts": parquet_ingestion_mounts(),
        "force_pull": should_force_pull(),
        "auto_remove": "success",
        "retries": retries,
        "retry_delay": timedelta(minutes=5),
        "execution_timeout": timedelta(hours=2),
    }
    if pool is not None:
        operator_kwargs["pool"] = pool
        operator_kwargs["pool_slots"] = pool_slots
    return SeverityAwareDockerOperator(**operator_kwargs)


def build_publish_market_marts_dag(
    *,
    dag_id: str = "publish_market_marts",
    tags: list[str] | None = None,
    use_writer_pool: bool = True,
):
    pool = canonical_writer_pool() if use_writer_pool else None

    @dag(
        dag_id=dag_id,
        schedule=None,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        max_active_runs=1,
        tags=tags or ["transformation", "marts", "parquet"],
    )
    def _publish_marts():
        build_parquet_mart_publish_task(
            task_id="publish_market_marts",
            pool=pool,
            pool_slots=2,
            retries=0,
        )

    return _publish_marts()


def build_daily_market_refresh_dag(
    *,
    dag_id: str = "daily_market_refresh",
    tags: list[str] | None = None,
    schedule: str | None = None,
    use_writer_pool: bool = True,
    ingestion_retries: int = 2,
):
    pool = canonical_writer_pool() if use_writer_pool else None
    effective_schedule = schedule if schedule is not None else daily_refresh_schedule()

    @dag(
        dag_id=dag_id,
        schedule=effective_schedule,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        max_active_runs=1,
        tags=tags or ["daily", "everef", "marts", "parquet"],
    )
    def _daily_refresh():
        refresh_market_history = build_parquet_ingestion_task(
            task_id="refresh_market_history",
            command=["everef", "market-history", *parquet_ingestion_command_args()],
            pool=pool,
            pool_slots=1,
            retries=ingestion_retries,
        )
        sync_current_references = build_parquet_ingestion_task(
            task_id="sync_current_references",
            command=["everef", "references", *parquet_ingestion_command_args()],
            pool=pool,
            pool_slots=1,
            retries=ingestion_retries,
        )
        publish_marts = build_parquet_mart_publish_task(
            task_id="publish_market_marts",
            pool=pool,
            pool_slots=2,
            retries=0,
        )
        [refresh_market_history, sync_current_references] >> publish_marts

    return _daily_refresh()


def build_parquet_backfill_dag(
    *,
    dag_id: str,
    command_name: str,
    tags: list[str],
    has_date_range: bool = True,
    use_writer_pool: bool = True,
):
    command = ["everef", command_name]
    if has_date_range:
        command.extend(
            [
                "--start-date",
                "{{ params.start_date or '' }}",
                "--end-date",
                "{{ params.end_date or '' }}",
            ]
        )
    command.extend(parquet_ingestion_command_args())

    task_id = f"sync_raw_{command_name.replace('-', '_')}"

    params = (
        {
            "start_date": Param("2022-06-01", type=["null", "string"]),
            "end_date": Param(None, type=["null", "string"]),
        }
        if has_date_range
        else None
    )
    pool = canonical_writer_pool() if use_writer_pool else None

    @dag(
        dag_id=dag_id,
        schedule=None,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        max_active_runs=1,
        tags=tags,
        params=params,
    )
    def _backfill():
        build_parquet_ingestion_task(
            task_id=task_id,
            command=command,
            pool=pool,
            pool_slots=1,
        )

    return _backfill()


def build_parquet_reference_backfill_dag(
    *,
    dag_id: str,
    tags: list[str],
    default_start_date: str | None = "2023-04-29",
    default_end_date: str | None = None,
    use_writer_pool: bool = True,
):
    command = [
        "everef",
        "references",
        "--history",
        "--start-date",
        "{{ params.start_date or '' }}",
        "--end-date",
        "{{ params.end_date or '' }}",
        *parquet_ingestion_command_args(),
    ]
    params = {
        "start_date": Param(default_start_date, type=["null", "string"]),
        "end_date": Param(default_end_date, type=["null", "string"]),
    }
    pool = canonical_writer_pool() if use_writer_pool else None

    @dag(
        dag_id=dag_id,
        schedule=None,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        max_active_runs=1,
        tags=tags,
        params=params,
    )
    def _backfill_references():
        build_parquet_ingestion_task(
            task_id="sync_raw_references",
            command=command,
            pool=pool,
            pool_slots=1,
        )

    return _backfill_references()


def shared_ingestion_command_args() -> list[str]:
    return [
        "--data-root",
        DATA_ROOT,
        "--raw-ledger-url",
        raw_ledger_url(),
        "--ducklake-catalog",
        ducklake_catalog_url(),
        "--ducklake-metadata-schema",
        "eve_market",
        "--ducklake-pg-pool-max-connections",
        ducklake_pg_pool_max_connections(),
        "--ducklake-pg-pool-wait-timeout-millis",
        ducklake_pg_pool_wait_timeout_millis(),
        "--ducklake-pg-pool-acquire-mode",
        ducklake_pg_pool_acquire_mode(),
    ]


def build_ingestion_task(*, task_id: str, command: list[str]) -> DockerOperator:
    return SeverityAwareDockerOperator(
        task_id=task_id,
        image=INGESTION_IMAGE,
        command=command,
        docker_url="unix://var/run/docker.sock",
        network_mode="eve-market-airflow-local",
        environment={
            "HOME": f"{DLT_SCRATCH_ROOT}/home",
            "TMPDIR": f"{DLT_SCRATCH_ROOT}/tmp",
            "INGEST_LOG_LEVEL": os.environ.get("INGEST_LOG_LEVEL", "DEBUG"),
            "EVE_DLT_STATE_DIR": f"{DLT_SCRATCH_ROOT}/dlt",
            "DLT_DATA_DIR": f"{DLT_SCRATCH_ROOT}/dlt",
            "DLT_LOCAL_DIR": f"{DLT_SCRATCH_ROOT}/local",
            "EVE_DUCKLAKE_LOCK_WAIT_TIMEOUT_SECONDS": ducklake_lock_wait_timeout_seconds(),
            "EVE_DUCKLAKE_PG_POOL_MAX_CONNECTIONS": ducklake_pg_pool_max_connections(),
            "EVE_DUCKLAKE_PG_POOL_WAIT_TIMEOUT_MILLIS": ducklake_pg_pool_wait_timeout_millis(),
            "EVE_DUCKLAKE_PG_POOL_ACQUIRE_MODE": ducklake_pg_pool_acquire_mode(),
        },
        mount_tmp_dir=False,
        mounts=[
            Mount(
                source=local_data_host_path(),
                target=DATA_ROOT,
                type="bind",
            )
        ],
        force_pull=should_force_pull(),
        auto_remove="success",
        retries=0,
        retry_delay=timedelta(minutes=5),
        execution_timeout=timedelta(hours=2),
    )


def build_backfill_dag(
    *,
    dag_id: str,
    command_name: str,
    tags: list[str],
    has_date_range: bool = True,
):
    command = ["everef", command_name]
    if has_date_range:
        command.extend(
            [
                "--start-date",
                "{{ params.start_date }}",
                "--end-date",
                "{{ params.end_date }}",
            ]
        )
    command.extend(shared_ingestion_command_args())

    task_id = f"sync_raw_{command_name.replace('-', '_')}"

    params = (
        {
            "start_date": Param("2026-01-01", type="string"),
            "end_date": Param("2026-01-01", type="string"),
        }
        if has_date_range
        else None
    )

    @dag(
        dag_id=dag_id,
        schedule=None,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        # Scheduler-level serialization reduces accidental overlap, but the writer-side
        # PostgreSQL advisory lock domains remain the concurrency source of truth.
        max_active_runs=1,
        tags=tags,
        params=params,
    )
    def _backfill():
        build_ingestion_task(task_id=task_id, command=command)

    return _backfill()


def build_bootstrap_backfill_dag(*, dag_id: str, tags: list[str]):
    params = {
        "start_date": Param("2026-01-01", type="string"),
        "end_date": Param("2026-01-01", type="string"),
    }

    @dag(
        dag_id=dag_id,
        schedule=None,
        start_date=datetime(2026, 1, 1),
        catchup=False,
        # Scheduler-level serialization reduces accidental overlap, but the writer-side
        # PostgreSQL advisory lock domains remain the concurrency source of truth.
        max_active_runs=1,
        tags=tags,
        params=params,
    )
    def _bootstrap_backfill():
        bootstrap_raw = build_ingestion_task(
            task_id="bootstrap_raw_ducklake",
            command=["ducklake", "bootstrap", "raw", *shared_ingestion_command_args()],
        )
        market_orders = build_ingestion_task(
            task_id="sync_raw_market_orders",
            command=[
                "everef",
                "market-orders",
                "--start-date",
                "{{ params.start_date }}",
                "--end-date",
                "{{ params.end_date }}",
                *shared_ingestion_command_args(),
            ],
        )
        market_history = build_parquet_ingestion_task(
            task_id="sync_raw_market_history",
            command=[
                "everef",
                "market-history",
                "--start-date",
                "{{ params.start_date }}",
                "--end-date",
                "{{ params.end_date }}",
                *parquet_ingestion_command_args(),
            ],
            pool=canonical_writer_pool(),
            pool_slots=1,
        )
        fuzzwork_orders = build_ingestion_task(
            task_id="sync_raw_fuzzwork_orders",
            command=[
                "everef",
                "fuzzwork-orders",
                "--start-date",
                "{{ params.start_date }}",
                "--end-date",
                "{{ params.end_date }}",
                *shared_ingestion_command_args(),
            ],
        )
        references = build_parquet_ingestion_task(
            task_id="sync_raw_references",
            command=["everef", "references", *parquet_ingestion_command_args()],
            pool=canonical_writer_pool(),
            pool_slots=1,
        )

        bootstrap_raw >> [market_orders, market_history, fuzzwork_orders, references]

    return _bootstrap_backfill()
