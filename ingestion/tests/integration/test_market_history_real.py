from __future__ import annotations

import bz2
import json
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import boto3
import duckdb
import pytest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
from eve_ingest.__main__ import main
from eve_ingest.storage import (
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    market_history_original_key,
    market_history_typed_key,
)
from testcontainers.core.container import DockerContainer

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType


class _LocalFixtureServer:
    def __init__(self, *, totals: dict[str, int], archives: dict[str, bytes]) -> None:
        self.totals = totals
        self.archives = archives
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> _LocalFixtureServer:
        fixture = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/market-history/totals.json":
                    body = json.dumps(fixture.totals).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path in fixture.archives:
                    body = fixture.archives[self.path]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-bzip2")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _sample_fixtures() -> tuple[dict[str, int], dict[str, bytes]]:
    day1 = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"9.99,2026-01-01,10.50,9.50,1,24,2026-01-02T11:01:55Z,10000002,34\n"
        b"50.0,2026-01-01,55.0,45.0,3,100,2026-01-02T11:01:55Z,10000043,35\n"
    )
    day3 = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"10.25,2026-01-03,11.00,9.75,2,48,2026-01-04T11:01:55Z,10000002,34\n"
    )
    return (
        {"2026-01-01": 2, "2026-01-03": 1},
        {
            "/market-history/2026/market-history-2026-01-01.csv.bz2": day1,
            "/market-history/2026/market-history-2026-01-03.csv.bz2": day3,
        },
    )


def _wait_for_seaweedfs_s3(client, *, timeout_seconds: float = 30.0) -> None:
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
def test_cli_local_backfill_and_standalone_duckdb_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing-aws-creds"))

    totals, archives = _sample_fixtures()
    data_root = tmp_path / "local-root"

    with _LocalFixtureServer(totals=totals, archives=archives) as server:
        exit_code = main(
            [
                "everef",
                "market-history",
                "--start-date",
                "2026-01-01",
                "--end-date",
                "2026-01-03",
                "--local",
                "--data-root",
                str(data_root),
                "--everef-base-url",
                server.base_url,
            ]
        )

    assert exit_code == 0
    assert (data_root / market_history_original_key(date(2026, 1, 1))).is_file()
    assert (data_root / market_history_original_key(date(2026, 1, 3))).is_file()
    assert not (data_root / market_history_original_key(date(2026, 1, 2))).exists()

    counts = json.loads((data_root / MARKET_HISTORY_ACCEPTED_COUNTS_KEY).read_text(encoding="utf-8"))
    assert counts == {"2026-01-01": 2, "2026-01-03": 1}

    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            f"""
            SELECT date, region_id, type_id, average, highest, lowest, order_count, volume
            FROM read_parquet('{data_root}/typed/everef/market-history/*.parquet')
            ORDER BY date, region_id, type_id
            """
        ).fetchall()
    finally:
        con.close()

    assert rows == [
        (date(2026, 1, 1), 10000002, 34, 9.99, 10.5, 9.5, 1, 24),
        (date(2026, 1, 1), 10000043, 35, 50.0, 55.0, 45.0, 3, 100),
        (date(2026, 1, 3), 10000002, 34, 10.25, 11.0, 9.75, 2, 48),
    ]


