from __future__ import annotations

import hashlib
import logging
import re
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from eve_ingest.sources.everef.market_history_client import DEFAULT_EVEREF_BASE_URL

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

logger = logging.getLogger(__name__)

DEFAULT_REFERENCE_HISTORY_START_DATE = date(2023, 4, 29)
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024
_YEAR_DIR_RE = re.compile(r"^\d{4}$")
_REFERENCE_ARCHIVE_FILENAME_RE = re.compile(r"^reference-data-(\d{4}-\d{2}-\d{2})\.tar\.xz$")


@dataclass(frozen=True)
class DatedReferenceArchive:
    archive_date: date
    filename: str
    url: str
    etag: str | None
    size: int | None
    last_modified: str | None


@dataclass(frozen=True)
class DownloadedReferenceArchive:
    sha256: str
    bytes_downloaded: int
    fetched_at: datetime


class EverefReferenceClient:
    """HTTP client for Everef dated reference-data JSON indexes and .tar.xz archives."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_EVEREF_BASE_URL,
        timeout_seconds: float = 60.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        backoff_jitter: float = 0.25,
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError(f"base_url must start with http:// or https://, got {base_url!r}")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")

        self._base_url = cleaned
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._backoff_factor = backoff_factor
        self._backoff_jitter = backoff_jitter
        self._local = threading.local()
        self._sessions_lock = threading.Lock()
        self._sessions: list[requests.Session] = []

    @property
    def base_url(self) -> str:
        return self._base_url

    def __enter__(self) -> EverefReferenceClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        with self._sessions_lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for session in sessions:
            session.close()
        self._local = threading.local()

    def history_index_url(self) -> str:
        return f"{self._base_url}/reference-data/history/index.json"

    def year_index_url(self, year: int) -> str:
        return f"{self._base_url}/reference-data/history/{year}/index.json"

    def archive_url(self, year: int, filename: str) -> str:
        return f"{self._base_url}/reference-data/history/{year}/{filename}"

    def list_available_years(self) -> list[int]:
        url = self.history_index_url()
        payload = self._fetch_json_object(url, label="history index")
        directories = payload.get("directories")
        if not isinstance(directories, list):
            raise ValueError(f"Expected 'directories' list in {url}, got {type(directories).__name__}")

        years: set[int] = set()
        for item in directories:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name")
            if not isinstance(raw_name, str):
                continue
            name = raw_name.strip().strip("/")
            if _YEAR_DIR_RE.fullmatch(name):
                years.add(int(name))

        sorted_years = sorted(years)
        logger.debug("Discovered Everef reference-data years=%s url=%s", sorted_years, url)
        return sorted_years

    def list_dated_archives(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> list[DatedReferenceArchive]:
        if start_date is not None and end_date is not None and start_date > end_date:
            raise ValueError("start_date must be on or before end_date")

        years = self.list_available_years()
        selected_years = [
            year
            for year in years
            if (start_date is None or year >= start_date.year) and (end_date is None or year <= end_date.year)
        ]

        entries: list[DatedReferenceArchive] = []
        seen_dates: set[date] = set()
        for year in selected_years:
            for entry in self._list_year_archives(year):
                if start_date is not None and entry.archive_date < start_date:
                    continue
                if end_date is not None and entry.archive_date > end_date:
                    continue
                if entry.archive_date in seen_dates:
                    raise ValueError(f"Duplicate dated reference archive entry for {entry.archive_date.isoformat()}")
                seen_dates.add(entry.archive_date)
                entries.append(entry)

        entries.sort(key=lambda item: item.archive_date)
        logger.info(
            "Listed Everef dated reference archives count=%d start_date=%s end_date=%s",
            len(entries),
            start_date.isoformat() if start_date else None,
            end_date.isoformat() if end_date else None,
        )
        return entries

    def get_latest_dated_archive(self) -> DatedReferenceArchive:
        years = self.list_available_years()
        if not years:
            raise ValueError("Everef reference-data history index contains no year directories")

        for year in reversed(years):
            entries = self._list_year_archives(year)
            if entries:
                latest = entries[-1]
                logger.info(
                    "Resolved latest dated Everef reference archive archive_date=%s filename=%s etag=%s",
                    latest.archive_date.isoformat(),
                    latest.filename,
                    latest.etag,
                )
                return latest

        raise ValueError("Everef reference-data history index contains no dated archives")

    def download_archive(self, entry: DatedReferenceArchive, dest_path: Path) -> DownloadedReferenceArchive:
        logger.debug(
            "Downloading Everef reference archive archive_date=%s url=%s",
            entry.archive_date.isoformat(),
            entry.url,
        )
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        total_bytes = 0
        session = self._get_session()
        try:
            with session.get(entry.url, stream=True, timeout=self._timeout_seconds) as response:
                response.raise_for_status()
                with dest_path.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=_DOWNLOAD_CHUNK_BYTES):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        digest.update(chunk)
                        total_bytes += len(chunk)
        except Exception:
            if dest_path.exists():
                dest_path.unlink()
            raise

        fetched_at = datetime.now(UTC)
        sha256 = digest.hexdigest()
        logger.debug(
            "Downloaded Everef reference archive archive_date=%s bytes=%d sha256=%s dest=%s",
            entry.archive_date.isoformat(),
            total_bytes,
            sha256,
            dest_path,
        )
        return DownloadedReferenceArchive(
            sha256=sha256,
            bytes_downloaded=total_bytes,
            fetched_at=fetched_at,
        )

    def _list_year_archives(self, year: int) -> list[DatedReferenceArchive]:
        url = self.year_index_url(year)
        payload = self._fetch_json_object(url, label=f"year {year} index")
        files = payload.get("files")
        if not isinstance(files, list):
            raise ValueError(f"Expected 'files' list in {url}, got {type(files).__name__}")

        entries: list[DatedReferenceArchive] = []
        seen_dates: set[date] = set()
        for item in files:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name")
            if not isinstance(raw_name, str):
                continue
            filename = raw_name.strip()
            match = _REFERENCE_ARCHIVE_FILENAME_RE.fullmatch(filename)
            if match is None:
                continue

            date_str = match.group(1)
            try:
                archive_date = date.fromisoformat(date_str)
            except ValueError as exc:
                raise ValueError(f"Invalid archive date in filename {filename!r} from {url}") from exc
            if archive_date.isoformat() != date_str:
                raise ValueError(f"Non-canonical archive date in filename {filename!r} from {url}")
            if archive_date in seen_dates:
                raise ValueError(f"Duplicate reference archive date {date_str} in {url}")
            seen_dates.add(archive_date)

            raw_etag = item.get("etag")
            etag = raw_etag.strip().strip('"') or None if isinstance(raw_etag, str) else None

            raw_size = item.get("size")
            if raw_size is None:
                size: int | None = None
            elif isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size >= 0:
                size = raw_size
            else:
                raise ValueError(f"Invalid file size for {filename!r} in {url}: {raw_size!r}")

            raw_last_modified = item.get("last_modified")
            last_modified = raw_last_modified.strip() or None if isinstance(raw_last_modified, str) else None

            entries.append(
                DatedReferenceArchive(
                    archive_date=archive_date,
                    filename=filename,
                    url=self.archive_url(year, filename),
                    etag=etag,
                    size=size,
                    last_modified=last_modified,
                )
            )

        entries.sort(key=lambda entry: entry.archive_date)
        return entries

    def _fetch_json_object(self, url: str, *, label: str) -> dict[str, Any]:
        logger.debug("Fetching Everef reference-data %s url=%s", label, url)
        session = self._get_session()
        with session.get(url, timeout=self._timeout_seconds) as response:
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"Expected {label} at {url} to be a JSON object, got {type(payload).__name__}")
        return payload

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._build_session()
            self._local.session = session
            with self._sessions_lock:
                self._sessions.append(session)
        return session

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=self._max_retries,
            read=self._max_retries,
            connect=self._max_retries,
            backoff_factor=self._backoff_factor,
            backoff_jitter=self._backoff_jitter,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session
