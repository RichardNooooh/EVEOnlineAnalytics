from __future__ import annotations

import json
import logging
import lzma
import re
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from eve_ingest.sources.everef.market_history import build_storage_backend
from eve_ingest.sources.everef.reference_client import (
    DEFAULT_REFERENCE_HISTORY_START_DATE,
    DatedReferenceArchive,
    EverefReferenceClient,
)
from eve_ingest.storage import (
    REFERENCE_ARCHIVES_INDEX_KEY,
    StorageBackend,
    reference_original_key,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from eve_ingest.cli.config import EverefReferencesCliConfig

logger = logging.getLogger(__name__)

TimeBasis = Literal["build_time", "archive_date"]
_VALID_TIME_BASES: frozenset[str] = frozenset({"build_time", "archive_date"})
_BRACKETED_TZ_SUFFIX_RE = re.compile(r"\[[A-Za-z0-9_./+-]+\]$")


class ReferenceArchiveValidationError(ValueError):
    """Raised when a downloaded Everef reference-data archive fails integrity or metadata checks."""


@dataclass(frozen=True)
class VerifiedReferenceArchive:
    members: tuple[str, ...]
    source_build_time: str | None
    time_basis: TimeBasis


@dataclass(frozen=True)
class ReferenceArchiveIndexEntry:
    extract_hash: str
    filename: str
    etag: str | None
    size: int
    source_build_time: str | None
    archive_date: str
    time_basis: TimeBasis
    members: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "extract_hash": self.extract_hash,
            "filename": self.filename,
            "etag": self.etag,
            "size": self.size,
            "source_build_time": self.source_build_time,
            "archive_date": self.archive_date,
            "time_basis": self.time_basis,
            "members": list(self.members),
        }

    @classmethod
    def from_dict(cls, date_key: str, raw: Mapping[str, Any]) -> ReferenceArchiveIndexEntry:
        parsed_key = _parse_canonical_iso_date(date_key, label="archives.json date key")

        extract_hash = raw.get("extract_hash")
        if not isinstance(extract_hash, str):
            raise ValueError(f"archives.json entry {date_key} has invalid extract_hash: {extract_hash!r}")
        reference_original_key(extract_hash)

        filename = raw.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError(f"archives.json entry {date_key} must have a non-empty filename")

        etag = raw.get("etag")
        if etag is not None and not isinstance(etag, str):
            raise ValueError(f"archives.json entry {date_key} has invalid etag: {etag!r}")

        size = raw.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ValueError(f"archives.json entry {date_key} has invalid size: {size!r}")

        archive_date = raw.get("archive_date")
        if not isinstance(archive_date, str) or archive_date != parsed_key:
            raise ValueError(f"archives.json entry {date_key} archive_date mismatch: {archive_date!r}")

        time_basis = raw.get("time_basis")
        if not isinstance(time_basis, str) or time_basis not in _VALID_TIME_BASES:
            raise ValueError(f"archives.json entry {date_key} has invalid time_basis: {time_basis!r}")

        source_build_time = raw.get("source_build_time")
        if time_basis == "build_time":
            source_build_time = _parse_iso_utc_timestamp(
                source_build_time,
                field_name=f"archives.json[{date_key}].source_build_time",
            )
            typed_time_basis: TimeBasis = "build_time"
        else:
            if source_build_time is not None:
                raise ValueError(
                    f"archives.json entry {date_key} must have source_build_time=null when time_basis='archive_date'"
                )
            typed_time_basis = "archive_date"

        raw_members = raw.get("members")
        if not isinstance(raw_members, list) or not all(isinstance(m, str) and m for m in raw_members):
            raise ValueError(f"archives.json entry {date_key} must have a list of non-empty member names")

        return cls(
            extract_hash=extract_hash,
            filename=filename,
            etag=etag,
            size=size,
            source_build_time=source_build_time,
            archive_date=archive_date,
            time_basis=typed_time_basis,
            members=tuple(raw_members),
        )


