from __future__ import annotations

from pathlib import Path

import pytest


@pytest.mark.parametrize("forbidden", ["raw_source_objects", "ducklake", "raw_files_ledger"])
def test_static_contract_rejects_retired_legacy_references(forbidden: str) -> None:
    ingestion_root = Path(__file__).resolve().parents[1] / "eve_ingest"
    offenders = sorted(
        str(path.relative_to(ingestion_root.parent))
        for path in ingestion_root.rglob("*.py")
        if forbidden in path.read_text(encoding="utf-8").lower()
    )

    assert offenders == []
