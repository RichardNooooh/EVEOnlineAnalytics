from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

_ORCHESTRATION_ROOT = Path(__file__).resolve().parents[1]
if str(_ORCHESTRATION_ROOT) not in sys.path:
    sys.path.insert(0, str(_ORCHESTRATION_ROOT))


def _load_dag_utils(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Import eve_market_airflow.dag_utils with lightweight stubs when Airflow is absent."""
    active_task_sink: list[list[Any]] = []

    if "airflow" not in sys.modules:
        airflow_mod = types.ModuleType("airflow")
        providers_mod = types.ModuleType("airflow.providers")
        docker_prov_mod = types.ModuleType("airflow.providers.docker")
        operators_mod = types.ModuleType("airflow.providers.docker.operators")
        docker_op_mod = types.ModuleType("airflow.providers.docker.operators.docker")
        sdk_mod = types.ModuleType("airflow.sdk")

        class _StubDockerOperator:
            def __init__(self, **kwargs: Any) -> None:
                self.upstream_tasks: list[Any] = []
                for k, v in kwargs.items():
                    setattr(self, k, v)
                if active_task_sink:
                    active_task_sink[-1].append(self)

            def __rshift__(self, other: Any) -> Any:
                if isinstance(other, list):
                    for task in other:
                        task.upstream_tasks.append(self)
                else:
                    other.upstream_tasks.append(self)
                return other

            def __rrshift__(self, other: Any) -> Any:
                if isinstance(other, list):
                    self.upstream_tasks.extend(other)
                else:
                    self.upstream_tasks.append(other)
                return self

        class _StubParam:
            def __init__(self, default: Any, **kwargs: Any) -> None:
                self.default = default
                self.kwargs = kwargs

        def _stub_dag(**dag_kwargs: Any):
            def _decorator(fn: Any) -> Any:
                def _factory() -> dict[str, Any]:
                    captured: list[Any] = []
                    active_task_sink.append(captured)
                    try:
                        result = fn()
                    finally:
                        active_task_sink.pop()
                    return {
                        "dag_kwargs": dag_kwargs,
                        "task": captured[0] if len(captured) == 1 else result,
                        "tasks": captured,
                    }

                return _factory

            return _decorator

        docker_op_mod.DockerOperator = _StubDockerOperator  # type: ignore[attr-defined]
        sdk_mod.Param = _StubParam  # type: ignore[attr-defined]
        sdk_mod.dag = _stub_dag  # type: ignore[attr-defined]

        for name, mod in (
            ("airflow", airflow_mod),
            ("airflow.providers", providers_mod),
            ("airflow.providers.docker", docker_prov_mod),
            ("airflow.providers.docker.operators", operators_mod),
            ("airflow.providers.docker.operators.docker", docker_op_mod),
            ("airflow.sdk", sdk_mod),
        ):
            monkeypatch.setitem(sys.modules, name, mod)

    if "docker.types" not in sys.modules:
        docker_mod = types.ModuleType("docker")
        docker_types_mod = types.ModuleType("docker.types")

        class _StubMount(dict):
            def __init__(self, *, source: str, target: str, type: str) -> None:
                super().__init__(Source=source, Target=target, Type=type)

        docker_types_mod.Mount = _StubMount  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "docker", docker_mod)
        monkeypatch.setitem(sys.modules, "docker.types", docker_types_mod)

    sys.modules.pop("eve_market_airflow.dag_utils", None)
    return importlib.import_module("eve_market_airflow.dag_utils")


def _load_dag_module(monkeypatch: pytest.MonkeyPatch, filename: str) -> Any:
    _load_dag_utils(monkeypatch)
    dag_path = _ORCHESTRATION_ROOT / "dags" / filename
    module_name = f"_test_dag_{dag_path.stem}"
    sys.modules.pop(module_name, None)
    spec = importlib.util.spec_from_file_location(module_name, dag_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_storage_mode_defaults_to_s3_and_rejects_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    dag_utils = _load_dag_utils(monkeypatch)
    monkeypatch.delenv("EVE_MARKET_STORAGE_MODE", raising=False)
    assert dag_utils.storage_mode() == "s3"

    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "invalid")
    with pytest.raises(ValueError, match="EVE_MARKET_STORAGE_MODE"):
        dag_utils.storage_mode()


def test_canonical_writer_pool_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    dag_utils = _load_dag_utils(monkeypatch)
    monkeypatch.delenv("EVE_MARKET_WRITER_POOL", raising=False)
    assert dag_utils.canonical_writer_pool() == "canonical_market_writer"

    monkeypatch.setenv("EVE_MARKET_WRITER_POOL", "   ")
    assert dag_utils.canonical_writer_pool() == "canonical_market_writer"

    monkeypatch.setenv("EVE_MARKET_WRITER_POOL", "custom_writer_pool")
    assert dag_utils.canonical_writer_pool() == "custom_writer_pool"


def test_build_parquet_ingestion_task_attaches_pool_only_when_provided(monkeypatch: pytest.MonkeyPatch) -> None:
    dag_utils = _load_dag_utils(monkeypatch)
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "local")

    without_pool = dag_utils.build_parquet_ingestion_task(task_id="no_pool", command=["everef", "references"])
    assert not hasattr(without_pool, "pool")
    assert not hasattr(without_pool, "pool_slots")

    with_pool = dag_utils.build_parquet_ingestion_task(
        task_id="with_pool",
        command=["everef", "references"],
        pool="canonical_market_writer",
        pool_slots=2,
    )
    assert with_pool.pool == "canonical_market_writer"
    assert with_pool.pool_slots == 2


def test_local_mode_passes_local_flag_mounts_root_and_omits_aws_creds(monkeypatch: pytest.MonkeyPatch) -> None:
    dag_utils = _load_dag_utils(monkeypatch)
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "local")
    monkeypatch.setenv("EVE_MARKET_LOCAL_DATA_HOST_PATH", "/tmp/custom-eve-root")
    monkeypatch.setenv("EVE_MARKET_EVEREF_BASE_URL", "http://fixture:8000")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "should-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "should-not-leak")

    args = dag_utils.parquet_ingestion_command_args()
    env = dag_utils.parquet_ingestion_environment()
    mounts = dag_utils.parquet_ingestion_mounts()

    assert args == ["--local", "--data-root", dag_utils.DATA_ROOT, "--everef-base-url", "http://fixture:8000"]
    assert "AWS_ACCESS_KEY_ID" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert env["TMPDIR"] == "/scratch/tmp"
    assert len(mounts) == 1
    assert mounts[0]["Source"] == "/tmp/custom-eve-root"
    assert mounts[0]["Target"] == dag_utils.DATA_ROOT


def test_s3_mode_omits_local_flag_and_mounts_and_forwards_s3_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    dag_utils = _load_dag_utils(monkeypatch)
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "s3")
    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "eve-market-test")
    monkeypatch.setenv("EVE_MARKET_S3_PREFIX", "ci-run")
    monkeypatch.setenv("EVE_MARKET_S3_ENDPOINT_URL", "http://seaweedfs:8333")
    monkeypatch.setenv("EVE_MARKET_S3_REGION", "us-east-1")
    monkeypatch.setenv("EVE_MARKET_EVEREF_BASE_URL", "http://fixture:8000")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "local-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "local-secret")

    args = dag_utils.parquet_ingestion_command_args()
    env = dag_utils.parquet_ingestion_environment()
    mounts = dag_utils.parquet_ingestion_mounts()

    assert "--local" not in args
    assert args == [
        "--s3-bucket",
        "eve-market-test",
        "--s3-prefix",
        "ci-run",
        "--s3-endpoint-url",
        "http://seaweedfs:8333",
        "--s3-region",
        "us-east-1",
        "--everef-base-url",
        "http://fixture:8000",
    ]
    assert mounts == []
    assert env["AWS_ACCESS_KEY_ID"] == "local-key"
    assert env["AWS_SECRET_ACCESS_KEY"] == "local-secret"
    assert env["EVE_MARKET_S3_BUCKET"] == "eve-market-test"


def test_backfill_dags_wire_writer_pool_commands_params_and_local_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "local")
    monkeypatch.delenv("EVE_MARKET_WRITER_POOL", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "should-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "should-not-leak")

    module = _load_dag_module(monkeypatch, "backfill_dags.py")

    market_history = module.backfill_market_history
    assert market_history["dag_kwargs"]["dag_id"] == "backfill_market_history"
    assert market_history["dag_kwargs"]["params"]["start_date"].default == "2022-06-01"
    assert market_history["dag_kwargs"]["params"]["start_date"].kwargs["type"] == ["null", "string"]
    assert market_history["dag_kwargs"]["params"]["end_date"].default is None
    assert market_history["dag_kwargs"]["params"]["end_date"].kwargs["type"] == ["null", "string"]
    mh_task = market_history["task"]
    assert mh_task.pool == "canonical_market_writer"
    assert mh_task.pool_slots == 1
    assert mh_task.command == [
        "everef",
        "market-history",
        "--start-date",
        "{{ params.start_date or '' }}",
        "--end-date",
        "{{ params.end_date or '' }}",
        "--local",
        "--data-root",
        "/opt/eve-market/data",
    ]
    assert "AWS_ACCESS_KEY_ID" not in mh_task.environment
    assert "AWS_SECRET_ACCESS_KEY" not in mh_task.environment

    sync_references = module.sync_references
    assert sync_references["dag_kwargs"]["dag_id"] == "sync_references"
    assert sync_references["dag_kwargs"]["params"] is None
    sync_ref_task = sync_references["task"]
    assert sync_ref_task.pool == "canonical_market_writer"
    assert sync_ref_task.pool_slots == 1
    assert sync_ref_task.command == [
        "everef",
        "references",
        "--local",
        "--data-root",
        "/opt/eve-market/data",
    ]
    assert "AWS_ACCESS_KEY_ID" not in sync_ref_task.environment
    assert "AWS_SECRET_ACCESS_KEY" not in sync_ref_task.environment

    backfill_references = module.backfill_references
    assert backfill_references["dag_kwargs"]["dag_id"] == "backfill_references"
    assert backfill_references["dag_kwargs"]["params"]["start_date"].default == "2023-04-29"
    assert backfill_references["dag_kwargs"]["params"]["start_date"].kwargs["type"] == ["null", "string"]
    assert backfill_references["dag_kwargs"]["params"]["end_date"].default is None
    assert backfill_references["dag_kwargs"]["params"]["end_date"].kwargs["type"] == ["null", "string"]
    bf_ref_task = backfill_references["task"]
    assert bf_ref_task.pool == "canonical_market_writer"
    assert bf_ref_task.pool_slots == 1
    assert bf_ref_task.command == [
        "everef",
        "references",
        "--history",
        "--start-date",
        "{{ params.start_date or '' }}",
        "--end-date",
        "{{ params.end_date or '' }}",
        "--local",
        "--data-root",
        "/opt/eve-market/data",
    ]
    assert "AWS_ACCESS_KEY_ID" not in bf_ref_task.environment
    assert "AWS_SECRET_ACCESS_KEY" not in bf_ref_task.environment

    for order_dag_id in ("backfill_market_orders", "backfill_fuzzwork_orders"):
        order_dag = getattr(module, order_dag_id)
        order_task = order_dag["task"]
        assert getattr(order_task, "pool", None) is None
        assert getattr(order_task, "pool_slots", None) is None
        assert "--ducklake-catalog" in order_task.command
        assert "--local" not in order_task.command


def test_backfill_dags_respect_custom_writer_pool_in_s3_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "s3")
    monkeypatch.setenv("EVE_MARKET_WRITER_POOL", "custom_market_pool")
    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "eve-market-prod")
    monkeypatch.delenv("EVE_MARKET_S3_PREFIX", raising=False)
    monkeypatch.delenv("EVE_MARKET_S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("EVE_MARKET_S3_REGION", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)

    module = _load_dag_module(monkeypatch, "backfill_dags.py")

    for dag_id in ("backfill_market_history", "sync_references", "backfill_references"):
        task = getattr(module, dag_id)["task"]
        assert task.pool == "custom_market_pool"
        assert task.pool_slots == 1
        assert "--local" not in task.command
        assert "--s3-bucket" in task.command
        assert "eve-market-prod" in task.command

    for order_dag_id in ("backfill_market_orders", "backfill_fuzzwork_orders"):
        order_task = getattr(module, order_dag_id)["task"]
        assert getattr(order_task, "pool", None) is None


def test_bootstrap_backfill_dag_uses_parquet_and_writer_pool_for_canonical_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "local")
    monkeypatch.delenv("EVE_MARKET_WRITER_POOL", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "should-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "should-not-leak")

    module = _load_dag_module(monkeypatch, "bootstrap_backfill_dag.py")
    tasks_by_id = {task.task_id: task for task in module.bootstrap_backfill_all["tasks"]}

    mh_task = tasks_by_id["sync_raw_market_history"]
    assert mh_task.pool == "canonical_market_writer"
    assert mh_task.pool_slots == 1
    assert "--local" in mh_task.command
    assert "AWS_ACCESS_KEY_ID" not in mh_task.environment

    ref_task = tasks_by_id["sync_raw_references"]
    assert ref_task.pool == "canonical_market_writer"
    assert ref_task.pool_slots == 1
    assert ref_task.command == ["everef", "references", "--local", "--data-root", "/opt/eve-market/data"]
    assert "AWS_ACCESS_KEY_ID" not in ref_task.environment

    for legacy_task_id in ("bootstrap_raw_ducklake", "sync_raw_market_orders", "sync_raw_fuzzwork_orders"):
        legacy_task = tasks_by_id[legacy_task_id]
        assert getattr(legacy_task, "pool", None) is None
        assert getattr(legacy_task, "pool_slots", None) is None


def test_daily_market_refresh_and_publish_marts_dags_wire_pool_and_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "s3")
    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "eve-market-prod")
    monkeypatch.setenv("EVE_MARKET_S3_PREFIX", "canonical")
    monkeypatch.setenv("EVE_MARKET_S3_REGION", "us-east-1")
    monkeypatch.delenv("EVE_MARKET_S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)
    monkeypatch.delenv("EVE_MARKET_WRITER_POOL", raising=False)
    monkeypatch.delenv("EVE_MARKET_DAILY_SCHEDULE", raising=False)

    module = _load_dag_module(monkeypatch, "daily_refresh_dag.py")

    daily = module.daily_market_refresh
    assert daily["dag_kwargs"]["dag_id"] == "daily_market_refresh"
    assert daily["dag_kwargs"]["schedule"] == "0 14 * * *"
    assert daily["dag_kwargs"]["catchup"] is False
    assert daily["dag_kwargs"]["max_active_runs"] == 1

    tasks = {task.task_id: task for task in daily["tasks"]}
    assert sorted(tasks.keys()) == [
        "publish_market_marts",
        "refresh_market_history",
        "sync_current_references",
    ]

    mh = tasks["refresh_market_history"]
    ref = tasks["sync_current_references"]
    marts = tasks["publish_market_marts"]

    assert mh.pool == "canonical_market_writer"
    assert mh.pool_slots == 1
    assert mh.retries == 2
    assert mh.command == [
        "everef",
        "market-history",
        "--s3-bucket",
        "eve-market-prod",
        "--s3-prefix",
        "canonical",
        "--s3-region",
        "us-east-1",
    ]

    assert ref.pool == "canonical_market_writer"
    assert ref.pool_slots == 1
    assert ref.retries == 2
    assert ref.command == [
        "everef",
        "references",
        "--s3-bucket",
        "eve-market-prod",
        "--s3-prefix",
        "canonical",
        "--s3-region",
        "us-east-1",
    ]
    assert "--history" not in ref.command

    assert marts.pool == "canonical_market_writer"
    assert marts.pool_slots == 2
    assert marts.retries == 0
    assert marts.image == "eve-market-transformation:local"
    assert marts.command == [
        "publish-marts",
        "--s3-bucket",
        "eve-market-prod",
        "--s3-prefix",
        "canonical",
        "--s3-region",
        "us-east-1",
    ]
    assert sorted(t.task_id for t in marts.upstream_tasks) == [
        "refresh_market_history",
        "sync_current_references",
    ]

    # Standalone manual mart publish DAG also acquires pool_slots=2 on canonical_market_writer
    manual_marts = module.publish_market_marts
    assert manual_marts["dag_kwargs"]["dag_id"] == "publish_market_marts"
    assert manual_marts["dag_kwargs"]["schedule"] is None
    manual_task = manual_marts["task"]
    assert manual_task.pool == "canonical_market_writer"
    assert manual_task.pool_slots == 2
    assert manual_task.command == marts.command
