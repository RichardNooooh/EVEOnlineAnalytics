from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date

MARKET_HISTORY_ACCEPTED_COUNTS_KEY = "state/everef/market-history/accepted-counts.json"


def market_history_original_key(market_date: date) -> str:
    return f"originals/everef/market-history/{market_date.isoformat()}.csv.bz2"


def market_history_typed_key(market_date: date) -> str:
    return f"typed/everef/market-history/{market_date.isoformat()}.parquet"
