from __future__ import annotations

import io
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from eve_ingest.storage import (
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    REFERENCE_ARCHIVES_INDEX_KEY,
    REFERENCE_EXTRACTS_INDEX_KEY,
    REFERENCE_LATEST_MANIFEST_KEY,
    LocalFilesystemStorage,
    S3Storage,
    fuzzwork_orders_original_key,
    fuzzwork_orders_typed_key,
    market_history_original_key,
    market_history_typed_key,
    market_orders_original_key,
    market_orders_typed_key,
    normalize_storage_key,
    reference_dimension_key,
    reference_group_publication_key,
    reference_manufacturing_key,
    reference_original_key,
    reference_type_publication_key,
)


@pytest.mark.parametrize(
    ("raw_key", "expected"),
    [
        ("originals/everef/market-history/2026-01-01.csv.bz2", "originals/everef/market-history/2026-01-01.csv.bz2"),
        ("/typed/everef/market-history/2026-01-01.parquet", "typed/everef/market-history/2026-01-01.parquet"),
        (MARKET_HISTORY_ACCEPTED_COUNTS_KEY, "state/everef/market-history/accepted-counts.json"),
    ],
)
def test_normalize_storage_key_accepts_valid_keys(raw_key: str, expected: str) -> None:
    assert normalize_storage_key(raw_key) == expected


@pytest.mark.parametrize(
    "invalid_key",
    [
        "",
        "/",
        "dir/",
        "../escape.parquet",
        "a/../b.parquet",
        "a/./b.parquet",
        "a//b.parquet",
        r"a\b.parquet",
        "bad\x00key",
    ],
)
def test_normalize_storage_key_rejects_unsafe_keys(invalid_key: str) -> None:
    with pytest.raises(ValueError):
        normalize_storage_key(invalid_key)


def test_market_history_layout_keys() -> None:
    from datetime import date

    d = date(2026, 1, 5)
    assert market_history_original_key(d) == "originals/everef/market-history/2026-01-05.csv.bz2"
    assert market_history_typed_key(d) == "typed/everef/market-history/2026-01-05.parquet"
    assert MARKET_HISTORY_ACCEPTED_COUNTS_KEY == "state/everef/market-history/accepted-counts.json"


def test_reference_layout_keys() -> None:
    from datetime import date

    d = date(2023, 4, 29)
    digest = "a" * 64
    assert REFERENCE_ARCHIVES_INDEX_KEY == "state/everef/reference-data/archives.json"
    assert REFERENCE_LATEST_MANIFEST_KEY == "typed/everef/reference-data/latest.json"
    assert REFERENCE_EXTRACTS_INDEX_KEY == "typed/everef/reference-data/extracts.parquet"
    assert reference_original_key(d) == "originals/everef/reference-data/2023-04-29.tar.xz"
    assert reference_dimension_key(digest, "types") == f"typed/everef/reference-data/dimensions/{digest}/types.parquet"
    assert (
        reference_dimension_key(digest, "meta_groups")
        == f"typed/everef/reference-data/dimensions/{digest}/meta_groups.parquet"
    )
    assert (
        reference_manufacturing_key(digest, "materials")
        == f"typed/everef/reference-data/history/manufacturing/manufacturing_hash={digest}/materials.parquet"
    )
    assert (
        reference_type_publication_key(digest)
        == f"typed/everef/reference-data/history/type_publication_status/type_publication_hash={digest}/data.parquet"
    )
    assert (
        reference_group_publication_key(digest)
        == f"typed/everef/reference-data/history/group_publication_status/group_publication_hash={digest}/data.parquet"
    )
    assert normalize_storage_key(REFERENCE_ARCHIVES_INDEX_KEY) == REFERENCE_ARCHIVES_INDEX_KEY
    assert normalize_storage_key(REFERENCE_LATEST_MANIFEST_KEY) == REFERENCE_LATEST_MANIFEST_KEY
    assert normalize_storage_key(REFERENCE_EXTRACTS_INDEX_KEY) == REFERENCE_EXTRACTS_INDEX_KEY
    assert normalize_storage_key(reference_original_key(d)) == "originals/everef/reference-data/2023-04-29.tar.xz"

    with pytest.raises(ValueError, match="SHA-256"):
        reference_dimension_key("not-a-hash", "types")
    with pytest.raises(ValueError, match="Unsupported reference dimension"):
        reference_dimension_key(digest, "planets")
    with pytest.raises(ValueError, match="Unsupported manufacturing table"):
        reference_manufacturing_key(digest, "invention")


