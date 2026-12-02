from __future__ import annotations

import contextlib
import os
import re
import shutil
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

MARKET_HISTORY_ACCEPTED_COUNTS_KEY = "state/everef/market-history/accepted-counts.json"
REFERENCE_DATA_LATEST_KEY = "typed/everef/reference-data/latest.json"
REFERENCE_DATA_EXTRACTS_KEY = "typed/everef/reference-data/extracts.parquet"
REFERENCE_MANUFACTURING_HISTORY_PREFIX = "typed/everef/reference-data/history/manufacturing"
CURATED_MARTS_LATEST_KEY = "curated/market-marts/latest.json"
CURATED_MARTS_BUILDS_PREFIX = "curated/market-marts/builds"
CURATED_MART_NAMES: tuple[str, ...] = ("curated_daily_prices", "curated_trade_volume")
ANALYSIS_MARTS_LATEST_KEY = "curated/analysis-marts/latest.json"
ANALYSIS_MARTS_BUILDS_PREFIX = "curated/analysis-marts/builds"
ANALYSIS_MART_NAMES: tuple[str, ...] = (
    "dim_types",
    "int_forge_market_history",
    "int_study_panel",
    "int_study_panel_history",
    "int_manufacturing_state_spans",
    "int_blueprint_manufacturing_recipes",
)

_COPY_CHUNK_BYTES = 1024 * 1024
_NOT_FOUND_ERROR_CODES = frozenset({"NoSuchKey", "NotFound", "404"})
_BUILD_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def normalize_storage_key(key: str) -> str:
    """Validate and normalize a logical storage key shared by S3 and --local mode."""
    if not key or "\x00" in key:
        raise ValueError("Storage key must be a non-empty string without NUL bytes")
    if "\\" in key:
        raise ValueError(f"Storage key must use forward slashes: {key!r}")
    stripped = key.lstrip("/")
    if not stripped or stripped.endswith("/"):
        raise ValueError(f"Storage key must refer to a file, not a directory: {key!r}")

    segments = stripped.split("/")
    for segment in segments:
        if not segment or segment in {".", ".."}:
            raise ValueError(f"Storage key contains invalid path segment {segment!r}: {key!r}")
    return "/".join(segments)


def market_history_typed_key(market_date: date) -> str:
    return f"typed/everef/market-history/{market_date.isoformat()}.parquet"


def curated_mart_build_key(build_id: str, mart_name: str) -> str:
    if not build_id or _BUILD_ID_RE.fullmatch(build_id) is None or build_id in {".", ".."}:
        raise ValueError(f"Invalid mart build_id: {build_id!r}")
    if mart_name not in CURATED_MART_NAMES:
        raise ValueError(f"Unsupported curated mart {mart_name!r}; expected one of {CURATED_MART_NAMES}")
    return f"{CURATED_MARTS_BUILDS_PREFIX}/{build_id}/{mart_name}.parquet"


def analysis_mart_build_key(build_id: str, mart_name: str) -> str:
    if not build_id or _BUILD_ID_RE.fullmatch(build_id) is None or build_id in {".", ".."}:
        raise ValueError(f"Invalid analysis mart build_id: {build_id!r}")
    if mart_name not in ANALYSIS_MART_NAMES:
        raise ValueError(f"Unsupported analysis mart {mart_name!r}; expected one of {ANALYSIS_MART_NAMES}")
    return f"{ANALYSIS_MARTS_BUILDS_PREFIX}/{build_id}/{mart_name}.parquet"


@dataclass(frozen=True)
class StorageObject:
    key: str
    last_modified: datetime


class StorageBackend(Protocol):
    """Durable object store shared by S3 (default) and explicit --local mode."""

    def read_bytes(self, key: str) -> bytes | None: ...

    def read_to_file(self, key: str, dest_path: Path) -> bool: ...

    def write_bytes(self, key: str, data: bytes) -> None: ...

    def write_file(self, key: str, src_path: Path) -> None: ...

    def exists(self, key: str) -> bool: ...

    def list_objects(self, prefix: str) -> list[StorageObject]: ...

    def delete(self, key: str) -> None: ...

    def describe(self) -> str: ...