@dataclass
class ReferenceAcquisitionSummary:
    discovered_archives: int = 0
    skipped_archives: list[str] = field(default_factory=list)
    retained_archives: dict[str, str] = field(default_factory=dict)
    deduplicated_archives: list[str] = field(default_factory=list)
    failed_archives: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _AcquiredArchiveResult:
    index_entry: ReferenceArchiveIndexEntry
    fetched_at: datetime
    deduplicated: bool


class _HashLockPool:
    """Per-SHA-256 lock registry so concurrent workers do not upload duplicate identical blobs."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def lock_for(self, extract_hash: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(extract_hash)
            if lock is None:
                lock = threading.Lock()
                self._locks[extract_hash] = lock
            return lock


def _parse_canonical_iso_date(raw_value: object, *, label: str) -> str:
    if not isinstance(raw_value, str):
        raise ValueError(f"{label} must be a YYYY-MM-DD string, got {raw_value!r}")
    try:
        parsed = date.fromisoformat(raw_value)
    except ValueError as exc:
        raise ValueError(f"{label} is not a valid ISO date: {raw_value!r}") from exc
    if parsed.isoformat() != raw_value:
        raise ValueError(f"{label} must be canonical YYYY-MM-DD, got {raw_value!r}")
    return raw_value


def _parse_iso_utc_timestamp(raw_value: object, *, field_name: str) -> str:
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ReferenceArchiveValidationError(f"{field_name} must be a non-empty ISO-8601 UTC timestamp")
    text = _BRACKETED_TZ_SUFFIX_RE.sub("", raw_value.strip())
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ReferenceArchiveValidationError(f"{field_name} is not a valid ISO-8601 timestamp: {raw_value!r}") from exc
    if parsed.tzinfo is None:
        raise ReferenceArchiveValidationError(f"{field_name} must include a timezone offset: {raw_value!r}")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _normalize_member_name(raw_name: str) -> str:
    posix = PurePosixPath(raw_name).as_posix()
    while posix.startswith("./"):
        posix = posix[2:]
    return posix.lstrip("/")


def verify_reference_archive(archive_path: Path) -> VerifiedReferenceArchive:
    """Verify a .tar.xz reference archive in job-local scratch and inspect its metadata."""
    try:
        with tarfile.open(archive_path, mode="r:xz") as tar:
            members = tar.getmembers()
            file_members: dict[str, tarfile.TarInfo] = {}
            for member in members:
                if not member.isfile():
                    continue
                normalized = _normalize_member_name(member.name)
                if normalized:
                    file_members[normalized] = member

            sorted_names = tuple(sorted(file_members))
            json_names = [name for name in sorted_names if name.endswith(".json")]
            if not json_names:
                raise ReferenceArchiveValidationError(
                    f"Reference archive {archive_path.name} contains no .json members"
                )

            source_build_time: str | None = None
            time_basis: TimeBasis = "archive_date"

            meta_member = file_members.get("meta.json")
            if meta_member is not None:
                extracted = tar.extractfile(meta_member)
                if extracted is None:
                    raise ReferenceArchiveValidationError(
                        f"Unable to read meta.json from reference archive {archive_path.name}"
                    )
                raw_meta = extracted.read()
                try:
                    meta_payload = json.loads(raw_meta.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ReferenceArchiveValidationError(
                        f"Malformed meta.json in reference archive {archive_path.name}: {exc}"
                    ) from exc

                if not isinstance(meta_payload, dict):
                    raise ReferenceArchiveValidationError(
                        f"meta.json in {archive_path.name} must be a JSON object, got {type(meta_payload).__name__}"
                    )

                if "build_time" in meta_payload and meta_payload["build_time"] is not None:
                    source_build_time = _parse_iso_utc_timestamp(
                        meta_payload["build_time"],
                        field_name="meta.json build_time",
                    )
                    time_basis = "build_time"

            return VerifiedReferenceArchive(
                members=sorted_names,
                source_build_time=source_build_time,
                time_basis=time_basis,
            )
    except ReferenceArchiveValidationError:
        raise
    except (tarfile.TarError, lzma.LZMAError, EOFError, OSError) as exc:
        raise ReferenceArchiveValidationError(
            f"Corrupt or unreadable reference archive {archive_path.name}: {exc}"
        ) from exc


def load_reference_archives_index(storage: StorageBackend) -> dict[str, ReferenceArchiveIndexEntry]:
    """Read the dated reference archive index from durable storage."""
    raw = storage.read_bytes(REFERENCE_ARCHIVES_INDEX_KEY)
    if raw is None:
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Reference archive index is not valid UTF-8 JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError(f"Reference archive index must be a JSON object, got {type(payload).__name__}")

    raw_archives = payload.get("archives")
    if not isinstance(raw_archives, dict):
        raise ValueError(
            f"Reference archive index must contain an 'archives' object, got {type(raw_archives).__name__}"
        )

    entries: dict[str, ReferenceArchiveIndexEntry] = {}
    for date_key, raw_entry in raw_archives.items():
        if not isinstance(raw_entry, dict):
            raise ValueError(
                f"Reference archive index entry for {date_key!r} must be a JSON object, got {type(raw_entry).__name__}"
            )
        entries[date_key] = ReferenceArchiveIndexEntry.from_dict(date_key, raw_entry)
    return entries


def save_reference_archives_index(
    storage: StorageBackend,
    archives: Mapping[str, ReferenceArchiveIndexEntry],
) -> None:
    """Persist the dated reference archive index as deterministic sorted UTF-8 JSON."""
    payload = {
        "archives": {date_key: archives[date_key].to_dict() for date_key in sorted(archives)},
    }
    serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    storage.write_bytes(REFERENCE_ARCHIVES_INDEX_KEY, serialized.encode("utf-8"))


def acquire_reference_archives(
    *,
    storage: StorageBackend,
    client: EverefReferenceClient,
    history: bool = False,
    start_date: date | None = None,
    end_date: date | None = None,
    download_workers: int = 1,
    scratch_root: Path | None = None,
) -> ReferenceAcquisitionSummary:
    """Acquire raw dated Everef reference-data archives to durable S3 or --local storage."""
    if download_workers < 1:
        raise ValueError("download_workers must be at least 1")

    if not history and (start_date is not None or end_date is not None):
        raise ValueError("start_date and end_date require history=True")

    effective_start: date | None = None
    if history:
        effective_start = start_date if start_date is not None else DEFAULT_REFERENCE_HISTORY_START_DATE
        if end_date is not None and effective_start > end_date:
            raise ValueError("start_date must be on or before end_date")

    archives = load_reference_archives_index(storage)
    summary = ReferenceAcquisitionSummary()

    candidates = (
        client.list_dated_archives(start_date=effective_start, end_date=end_date)
        if history
        else [client.get_latest_dated_archive()]
    )
    summary.discovered_archives = len(candidates)

    to_fetch: list[DatedReferenceArchive] = []
    for entry in candidates:
        date_str = entry.archive_date.isoformat()
        existing = archives.get(date_str)
        if (
            existing is not None
            and entry.etag is not None
            and existing.etag == entry.etag
            and storage.exists(reference_original_key(existing.extract_hash))
        ):
            logger.info(
                "Skipping already retained reference archive archive_date=%s extract_hash=%s etag=%s",
                date_str,
                existing.extract_hash,
                existing.etag,
            )
            summary.skipped_archives.append(date_str)
            continue
        to_fetch.append(entry)

    hash_locks = _HashLockPool()

    def _record_result(entry: DatedReferenceArchive, result: _AcquiredArchiveResult) -> None:
        date_str = entry.archive_date.isoformat()
        next_archives = dict(archives)
        next_archives[date_str] = result.index_entry
        save_reference_archives_index(storage, next_archives)
        archives[date_str] = result.index_entry
        summary.retained_archives[date_str] = result.index_entry.extract_hash
        if result.deduplicated:
            summary.deduplicated_archives.append(date_str)

        logger.info(
            "Retained reference archive archive_date=%s fetched_at=%s extract_hash=%s time_basis=%s "
            "source_build_time=%s member_count=%d bytes=%d deduplicated=%s",
            date_str,
            result.fetched_at.isoformat().replace("+00:00", "Z"),
            result.index_entry.extract_hash,
            result.index_entry.time_basis,
            result.index_entry.source_build_time,
            len(result.index_entry.members),
            result.index_entry.size,
            result.deduplicated,
        )

    if download_workers == 1 or len(to_fetch) <= 1:
        for entry in to_fetch:
            date_str = entry.archive_date.isoformat()
            try:
                result = _acquire_single_archive(
                    entry=entry,
                    storage=storage,
                    client=client,
                    hash_locks=hash_locks,
                    scratch_root=scratch_root,
                )
                _record_result(entry, result)
            except Exception as exc:
                logger.exception("Failed reference archive acquisition archive_date=%s url=%s", date_str, entry.url)
                summary.failed_archives[date_str] = str(exc)
    else:
        with ThreadPoolExecutor(max_workers=download_workers) as executor:
            future_to_entry = {
                executor.submit(
                    _acquire_single_archive,
                    entry=entry,
                    storage=storage,
                    client=client,
                    hash_locks=hash_locks,
                    scratch_root=scratch_root,
                ): entry
                for entry in to_fetch
            }
            for future in as_completed(future_to_entry):
                entry = future_to_entry[future]
                date_str = entry.archive_date.isoformat()
                try:
                    result = future.result()
                    _record_result(entry, result)
                except Exception as exc:
                    logger.exception("Failed reference archive acquisition archive_date=%s url=%s", date_str, entry.url)
                    summary.failed_archives[date_str] = str(exc)

    logger.info(
        "Reference archive acquisition summary storage=%s history=%s discovered=%d skipped=%d retained=%d deduplicated=%d failed=%d",
        storage.describe(),
        history,
        summary.discovered_archives,
        len(summary.skipped_archives),
        len(summary.retained_archives),
        len(summary.deduplicated_archives),
        len(summary.failed_archives),
    )
    return summary


def _acquire_single_archive(
    *,
    entry: DatedReferenceArchive,
    storage: StorageBackend,
    client: EverefReferenceClient,
    hash_locks: _HashLockPool,
    scratch_root: Path | None,
) -> _AcquiredArchiveResult:
    date_str = entry.archive_date.isoformat()
    with tempfile.TemporaryDirectory(
        prefix=f"reference-data-{date_str}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)
        archive_path = scratch / entry.filename

        downloaded = client.download_archive(entry, archive_path)
        verified = verify_reference_archive(archive_path)

        original_key = reference_original_key(downloaded.sha256)
        with hash_locks.lock_for(downloaded.sha256):
            deduplicated = storage.exists(original_key)
            if not deduplicated:
                storage.write_file(original_key, archive_path)

        index_entry = ReferenceArchiveIndexEntry(
            extract_hash=downloaded.sha256,
            filename=entry.filename,
            etag=entry.etag,
            size=downloaded.bytes_downloaded,
            source_build_time=verified.source_build_time,
            archive_date=date_str,
            time_basis=verified.time_basis,
            members=verified.members,
        )
        return _AcquiredArchiveResult(
            index_entry=index_entry,
            fetched_at=downloaded.fetched_at,
            deduplicated=deduplicated,
        )


def run_pipeline(config: EverefReferencesCliConfig) -> int:
    storage = build_storage_backend(config.storage)
    with EverefReferenceClient(
        base_url=config.everef_base_url,
        timeout_seconds=config.http_timeout_seconds,
        max_retries=config.http_max_retries,
    ) as client:
        summary = acquire_reference_archives(
            storage=storage,
            client=client,
            history=config.history,
            start_date=config.start_date,
            end_date=config.end_date,
            download_workers=config.download_workers,
        )
    return 1 if summary.failed_archives else 0
