from __future__ import annotations

import io
import json
import logging
import lzma
import re
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

import pyarrow as pa
import pyarrow.parquet as pq

from eve_ingest.sources.everef.market_history import build_storage_backend
from eve_ingest.sources.everef.reference_client import (
    DEFAULT_REFERENCE_HISTORY_START_DATE,
    DatedReferenceArchive,
    EverefReferenceClient,
)
from eve_ingest.sources.everef.reference_validation import (
    DIMENSION_NAMES,
    REFERENCE_EXTRACTS_SCHEMA,
    ProjectedReferenceExtract,
    ReferenceArchiveValidationError,
    parse_and_project_reference_archive,
    write_reference_parquet,
)
from eve_ingest.storage import (
    REFERENCE_ARCHIVES_INDEX_KEY,
    REFERENCE_EXTRACTS_INDEX_KEY,
    REFERENCE_LATEST_MANIFEST_KEY,
    StorageBackend,
    reference_dimension_key,
    reference_group_publication_key,
    reference_manufacturing_key,
    reference_original_key,
    reference_type_publication_key,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from eve_ingest.cli.config import EverefReferencesCliConfig

logger = logging.getLogger(__name__)

TimeBasis = Literal["build_time", "archive_date"]
_VALID_TIME_BASES: frozenset[str] = frozenset({"build_time", "archive_date"})
_BRACKETED_TZ_SUFFIX_RE = re.compile(r"\[[A-Za-z0-9_./+-]+\]$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_MANIFEST_HISTORY_KEYS: frozenset[str] = frozenset(
    {
        "manufacturing_activities",
        "manufacturing_materials",
        "manufacturing_products",
        "type_publication_status",
        "group_publication_status",
    }
)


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
        if not isinstance(extract_hash, str) or _SHA256_HEX_RE.fullmatch(extract_hash) is None:
            raise ValueError(f"archives.json entry {date_key} has invalid extract_hash: {extract_hash!r}")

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


@dataclass(frozen=True)
class ReferenceLatestManifest:
    archive_date: str
    extract_hash: str
    source_build_time: str | None
    time_basis: TimeBasis
    dimensions: dict[str, str]
    history: dict[str, str]

    def ordering_key(self) -> tuple[str, str]:
        return _extract_ordering_key(self.archive_date, self.source_build_time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_date": self.archive_date,
            "extract_hash": self.extract_hash,
            "source_build_time": self.source_build_time,
            "time_basis": self.time_basis,
            "dimensions": dict(sorted(self.dimensions.items())),
            "history": dict(sorted(self.history.items())),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ReferenceLatestManifest:
        archive_date = _parse_canonical_iso_date(raw.get("archive_date"), label="latest.json archive_date")
        extract_hash = raw.get("extract_hash")
        if not isinstance(extract_hash, str) or _SHA256_HEX_RE.fullmatch(extract_hash) is None:
            raise ValueError(f"latest.json has invalid extract_hash: {extract_hash!r}")

        time_basis = raw.get("time_basis")
        if not isinstance(time_basis, str) or time_basis not in _VALID_TIME_BASES:
            raise ValueError(f"latest.json has invalid time_basis: {time_basis!r}")

        source_build_time = raw.get("source_build_time")
        if time_basis == "build_time":
            source_build_time = _parse_iso_utc_timestamp(
                source_build_time,
                field_name="latest.json.source_build_time",
            )
            typed_time_basis: TimeBasis = "build_time"
        else:
            if source_build_time is not None:
                raise ValueError("latest.json must have source_build_time=null when time_basis='archive_date'")
            typed_time_basis = "archive_date"

        raw_dimensions = raw.get("dimensions")
        if not isinstance(raw_dimensions, dict):
            raise ValueError("latest.json must contain a 'dimensions' object")
        dimensions: dict[str, str] = {}
        for name in DIMENSION_NAMES:
            path = raw_dimensions.get(name)
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"latest.json dimensions missing valid key for {name!r}")
            dimensions[name] = path

        raw_history = raw.get("history")
        if not isinstance(raw_history, dict):
            raise ValueError("latest.json must contain a 'history' object")
        history: dict[str, str] = {}
        for name in sorted(_REQUIRED_MANIFEST_HISTORY_KEYS):
            path = raw_history.get(name)
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"latest.json history missing valid key for {name!r}")
            history[name] = path

        return cls(
            archive_date=archive_date,
            extract_hash=extract_hash,
            source_build_time=source_build_time,
            time_basis=typed_time_basis,
            dimensions=dimensions,
            history=history,
        )


