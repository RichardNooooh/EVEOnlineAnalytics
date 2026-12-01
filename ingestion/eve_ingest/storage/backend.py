from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path


def normalize_storage_key(key: str) -> str:
    """Validate and normalize a logical storage key shared by S3 and local mode."""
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


class StorageBackend(Protocol):
    """Durable object store shared by S3 (default) and explicit --local mode."""

    def read_bytes(self, key: str) -> bytes | None:
        """Return object contents, or None when the object does not exist."""
        ...

    def read_to_file(self, key: str, dest_path: Path) -> bool:
        """Stream object contents to dest_path. Return False if the object does not exist."""
        ...

    def write_bytes(self, key: str, data: bytes) -> None:
        """Publish an object atomically from in-memory bytes."""
        ...

    def write_file(self, key: str, src_path: Path) -> None:
        """Publish an object atomically from a local file path."""
        ...

    def exists(self, key: str) -> bool:
        """Return True if an object exists at key."""
        ...

    def describe(self) -> str:
        """Return a safe, human-readable description of the storage target."""
        ...
