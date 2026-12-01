from __future__ import annotations

from contextlib import closing
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from eve_ingest.storage.backend import normalize_storage_key

if TYPE_CHECKING:
    from pathlib import Path

_NOT_FOUND_ERROR_CODES = frozenset({"NoSuchKey", "NotFound", "404"})


def _normalize_prefix(prefix: str) -> str:
    cleaned = prefix.strip().strip("/")
    if not cleaned:
        return ""
    return normalize_storage_key(cleaned)


def _is_not_found_error(exc: ClientError) -> bool:
    error = exc.response.get("Error", {})
    code = str(error.get("Code", ""))
    return code in _NOT_FOUND_ERROR_CODES


class S3Storage:
    """Private S3 durable storage backend (default).

    Failures propagate directly to callers and never fall back to local disk.
    """

    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "",
        endpoint_url: str | None = None,
        region_name: str | None = None,
        client: Any | None = None,
    ) -> None:
        cleaned_bucket = bucket.strip()
        if not cleaned_bucket:
            raise ValueError("S3 bucket must not be empty")
        self._bucket = cleaned_bucket
        self._prefix = _normalize_prefix(prefix)
        self._endpoint_url = endpoint_url.strip() if endpoint_url and endpoint_url.strip() else None
        self._region_name = region_name.strip() if region_name and region_name.strip() else None
        self._client = client if client is not None else self._build_client()

    @property
    def bucket(self) -> str:
        return self._bucket

    @property
    def prefix(self) -> str:
        return self._prefix

    @property
    def endpoint_url(self) -> str | None:
        return self._endpoint_url

    def object_key(self, key: str) -> str:
        normalized = normalize_storage_key(key)
        if not self._prefix:
            return normalized
        return f"{self._prefix}/{normalized}"

    def read_bytes(self, key: str) -> bytes | None:
        obj_key = self.object_key(key)
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=obj_key)
        except ClientError as exc:
            if _is_not_found_error(exc):
                return None
            raise
        with closing(response["Body"]) as body:
            return bytes(body.read())

    def read_to_file(self, key: str, dest_path: Path) -> bool:
        obj_key = self.object_key(key)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._client.download_file(self._bucket, obj_key, str(dest_path))
        except ClientError as exc:
            if _is_not_found_error(exc):
                return False
            raise
        return True

    def exists(self, key: str) -> bool:
        obj_key = self.object_key(key)
        try:
            self._client.head_object(Bucket=self._bucket, Key=obj_key)
        except ClientError as exc:
            if _is_not_found_error(exc):
                return False
            raise
        return True

    def write_bytes(self, key: str, data: bytes) -> None:
        obj_key = self.object_key(key)
        self._client.put_object(Bucket=self._bucket, Key=obj_key, Body=data)

    def write_file(self, key: str, src_path: Path) -> None:
        obj_key = self.object_key(key)
        self._client.upload_file(str(src_path), self._bucket, obj_key)

    def describe(self) -> str:
        location = f"s3://{self._bucket}/{self._prefix}" if self._prefix else f"s3://{self._bucket}"
        if self._endpoint_url:
            return f"{location} (endpoint={self._endpoint_url})"
        return location

    def _build_client(self) -> Any:
        config = Config(s3={"addressing_style": "path"}) if self._endpoint_url else None
        return boto3.client(
            "s3",
            endpoint_url=self._endpoint_url,
            region_name=self._region_name,
            config=config,
        )
