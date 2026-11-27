from __future__ import annotations

import importlib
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
    if "airflow" not in sys.modules:
        airflow_mod = types.ModuleType("airflow")
        providers_mod = types.ModuleType("airflow.providers")
        docker_prov_mod = types.ModuleType("airflow.providers.docker")
        operators_mod = types.ModuleType("airflow.providers.docker.operators")
        docker_op_mod = types.ModuleType("airflow.providers.docker.operators.docker")
        sdk_mod = types.ModuleType("airflow.sdk")

        class _StubDockerOperator:
            def __init__(self, **kwargs: Any) -> None:
                for k, v in kwargs.items():
                    setattr(self, k, v)

        class _StubParam:
            def __init__(self, default: Any, **kwargs: Any) -> None:
                self.default = default
                self.kwargs = kwargs

        def _stub_dag(**dag_kwargs: Any):
            def _decorator(fn: Any) -> Any:
                def _factory() -> dict[str, Any]:
                    return {"dag_kwargs": dag_kwargs, "task": fn()}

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


def test_storage_mode_defaults_to_s3_and_rejects_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    dag_utils = _load_dag_utils(monkeypatch)
    monkeypatch.delenv("EVE_MARKET_STORAGE_MODE", raising=False)
    assert dag_utils.storage_mode() == "s3"

    monkeypatch.setenv("EVE_MARKET_STORAGE_MODE", "invalid")
    with pytest.raises(ValueError, match="EVE_MARKET_STORAGE_MODE"):
        dag_utils.storage_mode()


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
