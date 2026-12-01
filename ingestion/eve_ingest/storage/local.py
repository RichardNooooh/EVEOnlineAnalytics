from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path
from uuid import uuid4

from eve_ingest.storage.backend import normalize_storage_key

_COPY_CHUNK_BYTES = 1024 * 1024


class LocalFilesystemStorage:
    """Filesystem storage backend for explicit --local mode.

    Uses same-filesystem staging in the destination directory followed by
    fsync + os.replace so readers never observe partial replacements.
    Requires no AWS credentials or boto3 runtime state.
    """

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
        tmp_path = self._staging_path(target)
        try:
            with tmp_path.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            self._unlink_quietly(tmp_path)
            raise

    def write_file(self, key: str, src_path: Path) -> None:
        target = self.resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._staging_path(target)
        try:
            with src_path.open("rb") as src, tmp_path.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=_COPY_CHUNK_BYTES)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp_path, target)
        except BaseException:
            self._unlink_quietly(tmp_path)
            raise

    def describe(self) -> str:
        return f"local://{self._root}"

    @staticmethod
    def _staging_path(target: Path) -> Path:
        return target.parent / f".{target.name}.{uuid4().hex}.tmp"

    @staticmethod
    def _unlink_quietly(path: Path) -> None:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
