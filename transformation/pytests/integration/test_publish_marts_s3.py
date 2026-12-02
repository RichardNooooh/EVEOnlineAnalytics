from __future__ import annotations

import json
import time
from datetime import date
from typing import TYPE_CHECKING, Any

import boto3
import duckdb
import pytest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
from pytests.test_publish_marts import PROJECT_DIR, seed_typed_market_history
from testcontainers.core.container import DockerContainer
from transform.cli import main
from transform.publish_marts import MartPublishError, load_curated_marts_manifest, publish_market_marts
from transform.storage import (
    CURATED_MARTS_LATEST_KEY,
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    S3Storage,
    market_history_typed_key,
)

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


def _upload_seeded_market_history(
    s3_storage: S3Storage,
    staging_dir: Path,
    rows_by_date: dict[date, list[tuple[date, int, int, float, float, float, int, int]]],
) -> None:
    seed_typed_market_history(staging_dir, rows_by_date)
    for market_date in sorted(rows_by_date):
        key = market_history_typed_key(market_date)
        s3_storage.write_file(key, staging_dir / key)
    s3_storage.write_file(MARKET_HISTORY_ACCEPTED_COUNTS_KEY, staging_dir / MARKET_HISTORY_ACCEPTED_COUNTS_KEY)


@pytest.mark.integration
def test_seaweedfs_s3_publish_marts_failure_retention_and_no_local_fallback(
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
                        "credentials": [
                            {
                                "accessKey": "test-access-key",
                                "secretKey": "test-secret-key",
                            }
                        ],
                        "actions": ["Admin", "Read", "Write", "List", "Tagging"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    bucket = "eve-market-marts-test"
    prefix = "marts-run"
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
        unused_local_root = tmp_path / "unused-local-root"
        monkeypatch.setenv("EVE_MARKET_DATA_ROOT", str(unused_local_root))

        s3_storage = S3Storage(
            bucket=bucket,
            prefix=prefix,
            endpoint_url=endpoint_url,
            region_name="us-east-1",
            client=s3_client,
        )
        d1 = date(2026, 1, 1)
        d2 = date(2026, 1, 2)
        valid_rows = {
            d1: [(d1, 10000002, 34, 4.5, 5.0, 4.0, 100, 100000)],
            d2: [(d2, 10000002, 34, 5.0, 5.5, 4.5, 120, 120000)],
        }
        _upload_seeded_market_history(s3_storage, tmp_path / "seed-v1", valid_rows)

        exit_code = main(
            [
                "publish-marts",
                "--s3-bucket",
                bucket,
                "--s3-prefix",
                prefix,
                "--s3-endpoint-url",
                endpoint_url,
                "--s3-region",
                "us-east-1",
                "--project-dir",
                str(PROJECT_DIR),
                "--threads",
                "2",
            ]
        )
        assert exit_code == 0
        assert not unused_local_root.exists()

        manifest_v1 = load_curated_marts_manifest(s3_storage)
        assert manifest_v1 is not None
        assert manifest_v1.accepted_market_dates == 2

        # Download both marts referenced by latest.json and verify via standalone DuckDB
        dl_prices = tmp_path / "v1_prices.parquet"
        dl_volume = tmp_path / "v1_volume.parquet"
        assert s3_storage.read_to_file(manifest_v1.marts["curated_daily_prices"], dl_prices)
        assert s3_storage.read_to_file(manifest_v1.marts["curated_trade_volume"], dl_volume)
        con = duckdb.connect(":memory:")
        try:
            assert con.execute(f"SELECT COUNT(*) FROM read_parquet('{dl_prices}')").fetchone() == (2,)
            assert con.execute(f"SELECT COUNT(*) FROM read_parquet('{dl_volume}')").fetchone() == (2,)
        finally:
            con.close()

        # Failing dbt test candidate leaves S3 latest.json and v1 files intact
        bad_rows = dict(valid_rows)
        d3 = date(2026, 1, 3)
        bad_rows[d3] = [(d3, 10000002, 34, 5.0, 2.0, 8.0, 10, 50)]
        _upload_seeded_market_history(s3_storage, tmp_path / "seed-bad", bad_rows)

        with pytest.raises(MartPublishError, match="dbt build failed"):
            publish_market_marts(storage=s3_storage, project_dir=PROJECT_DIR, threads=2)

        assert load_curated_marts_manifest(s3_storage) == manifest_v1
        assert s3_storage.exists(CURATED_MARTS_LATEST_KEY)
        for key in manifest_v1.marts.values():
            assert s3_storage.exists(key)

        # Unreachable S3 fails without local fallback
        with pytest.raises(EndpointConnectionError):
            main(
                [
                    "publish-marts",
                    "--s3-bucket",
                    bucket,
                    "--s3-endpoint-url",
                    "http://127.0.0.1:1",
                    "--s3-region",
                    "us-east-1",
                    "--project-dir",
                    str(PROJECT_DIR),
                ]
            )
        assert not unused_local_root.exists()