@dataclass(frozen=True)
class ReferenceExtractRow:
    archive_date: date
    extract_hash: str
    source_build_time: datetime | None
    time_basis: TimeBasis
    is_complete: bool
    manufacturing_hash: str | None
    type_publication_hash: str | None
    group_publication_hash: str | None


@dataclass
class ReferenceAcquisitionSummary:
    discovered_archives: int = 0
    skipped_archives: list[str] = field(default_factory=list)
    retained_archives: dict[str, str] = field(default_factory=dict)
    projected_archives: dict[str, str] = field(default_factory=dict)
    failed_archives: dict[str, str] = field(default_factory=dict)
    latest_updated: bool = False
    latest_extract_hash: str | None = None


@dataclass(frozen=True)
class _PreparedArchiveResult:
    index_entry: ReferenceArchiveIndexEntry
    projected: ProjectedReferenceExtract
    fetched_at: datetime | None
    downloaded: bool


def _extract_ordering_key(archive_date: str, source_build_time: str | None) -> tuple[str, str]:
    return (archive_date, source_build_time or "")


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


def _timestamp_str_to_datetime(ts: str | None) -> datetime | None:
    if ts is None:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(UTC)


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


def load_reference_latest_manifest(storage: StorageBackend) -> ReferenceLatestManifest | None:
    """Read the atomic latest reference manifest from durable storage, or None if absent."""
    raw = storage.read_bytes(REFERENCE_LATEST_MANIFEST_KEY)
    if raw is None:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Reference latest manifest is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Reference latest manifest must be a JSON object, got {type(payload).__name__}")
    return ReferenceLatestManifest.from_dict(payload)


def save_reference_latest_manifest(storage: StorageBackend, manifest: ReferenceLatestManifest) -> None:
    """Persist typed/everef/reference-data/latest.json as deterministic UTF-8 JSON."""
    serialized = json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n"
    storage.write_bytes(REFERENCE_LATEST_MANIFEST_KEY, serialized.encode("utf-8"))


def load_reference_extracts(storage: StorageBackend) -> dict[str, ReferenceExtractRow]:
    """Read typed/everef/reference-data/extracts.parquet into a map keyed by ISO archive_date."""
    raw = storage.read_bytes(REFERENCE_EXTRACTS_INDEX_KEY)
    if raw is None:
        return {}
    table = pq.read_table(io.BytesIO(raw))
    rows: dict[str, ReferenceExtractRow] = {}
    for rec in table.to_pylist():
        arch_date = rec["archive_date"]
        if not isinstance(arch_date, date):
            raise ValueError(f"extracts.parquet has invalid archive_date: {arch_date!r}")
        time_basis = rec["time_basis"]
        if time_basis not in _VALID_TIME_BASES:
            raise ValueError(f"extracts.parquet has invalid time_basis: {time_basis!r}")
        typed_tb: TimeBasis = "build_time" if time_basis == "build_time" else "archive_date"
        rows[arch_date.isoformat()] = ReferenceExtractRow(
            archive_date=arch_date,
            extract_hash=str(rec["extract_hash"]),
            source_build_time=rec["source_build_time"],
            time_basis=typed_tb,
            is_complete=bool(rec["is_complete"]),
            manufacturing_hash=rec["manufacturing_hash"],
            type_publication_hash=rec["type_publication_hash"],
            group_publication_hash=rec["group_publication_hash"],
        )
    return rows


