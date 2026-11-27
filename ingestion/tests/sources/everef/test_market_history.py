from __future__ import annotations

import bz2
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import duckdb
import pytest
from botocore.exceptions import EndpointConnectionError
from eve_ingest.cli.config import EverefMarketHistoryCliConfig, StorageCliConfig
from eve_ingest.sources.everef.market_history import (
    backfill_market_history,
    load_accepted_counts,
    run_pipeline,
)
from eve_ingest.sources.everef.market_history_client import EverefMarketHistoryClient
from eve_ingest.sources.everef.market_history_validation import (
    MARKET_HISTORY_COLUMNS,
    MarketHistoryValidationError,
    parse_and_validate_market_history_archive,
)
from eve_ingest.storage import (
    MARKET_HISTORY_ACCEPTED_COUNTS_KEY,
    LocalFilesystemStorage,
    market_history_original_key,
    market_history_typed_key,
)

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType


class _EverefFixtureServer:
    """In-process HTTP server serving controlled Everef market-history fixtures."""

    def __init__(self, *, totals: dict[str, int], archives: dict[str, bytes]) -> None:
        self.totals = totals
        self.archives = archives
        self.requested_paths: list[str] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> _EverefFixtureServer:
        fixture = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                fixture.requested_paths.append(self.path)
                if self.path == "/market-history/totals.json":
                    body = json.dumps(fixture.totals).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path in fixture.archives:
                    body = fixture.archives[self.path]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-bzip2")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _bz2_csv(rows: list[str], *, header: str | None = None) -> bytes:
    header_line = header or "average,date,highest,lowest,order_count,volume,http_last_modified,region_id,type_id"
    content = "\n".join([header_line, *rows]) + "\n"
    return bz2.compress(content.encode("utf-8"))


class TestValidation:
    def test_valid_archive_drops_http_last_modified_and_enforces_schema(self, tmp_path: Path) -> None:
        archive = tmp_path / "market-history-2026-01-01.csv.bz2"
        archive.write_bytes(
            _bz2_csv(
                [
                    "10.5,2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34",
                    "25.0,2026-01-01,26.0,24.0,5,200,2026-01-02T11:01:55Z,10000043,34",
                ]
            )
        )

        table = parse_and_validate_market_history_archive(archive, expected_date=date(2026, 1, 1))

        assert tuple(table.column_names) == MARKET_HISTORY_COLUMNS
        assert "http_last_modified" not in table.column_names
        assert table.num_rows == 2

    def test_rejects_mismatched_row_date(self, tmp_path: Path) -> None:
        archive = tmp_path / "market-history-2026-01-01.csv.bz2"
        archive.write_bytes(
            _bz2_csv(
                [
                    "10.5,2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34",
                    "25.0,2026-01-02,26.0,24.0,5,200,2026-01-02T11:01:55Z,10000043,34",
                ]
            )
        )

        with pytest.raises(MarketHistoryValidationError, match="does not match filename date"):
            parse_and_validate_market_history_archive(archive, expected_date=date(2026, 1, 1))

    @pytest.mark.parametrize(
        ("row", "expected_col"),
        [
            ("10.5,2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,,34", "region_id"),
            ("10.5,2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,", "type_id"),
            ("10.5,,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34", "date"),
            (",2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34", "average"),
        ],
    )
    def test_rejects_null_keys_and_required_fields(self, tmp_path: Path, row: str, expected_col: str) -> None:
        archive = tmp_path / "market-history-2026-01-01.csv.bz2"
        archive.write_bytes(_bz2_csv([row]))

        with pytest.raises(MarketHistoryValidationError, match=expected_col):
            parse_and_validate_market_history_archive(archive, expected_date=date(2026, 1, 1))

    def test_rejects_duplicate_region_type_keys(self, tmp_path: Path) -> None:
        archive = tmp_path / "market-history-2026-01-01.csv.bz2"
        archive.write_bytes(
            _bz2_csv(
                [
                    "10.5,2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34",
                    "11.0,2026-01-01,12.5,10.0,15,1100,2026-01-02T11:01:55Z,10000002,34",
                ]
            )
        )

        with pytest.raises(MarketHistoryValidationError, match=r"duplicate \(region_id, type_id\)"):
            parse_and_validate_market_history_archive(archive, expected_date=date(2026, 1, 1))

    @pytest.mark.parametrize("bad_price", ["inf", "-inf", "NaN"])
    def test_rejects_non_finite_prices(self, tmp_path: Path, bad_price: str) -> None:
        archive = tmp_path / "market-history-2026-01-01.csv.bz2"
        archive.write_bytes(_bz2_csv([f"{bad_price},2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34"]))

        with pytest.raises(MarketHistoryValidationError):
            parse_and_validate_market_history_archive(archive, expected_date=date(2026, 1, 1))

    def test_rejects_missing_required_column(self, tmp_path: Path) -> None:
        archive = tmp_path / "market-history-2026-01-01.csv.bz2"
        archive.write_bytes(
            _bz2_csv(
                ["10.5,2026-01-01,12.0,9.5,14,10000002,34"],
                header="average,date,highest,lowest,order_count,region_id,type_id",
            )
        )

        with pytest.raises(MarketHistoryValidationError):
            parse_and_validate_market_history_archive(archive, expected_date=date(2026, 1, 1))