def test_order_snapshot_layout_keys() -> None:
    from datetime import date

    d = date(2026, 1, 15)
    ts = "2026-01-15_00-05-00"
    assert (
        market_orders_original_key(d, ts)
        == "originals/everef/market-orders/2026-01-15/market-orders-2026-01-15_00-05-00.v3.csv.bz2"
    )
    assert (
        market_orders_typed_key(d, ts)
        == "typed/everef/market-orders/source_date=2026-01-15/market-orders-2026-01-15_00-05-00.parquet"
    )
    assert (
        fuzzwork_orders_original_key(d, 12345, ts)
        == "originals/everef/fuzzwork-orders/2026-01-15/fuzzwork-orderset-12345-2026-01-15_00-05-00.csv.gz"
    )
    assert (
        fuzzwork_orders_typed_key(d, 12345, ts)
        == "typed/everef/fuzzwork-orders/source_date=2026-01-15/fuzzwork-orderset-12345-2026-01-15_00-05-00.parquet"
    )

    with pytest.raises(ValueError, match="snapshot_time"):
        market_orders_typed_key(d, "bad-ts")
    with pytest.raises(ValueError, match="order_set_id"):
        fuzzwork_orders_typed_key(d, -1, ts)


class TestLocalFilesystemStorage:
    def test_empty_root_reads_none_and_exists_false(self, tmp_path: Path) -> None:
        storage = LocalFilesystemStorage(tmp_path)
        assert storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY) is None
        assert storage.exists(MARKET_HISTORY_ACCEPTED_COUNTS_KEY) is False

    def test_write_bytes_and_write_file_stage_in_target_dir_and_replace_atomically(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        storage = LocalFilesystemStorage(tmp_path / "data")
        key = "typed/everef/market-history/2026-01-01.parquet"
        target = storage.resolve_path(key)

        observed_swaps: list[tuple[Path, Path]] = []
        real_replace = os.replace

        def tracking_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
            src_path = Path(src)
            dst_path = Path(dst)
            assert src_path.parent == dst_path.parent
            assert src_path.name.startswith(f".{dst_path.name}.")
            assert src_path.name.endswith(".tmp")
            observed_swaps.append((src_path, dst_path))
            real_replace(src, dst)

        monkeypatch.setattr(os, "replace", tracking_replace)

        storage.write_bytes(key, b"first-version")
        assert storage.read_bytes(key) == b"first-version"
        assert storage.exists(key) is True

        src_file = tmp_path / "candidate.parquet"
        src_file.write_bytes(b"second-version")
        storage.write_file(key, src_file)

        assert storage.read_bytes(key) == b"second-version"
        assert len(observed_swaps) == 2
        assert all(dst == target for _, dst in observed_swaps)
        leftover_temps = [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]
        assert leftover_temps == []

    def test_failed_replacement_preserves_existing_file_and_cleans_staging(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        storage = LocalFilesystemStorage(tmp_path / "data")
        key = MARKET_HISTORY_ACCEPTED_COUNTS_KEY
        storage.write_bytes(key, b'{"2026-01-01": 10}\n')

        def failing_replace(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
            raise OSError("simulated atomic replace failure")

        monkeypatch.setattr(os, "replace", failing_replace)

        with pytest.raises(OSError, match="simulated atomic replace failure"):
            storage.write_bytes(key, b'{"2026-01-01": 20}\n')

        assert storage.read_bytes(key) == b'{"2026-01-01": 10}\n'
        target = storage.resolve_path(key)
        assert [p.name for p in target.parent.iterdir()] == [target.name]

    def test_local_storage_needs_no_aws_credentials(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for env_var in (
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
            "AWS_PROFILE",
            "AWS_REGION",
            "AWS_DEFAULT_REGION",
        ):
            monkeypatch.delenv(env_var, raising=False)
        monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing-creds"))
        monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "missing-config"))

        storage = LocalFilesystemStorage(tmp_path / "empty-root")
        storage.write_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY, b"{}\n")
        assert storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY) == b"{}\n"

    def test_read_to_file_streams_existing_and_returns_false_when_missing(self, tmp_path: Path) -> None:
        storage = LocalFilesystemStorage(tmp_path / "data")
        dest = tmp_path / "out" / "streamed.bin"
        assert storage.read_to_file("originals/everef/reference-data/2026-01-01.tar.xz", dest) is False
        assert not dest.exists()

        storage.write_bytes("originals/everef/reference-data/2026-01-01.tar.xz", b"archive-payload")
        assert storage.read_to_file("originals/everef/reference-data/2026-01-01.tar.xz", dest) is True
        assert dest.read_bytes() == b"archive-payload"