def save_reference_extracts(
    storage: StorageBackend,
    extracts: Mapping[str, ReferenceExtractRow],
    *,
    scratch_root: Path | None = None,
) -> None:
    """Persist typed/everef/reference-data/extracts.parquet sorted by archive_date."""
    ordered = [extracts[key] for key in sorted(extracts)]
    table = pa.Table.from_arrays(
        [
            pa.array([r.archive_date for r in ordered], type=pa.date32()),
            pa.array([r.extract_hash for r in ordered], type=pa.string()),
            pa.array([r.source_build_time for r in ordered], type=pa.timestamp("us", tz="UTC")),
            pa.array([r.time_basis for r in ordered], type=pa.string()),
            pa.array([r.is_complete for r in ordered], type=pa.bool_()),
            pa.array([r.manufacturing_hash for r in ordered], type=pa.string()),
            pa.array([r.type_publication_hash for r in ordered], type=pa.string()),
            pa.array([r.group_publication_hash for r in ordered], type=pa.string()),
        ],
        schema=REFERENCE_EXTRACTS_SCHEMA,
    )
    with tempfile.TemporaryDirectory(
        prefix="reference-extracts-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        tmp_path = Path(tmp_dir) / "extracts.parquet"
        write_reference_parquet(table, tmp_path)
        storage.write_file(REFERENCE_EXTRACTS_INDEX_KEY, tmp_path)


def _is_extract_published(
    storage: StorageBackend,
    entry: ReferenceArchiveIndexEntry,
    extract_row: ReferenceExtractRow | None,
    current_latest: ReferenceLatestManifest | None,
    *,
    require_complete: bool,
) -> bool:
    """Return True if all typed Parquet outputs (and latest.json when eligible) are already durable."""
    if extract_row is None or extract_row.extract_hash != entry.extract_hash:
        return False
    if require_complete and not extract_row.is_complete:
        return False

    if extract_row.manufacturing_hash is not None:
        for table_name in ("activities", "materials", "products"):
            if not storage.exists(reference_manufacturing_key(extract_row.manufacturing_hash, table_name)):
                return False
    if extract_row.type_publication_hash is not None and not storage.exists(
        reference_type_publication_key(extract_row.type_publication_hash)
    ):
        return False
    if extract_row.group_publication_hash is not None and not storage.exists(
        reference_group_publication_key(extract_row.group_publication_hash)
    ):
        return False

    candidate_key = _extract_ordering_key(entry.archive_date, entry.source_build_time)
    if extract_row.is_complete and (current_latest is None or candidate_key >= current_latest.ordering_key()):
        if current_latest is None or current_latest.extract_hash != entry.extract_hash:
            return False
        for dim_path in current_latest.dimensions.values():
            if not storage.exists(dim_path):
                return False

    return True


def _write_parquet_if_missing(
    storage: StorageBackend,
    key: str,
    table: pa.Table,
    *,
    scratch_dir: Path,
    filename: str,
) -> None:
    if storage.exists(key):
        return
    tmp_path = scratch_dir / filename
    write_reference_parquet(table, tmp_path)
    storage.write_file(key, tmp_path)


def _publish_projected_extract(
    *,
    storage: StorageBackend,
    index_entry: ReferenceArchiveIndexEntry,
    projected: ProjectedReferenceExtract,
    extracts: dict[str, ReferenceExtractRow],
    current_latest: ReferenceLatestManifest | None,
    require_complete: bool,
    scratch_root: Path | None,
) -> tuple[ReferenceExtractRow, ReferenceLatestManifest | None, bool]:
    """Publish typed Parquet tables, update extracts.parquet, and atomically advance latest.json if eligible."""
    if require_complete and not projected.is_complete:
        reasons: list[str] = []
        if projected.missing_members:
            reasons.append(f"missing members: {', '.join(projected.missing_members)}")
        if projected.empty_members:
            reasons.append(f"empty members: {', '.join(projected.empty_members)}")
        detail = "; ".join(reasons) or "incomplete extract"
        raise ReferenceArchiveValidationError(
            f"Reference archive {index_entry.archive_date} is not a complete current extract ({detail})"
        )

    candidate_key = _extract_ordering_key(index_entry.archive_date, index_entry.source_build_time)
    can_promote_latest = projected.is_complete and (
        current_latest is None or candidate_key >= current_latest.ordering_key()
    )

    with tempfile.TemporaryDirectory(
        prefix=f"reference-publish-{index_entry.archive_date}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)

        mfg_hash: str | None = None
        if projected.manufacturing is not None:
            mfg_hash = projected.manufacturing.manufacturing_hash
            _write_parquet_if_missing(
                storage,
                reference_manufacturing_key(mfg_hash, "activities"),
                projected.manufacturing.activities,
                scratch_dir=scratch,
                filename="manufacturing_activities.parquet",
            )
            _write_parquet_if_missing(
                storage,
                reference_manufacturing_key(mfg_hash, "materials"),
                projected.manufacturing.materials,
                scratch_dir=scratch,
                filename="manufacturing_materials.parquet",
            )
            _write_parquet_if_missing(
                storage,
                reference_manufacturing_key(mfg_hash, "products"),
                projected.manufacturing.products,
                scratch_dir=scratch,
                filename="manufacturing_products.parquet",
            )

        if projected.type_publication_status is not None and projected.type_publication_hash is not None:
            _write_parquet_if_missing(
                storage,
                reference_type_publication_key(projected.type_publication_hash),
                projected.type_publication_status,
                scratch_dir=scratch,
                filename="type_publication_status.parquet",
            )

        if projected.group_publication_status is not None and projected.group_publication_hash is not None:
            _write_parquet_if_missing(
                storage,
                reference_group_publication_key(projected.group_publication_hash),
                projected.group_publication_status,
                scratch_dir=scratch,
                filename="group_publication_status.parquet",
            )

        dim_keys: dict[str, str] = {}
        if can_promote_latest:
            if projected.dimensions is None:
                raise ReferenceArchiveValidationError(
                    f"Reference archive {index_entry.archive_date} was eligible for latest.json "
                    "but dimension tables were not projected"
                )
            for dim_name in DIMENSION_NAMES:
                dim_key = reference_dimension_key(index_entry.extract_hash, dim_name)
                _write_parquet_if_missing(
                    storage,
                    dim_key,
                    projected.dimensions[dim_name],
                    scratch_dir=scratch,
                    filename=f"dim_{dim_name}.parquet",
                )
                dim_keys[dim_name] = dim_key

    extract_row = ReferenceExtractRow(
        archive_date=date.fromisoformat(index_entry.archive_date),
        extract_hash=index_entry.extract_hash,
        source_build_time=_timestamp_str_to_datetime(index_entry.source_build_time),
        time_basis=index_entry.time_basis,
        is_complete=projected.is_complete,
        manufacturing_hash=mfg_hash,
        type_publication_hash=projected.type_publication_hash,
        group_publication_hash=projected.group_publication_hash,
    )
    next_extracts = dict(extracts)
    next_extracts[index_entry.archive_date] = extract_row
    save_reference_extracts(storage, next_extracts, scratch_root=scratch_root)
    extracts[index_entry.archive_date] = extract_row

    if can_promote_latest:
        assert mfg_hash is not None
        assert projected.type_publication_hash is not None
        assert projected.group_publication_hash is not None
        new_manifest = ReferenceLatestManifest(
            archive_date=index_entry.archive_date,
            extract_hash=index_entry.extract_hash,
            source_build_time=index_entry.source_build_time,
            time_basis=index_entry.time_basis,
            dimensions=dim_keys,
            history={
                "manufacturing_activities": reference_manufacturing_key(mfg_hash, "activities"),
                "manufacturing_materials": reference_manufacturing_key(mfg_hash, "materials"),
                "manufacturing_products": reference_manufacturing_key(mfg_hash, "products"),
                "type_publication_status": reference_type_publication_key(projected.type_publication_hash),
                "group_publication_status": reference_group_publication_key(projected.group_publication_hash),
            },
        )
        if current_latest != new_manifest:
            save_reference_latest_manifest(storage, new_manifest)
            return extract_row, new_manifest, True
        return extract_row, current_latest, False

    return extract_row, current_latest, False


def _prepare_downloaded_archive(
    *,
    entry: DatedReferenceArchive,
    storage: StorageBackend,
    client: EverefReferenceClient,
    project_dimensions: bool,
    scratch_root: Path | None,
) -> _PreparedArchiveResult:
    date_str = entry.archive_date.isoformat()
    with tempfile.TemporaryDirectory(
        prefix=f"reference-data-{date_str}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        scratch = Path(tmp_dir)
        archive_path = scratch / entry.filename

        downloaded = client.download_archive(entry, archive_path)
        verified = verify_reference_archive(archive_path)

        original_key = reference_original_key(entry.archive_date)
        storage.write_file(original_key, archive_path)

        projected = parse_and_project_reference_archive(
            archive_path,
            project_dimensions=project_dimensions,
            expected_members=verified.members,
        )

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
        return _PreparedArchiveResult(
            index_entry=index_entry,
            projected=projected,
            fetched_at=downloaded.fetched_at,
            downloaded=True,
        )


def _prepare_retained_archive(
    *,
    index_entry: ReferenceArchiveIndexEntry,
    storage: StorageBackend,
    project_dimensions: bool,
    scratch_root: Path | None,
) -> _PreparedArchiveResult:
    parsed_date = date.fromisoformat(index_entry.archive_date)
    original_key = reference_original_key(parsed_date)
    with tempfile.TemporaryDirectory(
        prefix=f"reference-replay-{index_entry.archive_date}-",
        dir=str(scratch_root) if scratch_root is not None else None,
    ) as tmp_dir:
        archive_path = Path(tmp_dir) / index_entry.filename
        if not storage.read_to_file(original_key, archive_path):
            raise FileNotFoundError(
                f"Retained reference archive missing from storage: {original_key} "
                f"(archive_date={index_entry.archive_date})"
            )
        projected = parse_and_project_reference_archive(
            archive_path,
            project_dimensions=project_dimensions,
            expected_members=index_entry.members,
        )
        return _PreparedArchiveResult(
            index_entry=index_entry,
            projected=projected,
            fetched_at=None,
            downloaded=False,
        )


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
    """Acquire dated Everef reference archives and publish typed Parquet projections."""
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
    extracts = load_reference_extracts(storage)
    current_latest = load_reference_latest_manifest(storage)
    summary = ReferenceAcquisitionSummary(
        latest_extract_hash=current_latest.extract_hash if current_latest is not None else None,
    )

    candidates = (
        client.list_dated_archives(start_date=effective_start, end_date=end_date)
        if history
        else [client.get_latest_dated_archive()]
    )
    summary.discovered_archives = len(candidates)

    require_complete = not history
    to_download: list[DatedReferenceArchive] = []
    to_converge: list[ReferenceArchiveIndexEntry] = []

    for entry in candidates:
        date_str = entry.archive_date.isoformat()
        existing = archives.get(date_str)
        if (
            existing is not None
            and entry.etag is not None
            and existing.etag == entry.etag
            and storage.exists(reference_original_key(entry.archive_date))
        ):
            if _is_extract_published(
                storage,
                existing,
                extracts.get(date_str),
                current_latest,
                require_complete=require_complete,
            ):
                logger.info(
                    "Skipping already published reference archive archive_date=%s extract_hash=%s etag=%s",
                    date_str,
                    existing.extract_hash,
                    existing.etag,
                )
                summary.skipped_archives.append(date_str)
                continue
            logger.info(
                "Converging typed Parquet from retained original archive_date=%s extract_hash=%s etag=%s",
                date_str,
                existing.extract_hash,
                existing.etag,
            )
            to_converge.append(existing)
            continue
        to_download.append(entry)

    def _record_prepared(result: _PreparedArchiveResult) -> None:
        nonlocal current_latest
        idx = result.index_entry
        date_str = idx.archive_date

        if result.downloaded:
            next_archives = dict(archives)
            next_archives[date_str] = idx
            save_reference_archives_index(storage, next_archives)
            archives[date_str] = idx
            summary.retained_archives[date_str] = idx.extract_hash

            fetched_iso = result.fetched_at.isoformat().replace("+00:00", "Z") if result.fetched_at else "n/a"
            logger.info(
                "Retained reference archive archive_date=%s fetched_at=%s extract_hash=%s time_basis=%s "
                "source_build_time=%s member_count=%d bytes=%d",
                date_str,
                fetched_iso,
                idx.extract_hash,
                idx.time_basis,
                idx.source_build_time,
                len(idx.members),
                idx.size,
            )

        extract_row, updated_latest, latest_changed = _publish_projected_extract(
            storage=storage,
            index_entry=idx,
            projected=result.projected,
            extracts=extracts,
            current_latest=current_latest,
            require_complete=require_complete,
            scratch_root=scratch_root,
        )
        current_latest = updated_latest
        summary.projected_archives[date_str] = idx.extract_hash
        if latest_changed:
            summary.latest_updated = True
        if current_latest is not None:
            summary.latest_extract_hash = current_latest.extract_hash

        logger.info(
            "Published typed reference extract archive_date=%s extract_hash=%s is_complete=%s "
            "manufacturing_hash=%s type_pub_hash=%s group_pub_hash=%s latest_updated=%s",
            date_str,
            idx.extract_hash,
            extract_row.is_complete,
            extract_row.manufacturing_hash,
            extract_row.type_publication_hash,
            extract_row.group_publication_hash,
            latest_changed,
        )

    def _needs_dimensions(date_str: str, source_build_time: str | None) -> bool:
        if current_latest is None:
            return True
        return _extract_ordering_key(date_str, source_build_time) >= current_latest.ordering_key()

    # Process newest-first so the newest complete extract establishes latest.json immediately
    # and older historical extracts skip writing superseded dimensions/{extract_hash}/ files.
    to_converge.sort(key=lambda e: e.archive_date, reverse=True)
    to_download.sort(key=lambda e: e.archive_date, reverse=True)

    # 1. Converge already-retained originals without downloading
    for existing in to_converge:
        date_str = existing.archive_date
        try:
            prepared = _prepare_retained_archive(
                index_entry=existing,
                storage=storage,
                project_dimensions=_needs_dimensions(date_str, existing.source_build_time),
                scratch_root=scratch_root,
            )
            _record_prepared(prepared)
        except Exception as exc:
            logger.exception("Failed converging retained reference archive archive_date=%s", date_str)
            summary.failed_archives[date_str] = str(exc)

    # 2. Download, retain, and project new archives
    if download_workers == 1 or len(to_download) <= 1:
        for entry in to_download:
            date_str = entry.archive_date.isoformat()
            try:
                prepared = _prepare_downloaded_archive(
                    entry=entry,
                    storage=storage,
                    client=client,
                    project_dimensions=(current_latest is None or date_str >= current_latest.archive_date),
                    scratch_root=scratch_root,
                )
                _record_prepared(prepared)
            except Exception as exc:
                logger.exception("Failed reference archive acquisition archive_date=%s url=%s", date_str, entry.url)
                summary.failed_archives[date_str] = str(exc)
    else:
        with ThreadPoolExecutor(max_workers=download_workers) as executor:
            future_to_entry = {
                executor.submit(
                    _prepare_downloaded_archive,
                    entry=entry,
                    storage=storage,
                    client=client,
                    project_dimensions=(
                        current_latest is None or entry.archive_date.isoformat() >= current_latest.archive_date
                    ),
                    scratch_root=scratch_root,
                ): entry
                for entry in to_download
            }
            for future in as_completed(future_to_entry):
                entry = future_to_entry[future]
                date_str = entry.archive_date.isoformat()
                try:
                    prepared = future.result()
                    _record_prepared(prepared)
                except Exception as exc:
                    logger.exception(
                        "Failed reference archive acquisition archive_date=%s url=%s",
                        date_str,
                        entry.url,
                    )
                    summary.failed_archives[date_str] = str(exc)

    logger.info(
        "Reference acquisition summary storage=%s history=%s discovered=%d skipped=%d retained=%d "
        "projected=%d latest_updated=%s failed=%d",
        storage.describe(),
        history,
        summary.discovered_archives,
        len(summary.skipped_archives),
        len(summary.retained_archives),
        len(summary.projected_archives),
        summary.latest_updated,
        len(summary.failed_archives),
    )
    return summary


def replay_retained_reference_archives(
    *,
    storage: StorageBackend,
    start_date: date | None = None,
    end_date: date | None = None,
    scratch_root: Path | None = None,
) -> ReferenceAcquisitionSummary:
    """Project typed reference Parquet completely offline from retained originals in archives.json."""
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ValueError("start_date must be on or before end_date")

    archives = load_reference_archives_index(storage)
    extracts = load_reference_extracts(storage)
    current_latest = load_reference_latest_manifest(storage)
    summary = ReferenceAcquisitionSummary(
        latest_extract_hash=current_latest.extract_hash if current_latest is not None else None,
    )

    selected: list[ReferenceArchiveIndexEntry] = []
    for date_str in sorted(archives):
        parsed = date.fromisoformat(date_str)
        if start_date is not None and parsed < start_date:
            continue
        if end_date is not None and parsed > end_date:
            continue
        selected.append(archives[date_str])

    summary.discovered_archives = len(selected)

    # Project newest-eligible complete archive first? Or chronological:
    # Chronological naturally advances latest.json to the newest complete archive in the range,
    # while checking the newest date in `selected` lets us avoid writing intermediate dimensions/
    # directories for older archives when replaying a multi-year range!
    newest_complete_candidate_date: str | None = None
    for entry in reversed(selected):
        if (
            current_latest is not None
            and _extract_ordering_key(entry.archive_date, entry.source_build_time) < current_latest.ordering_key()
        ):
            break
        newest_complete_candidate_date = entry.archive_date
        break

    # Process in reverse chronological order so the newest complete archive establishes latest.json
    # immediately and older historical archives skip building/writing unused dimensions/{hash}/ tables!
    for entry in reversed(selected):
        date_str = entry.archive_date
        if _is_extract_published(
            storage,
            entry,
            extracts.get(date_str),
            current_latest,
            require_complete=False,
        ):
            summary.skipped_archives.append(date_str)
            continue

        needs_dimensions = (
            current_latest is None
            or _extract_ordering_key(date_str, entry.source_build_time) >= current_latest.ordering_key()
            or date_str == newest_complete_candidate_date
        )
        try:
            prepared = _prepare_retained_archive(
                index_entry=entry,
                storage=storage,
                project_dimensions=needs_dimensions,
                scratch_root=scratch_root,
            )
            extract_row, updated_latest, latest_changed = _publish_projected_extract(
                storage=storage,
                index_entry=entry,
                projected=prepared.projected,
                extracts=extracts,
                current_latest=current_latest,
                require_complete=False,
                scratch_root=scratch_root,
            )
            current_latest = updated_latest
            summary.projected_archives[date_str] = entry.extract_hash
            if latest_changed:
                summary.latest_updated = True
            if current_latest is not None:
                summary.latest_extract_hash = current_latest.extract_hash

            logger.info(
                "Replayed retained reference archive archive_date=%s extract_hash=%s is_complete=%s "
                "manufacturing_hash=%s type_pub_hash=%s group_pub_hash=%s latest_updated=%s",
                date_str,
                entry.extract_hash,
                extract_row.is_complete,
                extract_row.manufacturing_hash,
                extract_row.type_publication_hash,
                extract_row.group_publication_hash,
                latest_changed,
            )
        except Exception as exc:
            logger.exception("Failed offline replay of reference archive archive_date=%s", date_str)
            summary.failed_archives[date_str] = str(exc)

    logger.info(
        "Reference offline replay summary storage=%s discovered=%d skipped=%d projected=%d latest_updated=%s failed=%d",
        storage.describe(),
        summary.discovered_archives,
        len(summary.skipped_archives),
        len(summary.projected_archives),
        summary.latest_updated,
        len(summary.failed_archives),
    )
    return summary


def run_pipeline(config: EverefReferencesCliConfig) -> int:
    storage = build_storage_backend(config.storage)
    if config.replay_originals:
        summary = replay_retained_reference_archives(
            storage=storage,
            start_date=config.start_date,
            end_date=config.end_date,
        )
        return 1 if summary.failed_archives else 0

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