class LocalFilesystemStorage:
    """Filesystem storage backend for explicit --local mode with atomic os.replace."""

    def __init__(self, root: Path | str) -> None:
        root_str = str(root).strip()
        if not root_str:
            raise ValueError("Local storage root must not be empty")
        self._root = Path(root_str).resolve()

    @property
    def root(self) -> Path:
        return self._root

    def resolve_path(self, key: str) -> Path:
        normalized = normalize_storage_key(key)
        candidate = (self._root / normalized).resolve()
        if not candidate.is_relative_to(self._root):
            raise ValueError(f"Resolved storage path escapes root: {key!r}")
        return candidate

    def read_bytes(self, key: str) -> bytes | None:
        target = self.resolve_path(key)
        try:
            return target.read_bytes()
        except FileNotFoundError:
            return None

    def read_to_file(self, key: str, dest_path: Path) -> bool:
        target = self.resolve_path(key)
        if not target.is_file():
            return False
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with target.open("rb") as src, dest_path.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=_COPY_CHUNK_BYTES)
        return True

    def exists(self, key: str) -> bool:
        return self.resolve_path(key).is_file()

    def write_bytes(self, key: str, data: bytes) -> None:
        target = self.resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.parent / f".{target.name}.{uuid4().hex}.tmp"
        try:
            with tmp_path.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                tmp_path.unlink()
            raise

    def write_file(self, key: str, src_path: Path) -> None:
        target = self.resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.parent / f".{target.name}.{uuid4().hex}.tmp"
        try:
            with src_path.open("rb") as src, tmp_path.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=_COPY_CHUNK_BYTES)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                tmp_path.unlink()
            raise

    def list_objects(self, prefix: str) -> list[StorageObject]:
        cleaned = prefix.strip("/")
        base_dir = (self._root / cleaned).resolve() if cleaned else self._root
        if not base_dir.is_relative_to(self._root) or not base_dir.is_dir():
            return []
        results: list[StorageObject] = []
        for path in sorted(base_dir.rglob("*")):
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            rel = path.relative_to(self._root).as_posix()
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            results.append(StorageObject(key=rel, last_modified=mtime))
        return results

    def delete(self, key: str) -> None:
        target = self.resolve_path(key)
        with contextlib.suppress(FileNotFoundError):
            target.unlink()
        parent = target.parent
        while parent != self._root:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    def describe(self) -> str:
        return f"local://{self._root}"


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
    """Private S3 durable storage backend (default). Never falls back to local disk."""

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

    def object_key(self, key: str) -> str:
        normalized = normalize_storage_key(key)
        if not self._prefix:
            return normalized
        return f"{self._prefix}/{normalized}"

    def _logical_key(self, full_key: str) -> str:
        if not self._prefix:
            return full_key
        prefix_slash = f"{self._prefix}/"
        if full_key.startswith(prefix_slash):
            return full_key[len(prefix_slash) :]
        return full_key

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

    def list_objects(self, prefix: str) -> list[StorageObject]:
        cleaned = prefix.strip("/")
        full_prefix = f"{self._prefix}/{cleaned}" if self._prefix and cleaned else (cleaned or self._prefix)
        if full_prefix:
            full_prefix = f"{full_prefix}/"
        paginator = self._client.get_paginator("list_objects_v2")
        results: list[StorageObject] = []
        for page in paginator.paginate(Bucket=self._bucket, Prefix=full_prefix):
            for entry in page.get("Contents", []):
                last_mod = entry["LastModified"]
                if last_mod.tzinfo is None:
                    last_mod = last_mod.replace(tzinfo=UTC)
                results.append(
                    StorageObject(
                        key=self._logical_key(entry["Key"]),
                        last_modified=last_mod.astimezone(UTC),
                    )
                )
        results.sort(key=lambda obj: obj.key)
        return results

    def delete(self, key: str) -> None:
        obj_key = self.object_key(key)
        self._client.delete_object(Bucket=self._bucket, Key=obj_key)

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