class TestS3Storage:
    def test_rejects_empty_bucket(self) -> None:
        with pytest.raises(ValueError, match="S3 bucket must not be empty"):
            S3Storage(bucket="   ", client=MagicMock())

    def test_object_key_applies_normalized_prefix(self) -> None:
        storage = S3Storage(bucket="my-bucket", prefix="/prod/eve-market/", client=MagicMock())
        assert (
            storage.object_key(MARKET_HISTORY_ACCEPTED_COUNTS_KEY)
            == "prod/eve-market/state/everef/market-history/accepted-counts.json"
        )
        assert storage.describe() == "s3://my-bucket/prod/eve-market"

    def test_read_bytes_returns_none_only_for_missing_object(self) -> None:
        client = MagicMock()
        client.get_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Not found"}},
            "GetObject",
        )
        storage = S3Storage(bucket="my-bucket", client=client)

        assert storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY) is None

    def test_read_bytes_propagates_no_such_bucket_and_access_denied(self) -> None:
        for code in ("NoSuchBucket", "AccessDenied", "InvalidAccessKeyId"):
            client = MagicMock()
            client.get_object.side_effect = ClientError(
                {"Error": {"Code": code, "Message": "failure"}},
                "GetObject",
            )
            storage = S3Storage(bucket="my-bucket", client=client)
            with pytest.raises(ClientError):
                storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY)

    def test_write_and_read_roundtrip_with_injected_client(self, tmp_path: Path) -> None:
        objects: dict[tuple[str, str], bytes] = {}
        client = MagicMock()
        client.put_object.side_effect = lambda *, Bucket, Key, Body: objects.__setitem__((Bucket, Key), Body)

        def upload_file(filename: str, bucket: str, key: str) -> None:
            with open(filename, "rb") as handle:
                objects[(bucket, key)] = handle.read()

        def get_object(*, Bucket: str, Key: str) -> dict[str, object]:
            if (Bucket, Key) not in objects:
                raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject")
            return {"Body": io.BytesIO(objects[(Bucket, Key)])}

        def download_file(bucket: str, key: str, filename: str) -> None:
            if (bucket, key) not in objects:
                raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")
            Path(filename).write_bytes(objects[(bucket, key)])

        client.upload_file.side_effect = upload_file
        client.get_object.side_effect = get_object
        client.download_file.side_effect = download_file

        storage = S3Storage(bucket="test-bucket", prefix="run-1", client=client)
        src = tmp_path / "sample.parquet"
        src.write_bytes(b"parquet-bytes")

        storage.write_file("typed/everef/market-history/2026-01-01.parquet", src)
        storage.write_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY, b'{"2026-01-01": 1}\n')

        assert storage.read_bytes("typed/everef/market-history/2026-01-01.parquet") == b"parquet-bytes"
        assert storage.read_bytes(MARKET_HISTORY_ACCEPTED_COUNTS_KEY) == b'{"2026-01-01": 1}\n'

        dest = tmp_path / "downloaded.parquet"
        assert storage.read_to_file("typed/everef/market-history/2026-01-01.parquet", dest) is True
        assert dest.read_bytes() == b"parquet-bytes"
        assert storage.read_to_file("typed/everef/market-history/2099-01-01.parquet", tmp_path / "missing.bin") is False

    def test_write_failure_propagates_without_local_fallback(self, tmp_path: Path) -> None:
        client = MagicMock()
        client.upload_file.side_effect = EndpointConnectionError(endpoint_url="http://127.0.0.1:1")
        storage = S3Storage(bucket="test-bucket", endpoint_url="http://127.0.0.1:1", client=client)

        src = tmp_path / "sample.parquet"
        src.write_bytes(b"parquet-bytes")

        with pytest.raises(EndpointConnectionError):
            storage.write_file("typed/everef/market-history/2026-01-01.parquet", src)

    def test_custom_endpoint_uses_path_style_addressing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, object] = {}

        def fake_boto_client(service_name: str, **kwargs: object) -> MagicMock:
            captured["service_name"] = service_name
            captured.update(kwargs)
            return MagicMock()

        monkeypatch.setattr("eve_ingest.storage.s3.boto3.client", fake_boto_client)

        S3Storage(bucket="test-bucket", endpoint_url="http://seaweedfs:8333", region_name="us-east-1")

        assert captured["service_name"] == "s3"
        assert captured["endpoint_url"] == "http://seaweedfs:8333"
        assert captured["region_name"] == "us-east-1"
        config = captured["config"]
        assert config is not None
        assert getattr(config, "s3", None) == {"addressing_style": "path"}
