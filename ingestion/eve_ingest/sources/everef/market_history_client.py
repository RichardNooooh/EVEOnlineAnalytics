from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

logger = logging.getLogger(__name__)

DEFAULT_EVEREF_BASE_URL = "https://data.everef.net"
_DOWNLOAD_CHUNK_BYTES = 1024 * 1024


class EverefMarketHistoryClient:
    """HTTP client for Everef market-history totals and daily CSV.bz2 archives."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_EVEREF_BASE_URL,
        timeout_seconds: float = 30.0,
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
        self._session = self._build_session()

    @property
    def base_url(self) -> str:
        return self._base_url

    def __enter__(self) -> EverefMarketHistoryClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._session.close()

    def totals_url(self) -> str:
        return f"{self._base_url}/market-history/totals.json"

    def archive_url(self, market_date: date) -> str:
        return f"{self._base_url}/market-history/{market_date.year}/market-history-{market_date.isoformat()}.csv.bz2"

    def fetch_totals(self) -> dict[str, int]:
        url = self.totals_url()
        logger.debug("Fetching Everef market history totals url=%s", url)
        with self._session.get(url, timeout=self._timeout_seconds) as response:
            response.raise_for_status()
            payload = response.json()

        if not isinstance(payload, dict):
            raise ValueError(f"Expected totals.json to be a JSON object, got {type(payload).__name__}")

        totals: dict[str, int] = {}
        for raw_key, raw_value in payload.items():
            if not isinstance(raw_key, str):
                raise ValueError(f"totals.json key must be a YYYY-MM-DD string, got {raw_key!r}")
            try:
                parsed_date = date.fromisoformat(raw_key)
            except ValueError as exc:
                raise ValueError(f"totals.json contains invalid ISO date key {raw_key!r}") from exc
            if parsed_date.isoformat() != raw_key:
                raise ValueError(f"totals.json date key must be canonical YYYY-MM-DD, got {raw_key!r}")
            if not isinstance(raw_value, int) or isinstance(raw_value, bool) or raw_value < 0:
                raise ValueError(f"totals.json count for {raw_key} must be a non-negative integer, got {raw_value!r}")
            totals[raw_key] = raw_value

        logger.info("Fetched Everef market history totals listed_dates=%d url=%s", len(totals), url)
        return totals

    def download_archive(self, market_date: date, dest_path: Path) -> int:
        url = self.archive_url(market_date)
        logger.debug("Downloading market history archive market_date=%s url=%s", market_date.isoformat(), url)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        total_bytes = 0
        try:
            with self._session.get(url, stream=True, timeout=self._timeout_seconds) as response:
                response.raise_for_status()
                with dest_path.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=_DOWNLOAD_CHUNK_BYTES):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        total_bytes += len(chunk)
        except Exception:
            if dest_path.exists():
                dest_path.unlink()
            raise
        logger.debug(
            "Downloaded market history archive market_date=%s bytes=%d dest=%s",
            market_date.isoformat(),
            total_bytes,
            dest_path,
        )
        return total_bytes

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
