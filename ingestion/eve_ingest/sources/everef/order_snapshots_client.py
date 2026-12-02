from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

if TYPE_CHECKING:
    import re
    from datetime import date
    from pathlib import Path
    from types import TracebackType

logger = logging.getLogger(__name__)

DEFAULT_EVEREF_BASE_URL = "https://data.everef.net"
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ListedOrderSnapshot:
    source_date: date
    filename: str
    url: str


class EverefOrderSnapshotsClient:
    """Thread-safe HTTP client for listing and streaming Everef/Fuzzwork order-snapshot archives."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_EVEREF_BASE_URL,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        cleaned_base = base_url.strip().rstrip("/")
        if not cleaned_base.startswith(("http://", "https://")):
            raise ValueError(f"base_url must start with http:// or https://, got {base_url!r}")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than 0")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")

        self._base_url = cleaned_base
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._local = threading.local()
        self._sessions_lock = threading.Lock()
        self._sessions: list[requests.Session] = []

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is not None:
            return session
        session = requests.Session()
        retry = Retry(
            total=self._max_retries,
            connect=self._max_retries,
            read=self._max_retries,
            status=self._max_retries,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        self._local.session = session
        with self._sessions_lock:
            self._sessions.append(session)
        return session

    def close(self) -> None:
        with self._sessions_lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for session in sessions:
            session.close()

    def __enter__(self) -> EverefOrderSnapshotsClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def listing_url(self, url_prefix: str, source_date: date) -> str:
        prefix = url_prefix.strip("/")
        return f"{self._base_url}/{prefix}/{source_date.year}/{source_date.isoformat()}/"

    def list_day_snapshots(
        self,
        *,
        url_prefix: str,
        source_date: date,
        filename_pattern: re.Pattern[str],
    ) -> list[ListedOrderSnapshot]:
        url = self.listing_url(url_prefix, source_date)
        session = self._get_session()
        response = session.get(url, timeout=self._timeout_seconds)
        if response.status_code == 404:
            logger.info(
                "No snapshot listing found (404) source_date=%s prefix=%s url=%s",
                source_date.isoformat(),
                url_prefix,
                url,
            )
            return []
        response.raise_for_status()

        # Deduplicate while preserving deterministic chronological order
        filenames = sorted(set(filename_pattern.findall(response.text)))
        if not filenames:
            logger.warning(
                "No snapshots matched pattern source_date=%s prefix=%s url=%s",
                source_date.isoformat(),
                url_prefix,
                url,
            )
        return [
            ListedOrderSnapshot(
                source_date=source_date,
                filename=filename,
                url=f"{url}{filename}",
            )
            for filename in filenames
        ]

    def download_snapshot(self, url: str, dest_path: Path) -> int:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        session = self._get_session()
        total_bytes = 0
        with session.get(url, stream=True, timeout=self._timeout_seconds) as response:
            response.raise_for_status()
            with dest_path.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=_DOWNLOAD_CHUNK_BYTES):
                    if chunk:
                        handle.write(chunk)
                        total_bytes += len(chunk)
        return total_bytes
