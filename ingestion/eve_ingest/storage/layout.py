from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date

MARKET_HISTORY_ACCEPTED_COUNTS_KEY = "state/everef/market-history/accepted-counts.json"
REFERENCE_ARCHIVES_INDEX_KEY = "state/everef/reference-data/archives.json"

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def market_history_original_key(market_date: date) -> str:
    return f"originals/everef/market-history/{market_date.isoformat()}.csv.bz2"


def market_history_typed_key(market_date: date) -> str:
    return f"typed/everef/market-history/{market_date.isoformat()}.parquet"


def reference_original_key(extract_hash: str) -> str:
    if not isinstance(extract_hash, str) or _SHA256_HEX_RE.fullmatch(extract_hash) is None:
        raise ValueError(f"extract_hash must be a lowercase 64-character SHA-256 hex digest, got {extract_hash!r}")
    return f"originals/everef/reference-data/{extract_hash}.tar.xz"