@pytest.mark.real_duckdb
def test_cli_local_unbounded_refresh_handles_growth_and_rejects_shrink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing-aws-creds"))

    pre_min = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"1.0,2022-05-31,1.0,1.0,1,1,2022-06-01T00:00:00Z,10000002,34\n"
    )
    min_day = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"5.0,2022-06-01,5.5,4.5,2,10,2022-06-02T00:00:00Z,10000002,34\n"
    )
    day1_v1 = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"9.99,2026-01-01,10.50,9.50,1,24,2026-01-02T11:01:55Z,10000002,34\n"
        b"50.0,2026-01-01,55.0,45.0,3,100,2026-01-02T11:01:55Z,10000043,35\n"
    )
    day1_v2 = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"9.99,2026-01-01,10.50,9.50,1,24,2026-01-02T11:01:55Z,10000002,34\n"
        b"50.0,2026-01-01,55.0,45.0,3,100,2026-01-02T11:01:55Z,10000043,35\n"
        b"75.0,2026-01-01,80.0,70.0,4,200,2026-01-03T11:01:55Z,10000032,36\n"
    )
    day1_shrunk = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"9.99,2026-01-01,10.50,9.50,1,24,2026-01-04T11:01:55Z,10000002,34\n"
    )
    day3 = bz2.compress(
        b"average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id\n"
        b"10.25,2026-01-03,11.00,9.75,2,48,2026-01-04T11:01:55Z,10000002,34\n"
    )

    totals = {"2022-05-31": 1, "2022-06-01": 1, "2026-01-01": 2, "2026-01-03": 1}
    archives = {
        "/market-history/2022/market-history-2022-05-31.csv.bz2": pre_min,
        "/market-history/2022/market-history-2022-06-01.csv.bz2": min_day,
        "/market-history/2026/market-history-2026-01-01.csv.bz2": day1_v1,
        "/market-history/2026/market-history-2026-01-03.csv.bz2": day3,
    }
    data_root = tmp_path / "local-unbounded"

    with _LocalFixtureServer(totals=totals, archives=archives) as server:
        argv = [
            "everef",
            "market-history",
            "--local",
            "--data-root",
            str(data_root),
            "--everef-base-url",
            server.base_url,
        ]
        assert main(argv) == 0
        assert not (data_root / market_history_original_key(date(2022, 5, 31))).exists()
        assert json.loads((data_root / MARKET_HISTORY_ACCEPTED_COUNTS_KEY).read_text(encoding="utf-8")) == {
            "2022-06-01": 1,
            "2026-01-01": 2,
            "2026-01-03": 1,
        }

        # Partial growth: totals advertises 4, archive grows to 3.
        server.totals["2026-01-01"] = 4
        server.archives["/market-history/2026/market-history-2026-01-01.csv.bz2"] = day1_v2
        assert main(argv) == 0
        assert json.loads((data_root / MARKET_HISTORY_ACCEPTED_COUNTS_KEY).read_text(encoding="utf-8")) == {
            "2022-06-01": 1,
            "2026-01-01": 3,
            "2026-01-03": 1,
        }

        # Shrink attempt: totals advertises 5, archive shrinks to 1 -> fails with exit 1 and preserves 3 rows.
        server.totals["2026-01-01"] = 5
        server.archives["/market-history/2026/market-history-2026-01-01.csv.bz2"] = day1_shrunk
        assert main(argv) == 1
        assert json.loads((data_root / MARKET_HISTORY_ACCEPTED_COUNTS_KEY).read_text(encoding="utf-8")) == {
            "2022-06-01": 1,
            "2026-01-01": 3,
            "2026-01-03": 1,
        }

    con = duckdb.connect(":memory:")
    try:
        rows = con.execute(
            f"""
            SELECT date, region_id, type_id
            FROM read_parquet('{data_root}/typed/everef/market-history/*.parquet')
            ORDER BY date, region_id, type_id
            """
        ).fetchall()
    finally:
        con.close()

    assert rows == [
        (date(2022, 6, 1), 10000002, 34),
        (date(2026, 1, 1), 10000002, 34),
        (date(2026, 1, 1), 10000032, 36),
        (date(2026, 1, 1), 10000043, 35),
        (date(2026, 1, 3), 10000002, 34),
    ]


@pytest.mark.integration
def test_cli_seaweedfs_s3_backfill_and_duckdb_read(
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
    prefix = "backfill-test"
    totals, archives = _sample_fixtures()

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

        with _LocalFixtureServer(totals=totals, archives=archives) as server:
            exit_code = main(
                [
                    "everef",
                    "market-history",
                    "--start-date",
                    "2026-01-01",
                    "--end-date",
                    "2026-01-03",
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
        assert keys == [
            f"{prefix}/{market_history_original_key(date(2026, 1, 1))}",
            f"{prefix}/{market_history_original_key(date(2026, 1, 3))}",
            f"{prefix}/{MARKET_HISTORY_ACCEPTED_COUNTS_KEY}",
            f"{prefix}/{market_history_typed_key(date(2026, 1, 1))}",
            f"{prefix}/{market_history_typed_key(date(2026, 1, 3))}",
        ]

        counts_obj = s3_client.get_object(Bucket=bucket, Key=f"{prefix}/{MARKET_HISTORY_ACCEPTED_COUNTS_KEY}")
        assert json.loads(counts_obj["Body"].read().decode("utf-8")) == {"2026-01-01": 2, "2026-01-03": 1}

        con = duckdb.connect(":memory:")
        try:
            con.execute("INSTALL httpfs; LOAD httpfs;")
            con.execute(
                f"""
                CREATE SECRET test_seaweedfs (
                    TYPE S3,
                    KEY_ID 'test-access-key',
                    SECRET 'test-secret-key',
                    REGION 'us-east-1',
                    ENDPOINT '{host}:{port}',
                    URL_STYLE 'path',
                    USE_SSL false
                )
                """
            )
            rows = con.execute(
                f"""
                SELECT date, region_id, type_id, average, highest, lowest, order_count, volume
                FROM read_parquet('s3://{bucket}/{prefix}/typed/everef/market-history/*.parquet')
                ORDER BY date, region_id, type_id
                """
            ).fetchall()
        finally:
            con.close()

        assert rows == [
            (date(2026, 1, 1), 10000002, 34, 9.99, 10.5, 9.5, 1, 24),
            (date(2026, 1, 1), 10000043, 35, 50.0, 55.0, 45.0, 3, 100),
            (date(2026, 1, 3), 10000002, 34, 10.25, 11.0, 9.75, 2, 48),
        ]

        # Confirm unreachable S3 endpoint fails and never falls back to local disk.
        with pytest.raises(EndpointConnectionError):
            main(
                [
                    "everef",
                    "market-history",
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
                ]
            )
        assert not unused_local_root.exists()
