from __future__ import annotations

import hashlib
import json
import time
from datetime import date
from typing import TYPE_CHECKING, Any

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
from eve_ingest.__main__ import main
from eve_ingest.storage import REFERENCE_ARCHIVES_INDEX_KEY, reference_original_key
from testcontainers.core.container import DockerContainer
from tests.sources.everef.test_references import (
    EverefReferenceFixtureServer,
    make_reference_tar_xz,
)

if TYPE_CHECKING:
    from pathlib import Path


def _sample_reference_fixtures() -> tuple[dict[int, list[dict[str, Any]]], dict[str, bytes], dict[str, str]]:
    partial_2023 = make_reference_tar_xz(
        {
            "types.json": json.dumps(
                {
                    "34": {"type_id": 34, "name": {"en": "Tritanium"}, "published": True},
                }
            ),
        }
    )
    full_2026 = make_reference_tar_xz(
        {
            "types.json": json.dumps(
                {
                    "34": {"type_id": 34, "name": {"en": "Tritanium"}, "published": True},
                }
            ),
            "blueprints.json": json.dumps({"687": {"blueprint_type_id": 687}}),
            "meta.json": json.dumps({"build_time": "2026-11-26T12:28:19Z"}),
        }
    )
    h_2023 = hashlib.sha256(partial_2023).hexdigest()
    h_2026 = hashlib.sha256(full_2026).hexdigest()

    year_files = {
        2023: [
            {
                "name": "reference-data-2023-04-29.tar.xz",
                "url": "https://data.everef.net/reference-data/history/2023/reference-data-2023-04-29.tar.xz",
                "size": len(partial_2023),
                "etag": "etag-2023-04-29",
                "last_modified": "2023-04-29T12:00:00Z",
            }
        ],
        2026: [
            {
                "name": "reference-data-2026-11-25.tar.xz",
                "url": "https://data.everef.net/reference-data/history/2026/reference-data-2026-11-25.tar.xz",
                "size": len(full_2026),
                "etag": "etag-2026-11-25",
                "last_modified": "2026-11-25T12:28:19Z",
            },
            {
                "name": "reference-data-2026-11-26.tar.xz",
                "url": "https://data.everef.net/reference-data/history/2026/reference-data-2026-11-26.tar.xz",
                "size": len(full_2026),
                "etag": "etag-2026-11-26",
                "last_modified": "2026-11-26T12:28:19Z",
            },
        ],
    }
    archives = {
        "/reference-data/history/2023/reference-data-2023-04-29.tar.xz": partial_2023,
        "/reference-data/history/2026/reference-data-2026-11-25.tar.xz": full_2026,
        "/reference-data/history/2026/reference-data-2026-11-26.tar.xz": full_2026,
    }
    hashes = {
        "2023-04-29": h_2023,
        "2026-11-25": h_2026,
        "2026-11-26": h_2026,
    }
    return year_files, archives, hashes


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
def test_cli_local_reference_acquisition_history_and_latest_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing-aws-creds"))

    year_files, archives, hashes = _sample_reference_fixtures()
    data_root = tmp_path / "local-root"

    with EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server:
        exit_code = main(
            [
                "everef",
                "references",
                "--history",
                "--start-date",
                "2023-04-29",
                "--end-date",
                "",
                "--local",
                "--data-root",
                str(data_root),
                "--everef-base-url",
                server.base_url,
            ]
        )
        assert exit_code == 0

        # Subsequent latest-mode sync skips download since newest dated archive + etag is retained.
        server.requested_paths.clear()
        exit_code_latest = main(
            [
                "everef",
                "references",
                "--local",
                "--data-root",
                str(data_root),
                "--everef-base-url",
                server.base_url,
            ]
        )
        assert exit_code_latest == 0
        assert server.requested_paths == [
            "/reference-data/history/index.json",
            "/reference-data/history/2026/index.json",
        ]

    assert (data_root / reference_original_key(date(2023, 4, 29))).is_file()
    assert (data_root / reference_original_key(date(2026, 11, 25))).is_file()
    assert (data_root / reference_original_key(date(2026, 11, 26))).is_file()
    stored_originals = sorted(p.name for p in (data_root / "originals/everef/reference-data").iterdir())
    assert stored_originals == ["2023-04-29.tar.xz", "2026-11-25.tar.xz", "2026-11-26.tar.xz"]

    index = json.loads((data_root / REFERENCE_ARCHIVES_INDEX_KEY).read_text(encoding="utf-8"))
    assert sorted(index["archives"].keys()) == ["2023-04-29", "2026-11-25", "2026-11-26"]
    assert index["archives"]["2023-04-29"]["time_basis"] == "archive_date"
    assert index["archives"]["2023-04-29"]["source_build_time"] is None
    assert index["archives"]["2023-04-29"]["members"] == ["types.json"]
    assert index["archives"]["2026-11-26"]["time_basis"] == "build_time"
    assert index["archives"]["2026-11-26"]["source_build_time"] == "2026-11-26T12:28:19Z"
    assert index["archives"]["2026-11-25"]["extract_hash"] == hashes["2026-11-26"]


@pytest.mark.integration
def test_cli_seaweedfs_s3_reference_acquisition_and_no_local_fallback(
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

    bucket = "eve-market-test"
    prefix = "references-test"
    year_files, archives, hashes = _sample_reference_fixtures()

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

        with EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server:
            exit_code = main(
                [
                    "everef",
                    "references",
                    "--history",
                    "--start-date",
                    "2023-04-29",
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

        assert exit_code == 0
        assert not unused_local_root.exists()

        listed = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
        keys = sorted(obj["Key"] for obj in listed.get("Contents", []))
        assert keys == sorted(
            [
                f"{prefix}/{reference_original_key(date(2023, 4, 29))}",
                f"{prefix}/{reference_original_key(date(2026, 11, 25))}",
                f"{prefix}/{reference_original_key(date(2026, 11, 26))}",
                f"{prefix}/{REFERENCE_ARCHIVES_INDEX_KEY}",
            ]
        )

        index_obj = s3_client.get_object(Bucket=bucket, Key=f"{prefix}/{REFERENCE_ARCHIVES_INDEX_KEY}")
        payload = json.loads(index_obj["Body"].read().decode("utf-8"))
        assert sorted(payload["archives"].keys()) == ["2023-04-29", "2026-11-25", "2026-11-26"]
        assert payload["archives"]["2026-11-26"]["extract_hash"] == hashes["2026-11-26"]

        # Confirm unreachable S3 endpoint fails and never falls back to local disk.
        with pytest.raises(EndpointConnectionError):
            main(
                [
                    "everef",
                    "references",
                    "--s3-bucket",
                    bucket,
                    "--s3-endpoint-url",
                    "http://127.0.0.1:1",
                    "--s3-region",
                    "us-east-1",
                ]
            )
        assert not unused_local_root.exists()
