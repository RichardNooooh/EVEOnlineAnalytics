from __future__ import annotations

import json
import time
from datetime import date
from typing import TYPE_CHECKING, Any

import boto3
import duckdb
import pytest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from eve_ingest.__main__ import main
from eve_ingest.storage import fuzzwork_orders_original_key, fuzzwork_orders_typed_key
from testcontainers.core.container import DockerContainer
from tests.sources.everef.test_fuzzwork_orders import make_fuzzwork_orders_gz
from tests.sources.everef.test_market_orders import OrderSnapshotFixtureServer

if TYPE_CHECKING:
    from pathlib import Path


def _wait_for_seaweedfs_s3(client: Any, *, timeout_seconds: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            client.list_buckets()
            return
        except (ClientError, BotoCoreError) as exc:
            last_error = exc
            time.sleep(0.5)
    raise TimeoutError(f"SeaweedFS S3 endpoint did not become ready within {timeout_seconds}s: {last_error}")


@pytest.mark.real_duckdb
def test_cli_local_fuzzwork_orders_parquet_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for env_var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing-aws-creds"))

    f1 = "fuzzwork-orderset-101-2026-01-01_00-10-00.csv.gz"
    snap1 = make_fuzzwork_orders_gz(
        ["2001\t34\t2026-01-01T00:00:00Z\tfalse\t500\t500\t1\t4.50\t60003760\tregion\t90\t10000002\t101"]
    )
    data_root = tmp_path / "local-root"
    with OrderSnapshotFixtureServer(
        listings={"/fuzzwork/ordersets/2026/2026-01-01/": [f1]},
        archives={f"/fuzzwork/ordersets/2026/2026-01-01/{f1}": snap1},
    ) as server:
        argv = [
            "everef",
            "fuzzwork-orders",
            "--start-date",
            "2026-01-01",
            "--end-date",
            "2026-01-01",
            "--local",
            "--data-root",
            str(data_root),
            "--everef-base-url",
            server.base_url,
        ]
        assert main(argv) == 0
        server.requested_paths.clear()
        assert main(argv) == 0
        assert server.requested_paths == ["/fuzzwork/ordersets/2026/2026-01-01/"]

    d = date(2026, 1, 1)
    assert (data_root / fuzzwork_orders_original_key(d, 101, "2026-01-01_00-10-00")).is_file()
    parquet_path = data_root / fuzzwork_orders_typed_key(d, 101, "2026-01-01_00-10-00")
    assert parquet_path.is_file()
    con = duckdb.connect(":memory:")
    try:
        assert con.execute(f"SELECT order_id, order_set_id FROM read_parquet('{parquet_path}')").fetchall() == [
            (2001, 101)
        ]
    finally:
        con.close()


@pytest.mark.integration
def test_cli_seaweedfs_s3_fuzzwork_orders_and_no_local_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s3_config_path = tmp_path / "seaweedfs-s3.json"
    s3_config_path.write_text(
        json.dumps(
            {
                "identities": [
                    {
                        "name": "test-admin",
                        "credentials": [{"accessKey": "test-access-key", "secretKey": "test-secret-key"}],
                        "actions": ["Admin", "Read", "Write", "List", "Tagging"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    bucket = "eve-fuzzwork-orders-test"
    prefix = "fuzzwork-run"
    f1 = "fuzzwork-orderset-101-2026-01-01_00-10-00.csv.gz"
    snap1 = make_fuzzwork_orders_gz(
        ["2001\t34\t2026-01-01T00:00:00Z\tfalse\t500\t500\t1\t4.50\t60003760\tregion\t90\t10000002\t101"]
    )

    container = (
        DockerContainer("chrislusf/seaweedfs:4.55")
        .with_command("server -s3 -s3.config=/etc/seaweedfs/s3.json -dir=/data")
        .with_volume_mapping(str(s3_config_path), "/etc/seaweedfs/s3.json", mode="ro")
        .with_exposed_ports(8333)
    )
    with container as seaweedfs:
        host = seaweedfs.get_container_host_ip()
        port = seaweedfs.get_exposed_port(8333)
        endpoint_url = f"http://{host}:{port}"
        s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id="test-access-key",
            aws_secret_access_key="test-secret-key",
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}),
        )
        _wait_for_seaweedfs_s3(s3_client)
        s3_client.create_bucket(Bucket=bucket)

        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-access-key")
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret-key")
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        unused_local = tmp_path / "unused-local"
        monkeypatch.setenv("EVE_MARKET_DATA_ROOT", str(unused_local))

        with OrderSnapshotFixtureServer(
            listings={"/fuzzwork/ordersets/2026/2026-01-01/": [f1]},
            archives={f"/fuzzwork/ordersets/2026/2026-01-01/{f1}": snap1},
        ) as server:
            assert (
                main(
                    [
                        "everef",
                        "fuzzwork-orders",
                        "--start-date",
                        "2026-01-01",
                        "--end-date",
                        "2026-01-01",
                        "--s3-bucket",
                        bucket,
                        "--s3-prefix",
                        prefix,
                        "--s3-endpoint-url",
                        endpoint_url,
                        "--s3-region",
                        "us-east-1",
                        "--everef-base-url",
                        server.base_url,
                    ]
                )
                == 0
            )

            assert not unused_local.exists()
            d = date(2026, 1, 1)
            s3_client.head_object(
                Bucket=bucket, Key=f"{prefix}/{fuzzwork_orders_original_key(d, 101, '2026-01-01_00-10-00')}"
            )
            s3_client.head_object(
                Bucket=bucket, Key=f"{prefix}/{fuzzwork_orders_typed_key(d, 101, '2026-01-01_00-10-00')}"
            )

            bad_s3_exit = main(
                [
                    "everef",
                    "fuzzwork-orders",
                    "--start-date",
                    "2026-01-01",
                    "--end-date",
                    "2026-01-01",
                    "--s3-bucket",
                    bucket,
                    "--s3-endpoint-url",
                    "http://127.0.0.1:1",
                    "--s3-region",
                    "us-east-1",
                    "--everef-base-url",
                    server.base_url,
                ]
            )
            assert bad_s3_exit == 1
        assert not unused_local.exists()