class TestBackfillMarketHistory:
    def test_multi_date_backfill_skips_unlisted_and_readable_by_duckdb(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        for env_var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
            monkeypatch.delenv(env_var, raising=False)
        monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "no-creds"))

        day1_bytes = _bz2_csv(
            [
                "4.25,2026-01-01,4.50,4.00,12,5000,2026-01-02T01:00:00Z,10000002,34",
                "4.30,2026-01-01,4.60,4.10,8,2000,2026-01-02T01:00:00Z,10000043,34",
                "120.5,2026-01-01,125.0,118.0,3,50,2026-01-02T01:00:00Z,10000032,35",
            ]
        )
        day3_bytes = _bz2_csv(
            [
                "4.40,2026-01-03,4.70,4.20,15,6100,2026-01-04T01:00:00Z,10000002,34",
                "9.99,2026-01-03,10.50,9.50,4,400,2026-01-04T01:00:00Z,10000043,36",
            ]
        )

        # Intentionally advertise a different total for 2026-01-01 (999) to verify
        # accepted counts come from validated data, not totals.json.
        totals = {"2026-01-01": 999, "2026-01-03": 2}
        archives = {
            "/market-history/2026/market-history-2026-01-01.csv.bz2": day1_bytes,
            "/market-history/2026/market-history-2026-01-03.csv.bz2": day3_bytes,
        }

        data_root = tmp_path / "empty-data-root"
        with _EverefFixtureServer(totals=totals, archives=archives) as server:
            config = EverefMarketHistoryCliConfig(
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 3),
                storage=StorageCliConfig(local=True, data_root=str(data_root)),
                everef_base_url=server.base_url,
            )
            exit_code = run_pipeline(config)
            assert exit_code == 0
            assert "/market-history/2026/market-history-2026-01-02.csv.bz2" not in server.requested_paths

            # Re-running the same range skips already-accepted dates without downloading again.
            server.requested_paths.clear()
            assert run_pipeline(config) == 0
            assert server.requested_paths == ["/market-history/totals.json"]

        storage = LocalFilesystemStorage(data_root)
        assert storage.read_bytes(market_history_original_key(date(2026, 1, 1))) == day1_bytes
        assert storage.read_bytes(market_history_original_key(date(2026, 1, 3))) == day3_bytes
        assert not storage.exists(market_history_original_key(date(2026, 1, 2)))
        assert storage.exists(market_history_typed_key(date(2026, 1, 1)))
        assert storage.exists(market_history_typed_key(date(2026, 1, 3)))
        assert not storage.exists(market_history_typed_key(date(2026, 1, 2)))
        assert load_accepted_counts(storage) == {"2026-01-01": 3, "2026-01-03": 2}

        # Verify standalone DuckDB reads exact dates, keys, types, and market values.
        con = duckdb.connect(":memory:")
        try:
            glob_path = str(data_root / "typed/everef/market-history/*.parquet")
            schema_rows = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{glob_path}')").fetchall()
            assert [(r[0], r[1]) for r in schema_rows] == [
                ("date", "DATE"),
                ("region_id", "BIGINT"),
                ("type_id", "BIGINT"),
                ("average", "DOUBLE"),
                ("highest", "DOUBLE"),
                ("lowest", "DOUBLE"),
                ("order_count", "BIGINT"),
                ("volume", "BIGINT"),
            ]
            rows = con.execute(
                f"""
                SELECT date, region_id, type_id, average, highest, lowest, order_count, volume
                FROM read_parquet('{glob_path}')
                ORDER BY date, region_id, type_id
                """
            ).fetchall()
        finally:
            con.close()

        assert rows == [
            (date(2026, 1, 1), 10000002, 34, 4.25, 4.5, 4.0, 12, 5000),
            (date(2026, 1, 1), 10000032, 35, 120.5, 125.0, 118.0, 3, 50),
            (date(2026, 1, 1), 10000043, 34, 4.3, 4.6, 4.1, 8, 2000),
            (date(2026, 1, 3), 10000002, 34, 4.4, 4.7, 4.2, 15, 6100),
            (date(2026, 1, 3), 10000043, 36, 9.99, 10.5, 9.5, 4, 400),
        ]

    def test_invalid_archive_leaves_storage_and_counts_unchanged(self, tmp_path: Path) -> None:
        bad_day_bytes = _bz2_csv(
            [
                "4.25,2026-01-99,4.50,4.00,12,5000,2026-01-02T01:00:00Z,10000002,34",
            ]
        )
        good_day_bytes = _bz2_csv(
            [
                "4.40,2026-01-02,4.70,4.20,15,6100,2026-01-03T01:00:00Z,10000002,34",
            ]
        )
        totals = {"2026-01-01": 1, "2026-01-02": 1}
        archives = {
            "/market-history/2026/market-history-2026-01-01.csv.bz2": bad_day_bytes,
            "/market-history/2026/market-history-2026-01-02.csv.bz2": good_day_bytes,
        }

        storage = LocalFilesystemStorage(tmp_path / "data")
        with (
            _EverefFixtureServer(totals=totals, archives=archives) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = backfill_market_history(
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 2),
                storage=storage,
                client=client,
            )

        assert "2026-01-01" in summary.failed_dates
        assert summary.published_dates == {"2026-01-02": 1}
        assert not storage.exists(market_history_original_key(date(2026, 1, 1)))
        assert not storage.exists(market_history_typed_key(date(2026, 1, 1)))
        assert storage.exists(market_history_original_key(date(2026, 1, 2)))
        assert storage.exists(market_history_typed_key(date(2026, 1, 2)))
        assert load_accepted_counts(storage) == {"2026-01-02": 1}

    def test_accepted_counts_do_not_advance_when_parquet_publish_fails(self, tmp_path: Path) -> None:
        day1_bytes = _bz2_csv(["4.25,2026-01-01,4.50,4.00,12,5000,2026-01-02T01:00:00Z,10000002,34"])

        class _FailingParquetStorage(LocalFilesystemStorage):
            def write_file(self, key: str, src_path: Path) -> None:
                if key.endswith(".parquet"):
                    raise OSError("simulated parquet upload failure")
                super().write_file(key, src_path)

        storage = _FailingParquetStorage(tmp_path / "data")
        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 1},
                archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": day1_bytes},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = backfill_market_history(
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 1),
                storage=storage,
                client=client,
            )

        assert "2026-01-01" in summary.failed_dates
        assert summary.published_dates == {}
        assert not storage.exists(MARKET_HISTORY_ACCEPTED_COUNTS_KEY)
        assert load_accepted_counts(storage) == {}

    def test_s3_failure_never_falls_back_to_local_disk(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        local_root = tmp_path / "must-stay-empty"
        monkeypatch.setenv("EVE_MARKET_DATA_ROOT", str(local_root))
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-key")
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret")
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

        config = EverefMarketHistoryCliConfig(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 1),
            storage=StorageCliConfig(
                local=False,
                s3_bucket="eve-market-test",
                s3_endpoint_url="http://127.0.0.1:1",
                s3_region="us-east-1",
            ),
            everef_base_url="http://127.0.0.1:1",
            http_timeout_seconds=1.0,
            http_max_retries=0,
        )

        with pytest.raises(EndpointConnectionError):
            run_pipeline(config)

        assert not local_root.exists()
