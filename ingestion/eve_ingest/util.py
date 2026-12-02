import os
from collections.abc import Iterable
from datetime import date, timedelta

DEFAULT_DATA_ROOT = "/opt/eve-market/data"


def parse_iso_date(value: str, *, field_name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date") from exc


def file_size(path: str) -> int | None:
    """Return file size in bytes, or None if the file is inaccessible."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def iter_dates(start: date, end: date) -> Iterable[date]:
    """Yield each date in ``[start, end]`` inclusive."""
    for n in range((end - start).days + 1):
        yield start + timedelta(n)
