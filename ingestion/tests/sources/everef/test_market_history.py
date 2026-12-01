from __future__ import annotations

import bz2
import json
import logging
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import duckdb
import pytest
from botocore.exceptions import EndpointConnectionError
from eve_ingest.cli.config import EverefMarketHistoryCliConfig, StorageCliConfig
from eve_ingest.sources.everef.market_history import (
    MARKET_HISTORY_MIN_DATE,
    backfill_market_history,
    load_accepted_counts,
    run_pipeline,
    save_accepted_counts,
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
        self.totals = dict(totals)
        self.archives = dict(archives)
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


def _make_rows(market_date: date, count: int, *, start_type_id: int = 34) -> list[str]:
    date_str = market_date.isoformat()
    return [
        f"{10.0 + idx}, {date_str}, {11.0 + idx}, {9.0 + idx}, {idx + 1}, {100 * (idx + 1)}, "
        f"2026-01-10T01:00:00Z, 10000002, {start_type_id + idx}".replace(", ", ",")
        for idx in range(count)
    ]


def _query_duckdb_rows(data_root: Path) -> list[tuple[date, int, int]]:
    con = duckdb.connect(":memory:")
    try:
        glob_path = str(data_root / "typed/everef/market-history/*.parquet")
        return con.execute(
            f"""
            SELECT date, region_id, type_id
            FROM read_parquet('{glob_path}')
            ORDER BY date, region_id, type_id
            """
        ).fetchall()
    finally:
        con.close()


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

        totals = {"2026-01-01": 3, "2026-01-03": 2}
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

            # Re-running the same range skips unchanged accepted dates without downloading again.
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

    def test_unbounded_full_refresh_checks_from_min_date_skips_unchanged_and_warns_lower_totals(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        assert MARKET_HISTORY_MIN_DATE.isoformat() == "2022-06-01"

        pre_min_bytes = _bz2_csv(_make_rows(date(2022, 5, 31), 1))
        min_date_bytes = _bz2_csv(_make_rows(date(2022, 6, 1), 2))
        unchanged_bytes = _bz2_csv(_make_rows(date(2026, 1, 1), 3))
        higher_accepted_bytes = _bz2_csv(_make_rows(date(2026, 1, 2), 4))
        growing_v1_bytes = _bz2_csv(_make_rows(date(2026, 1, 3), 1))
        growing_v2_bytes = _bz2_csv(_make_rows(date(2026, 1, 3), 2))
        recent_bytes = _bz2_csv(_make_rows(date(2026, 11, 27), 1))

        data_root = tmp_path / "full-refresh-root"
        storage = LocalFilesystemStorage(data_root)

        # Seed initial accepted dates via bounded backfill: 2026-01-01 (3), 2026-01-02 (4), 2026-01-03 (1).
        initial_totals = {"2026-01-01": 3, "2026-01-02": 4, "2026-01-03": 1}
        initial_archives = {
            "/market-history/2026/market-history-2026-01-01.csv.bz2": unchanged_bytes,
            "/market-history/2026/market-history-2026-01-02.csv.bz2": higher_accepted_bytes,
            "/market-history/2026/market-history-2026-01-03.csv.bz2": growing_v1_bytes,
        }
        with (
            _EverefFixtureServer(totals=initial_totals, archives=initial_archives) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            seed_summary = backfill_market_history(
                start_date=date(2026, 1, 1),
                end_date=date(2026, 1, 3),
                storage=storage,
                client=client,
            )
            assert seed_summary.published_dates == {"2026-01-01": 3, "2026-01-02": 4, "2026-01-03": 1}

        # Now run unbounded full refresh:
        # - 2022-05-31 (< min date): ignored completely
        # - 2022-06-01 (== min date, missing): downloaded & published
        # - 2026-01-01 (totals 3 == accepted 3): skipped without download
        # - 2026-01-02 (totals 2 < accepted 4): WARNING + skipped without download
        # - 2026-01-03 (totals 2 > accepted 1): downloaded & updated to 2
        # - 2026-11-27 (recent date, no settling cutoff): downloaded & published
        refresh_totals = {
            "2022-05-31": 1,
            "2022-06-01": 2,
            "2026-01-01": 3,
            "2026-01-02": 2,
            "2026-01-03": 2,
            "2026-11-27": 1,
        }
        refresh_archives = {
            "/market-history/2022/market-history-2022-05-31.csv.bz2": pre_min_bytes,
            "/market-history/2022/market-history-2022-06-01.csv.bz2": min_date_bytes,
            "/market-history/2026/market-history-2026-01-01.csv.bz2": unchanged_bytes,
            "/market-history/2026/market-history-2026-01-02.csv.bz2": higher_accepted_bytes,
            "/market-history/2026/market-history-2026-01-03.csv.bz2": growing_v2_bytes,
            "/market-history/2026/market-history-2026-11-27.csv.bz2": recent_bytes,
        }

        with (
            _EverefFixtureServer(totals=refresh_totals, archives=refresh_archives) as server,
            caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"),
        ):
            config = EverefMarketHistoryCliConfig(
                storage=StorageCliConfig(local=True, data_root=str(data_root)),
                everef_base_url=server.base_url,
                http_max_retries=0,
            )
            assert run_pipeline(config) == 0
            assert server.requested_paths == [
                "/market-history/totals.json",
                "/market-history/2022/market-history-2022-06-01.csv.bz2",
                "/market-history/2026/market-history-2026-01-03.csv.bz2",
                "/market-history/2026/market-history-2026-11-27.csv.bz2",
            ]

            # A second unbounded refresh triggers zero archive downloads.
            server.requested_paths.clear()
            assert run_pipeline(config) == 0
            assert server.requested_paths == ["/market-history/totals.json"]

        assert any(
            record.levelno == logging.WARNING and "2026-01-02" in record.getMessage() for record in caplog.records
        )
        assert not storage.exists(market_history_original_key(date(2022, 5, 31)))
        assert not storage.exists(market_history_typed_key(date(2022, 5, 31)))
        assert load_accepted_counts(storage) == {
            "2022-06-01": 2,
            "2026-01-01": 3,
            "2026-01-02": 4,
            "2026-01-03": 2,
            "2026-11-27": 1,
        }
        assert _query_duckdb_rows(data_root) == [
            (date(2022, 6, 1), 10000002, 34),
            (date(2022, 6, 1), 10000002, 35),
            (date(2026, 1, 1), 10000002, 34),
            (date(2026, 1, 1), 10000002, 35),
            (date(2026, 1, 1), 10000002, 36),
            (date(2026, 1, 2), 10000002, 34),
            (date(2026, 1, 2), 10000002, 35),
            (date(2026, 1, 2), 10000002, 36),
            (date(2026, 1, 2), 10000002, 37),
            (date(2026, 1, 3), 10000002, 34),
            (date(2026, 1, 3), 10000002, 35),
            (date(2026, 11, 27), 10000002, 34),
        ]

    def test_bounded_backfill_ignores_outside_dates_and_validates_partial_bounds(self, tmp_path: Path) -> None:
        storage = LocalFilesystemStorage(tmp_path / "bounded")
        totals = {"2026-01-01": 2, "2026-01-02": 2, "2026-01-04": 2, "2026-01-05": 2}
        archives = {
            "/market-history/2026/market-history-2026-01-01.csv.bz2": _bz2_csv(_make_rows(date(2026, 1, 1), 2)),
            "/market-history/2026/market-history-2026-01-02.csv.bz2": _bz2_csv(_make_rows(date(2026, 1, 2), 2)),
            "/market-history/2026/market-history-2026-01-04.csv.bz2": _bz2_csv(_make_rows(date(2026, 1, 4), 2)),
            "/market-history/2026/market-history-2026-01-05.csv.bz2": _bz2_csv(_make_rows(date(2026, 1, 5), 2)),
        }

        with (
            _EverefFixtureServer(totals=totals, archives=archives) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = backfill_market_history(
                start_date=date(2026, 1, 2),
                end_date=date(2026, 1, 4),
                storage=storage,
                client=client,
            )
            assert summary.requested_dates == 3
            assert summary.listed_dates == ["2026-01-02", "2026-01-04"]
            assert summary.unlisted_dates == ["2026-01-03"]
            assert summary.published_dates == {"2026-01-02": 2, "2026-01-04": 2}
            assert server.requested_paths == [
                "/market-history/totals.json",
                "/market-history/2026/market-history-2026-01-02.csv.bz2",
                "/market-history/2026/market-history-2026-01-04.csv.bz2",
            ]

            open_ended = backfill_market_history(
                start_date=date(2026, 1, 2),
                end_date=None,
                storage=storage,
                client=client,
            )
            assert open_ended.listed_dates == ["2026-01-02", "2026-01-04", "2026-01-05"]
            assert open_ended.published_dates == {"2026-01-05": 2}

            with pytest.raises(ValueError, match="end_date requires start_date"):
                backfill_market_history(start_date=None, end_date=date(2026, 1, 4), storage=storage, client=client)

            with pytest.raises(ValueError, match="start_date must be on or before end_date"):
                backfill_market_history(
                    start_date=date(2026, 1, 4),
                    end_date=date(2026, 1, 2),
                    storage=storage,
                    client=client,
                )

    def test_partial_growth_and_same_count_recheck(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        data_root = tmp_path / "partial-growth"
        storage = LocalFilesystemStorage(data_root)
        day1_2 = _bz2_csv(_make_rows(date(2026, 1, 1), 2))
        day1_4 = _bz2_csv(_make_rows(date(2026, 1, 1), 4))
        day1_5 = _bz2_csv(_make_rows(date(2026, 1, 1), 5))
        day2_1 = _bz2_csv(_make_rows(date(2026, 1, 2), 1))

        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 2, "2026-01-02": 1},
                archives={
                    "/market-history/2026/market-history-2026-01-01.csv.bz2": day1_2,
                    "/market-history/2026/market-history-2026-01-02.csv.bz2": day2_1,
                },
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            # Initial publish: day1=2, day2=1.
            s1 = backfill_market_history(storage=storage, client=client)
            assert s1.published_dates == {"2026-01-01": 2, "2026-01-02": 1}

            # Partial growth: totals advertises 5, archive has 4 rows.
            server.totals["2026-01-01"] = 5
            server.archives["/market-history/2026/market-history-2026-01-01.csv.bz2"] = day1_4
            server.requested_paths.clear()
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"):
                s2 = backfill_market_history(storage=storage, client=client)

            assert s2.failed_dates == {}
            assert s2.published_dates == {"2026-01-01": 4}
            assert server.requested_paths == [
                "/market-history/totals.json",
                "/market-history/2026/market-history-2026-01-01.csv.bz2",
            ]
            assert load_accepted_counts(storage) == {"2026-01-01": 4, "2026-01-02": 1}
            assert any(
                record.levelno == logging.WARNING and "advertised_rows=5" in record.getMessage()
                for record in caplog.records
            )

            # Same-count recheck: totals still 5, archive still 4 -> warning, files untouched, exit 0.
            original_before = storage.read_bytes(market_history_original_key(date(2026, 1, 1)))
            parquet_before = storage.read_bytes(market_history_typed_key(date(2026, 1, 1)))
            server.requested_paths.clear()
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"):
                s3 = backfill_market_history(storage=storage, client=client)

            assert s3.failed_dates == {}
            assert s3.published_dates == {}
            assert s3.unchanged_recheck_dates == ["2026-01-01"]
            assert server.requested_paths == [
                "/market-history/totals.json",
                "/market-history/2026/market-history-2026-01-01.csv.bz2",
            ]
            assert storage.read_bytes(market_history_original_key(date(2026, 1, 1))) == original_before
            assert storage.read_bytes(market_history_typed_key(date(2026, 1, 1))) == parquet_before
            assert load_accepted_counts(storage) == {"2026-01-01": 4, "2026-01-02": 1}
            assert any(
                record.levelno == logging.WARNING and "did not grow on recheck" in record.getMessage()
                for record in caplog.records
            )

            # Complete growth to 5 rows, then confirm next run downloads nothing.
            server.archives["/market-history/2026/market-history-2026-01-01.csv.bz2"] = day1_5
            s4 = backfill_market_history(storage=storage, client=client)
            assert s4.published_dates == {"2026-01-01": 5}
            assert load_accepted_counts(storage) == {"2026-01-01": 5, "2026-01-02": 1}

            server.requested_paths.clear()
            s5 = backfill_market_history(storage=storage, client=client)
            assert s5.published_dates == {}
            assert s5.failed_dates == {}
            assert server.requested_paths == ["/market-history/totals.json"]

        # Neighbor 2026-01-02 remains completely unchanged alongside updated 2026-01-01.
        assert _query_duckdb_rows(data_root) == [
            (date(2026, 1, 1), 10000002, 34),
            (date(2026, 1, 1), 10000002, 35),
            (date(2026, 1, 1), 10000002, 36),
            (date(2026, 1, 1), 10000002, 37),
            (date(2026, 1, 1), 10000002, 38),
            (date(2026, 1, 2), 10000002, 34),
        ]

    def test_smaller_replacement_attempt_emits_error_fails_and_preserves_files(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        data_root = tmp_path / "shrink-guard"
        storage = LocalFilesystemStorage(data_root)
        day1_4 = _bz2_csv(_make_rows(date(2026, 1, 1), 4))
        day1_3 = _bz2_csv(_make_rows(date(2026, 1, 1), 3))
        day2_1 = _bz2_csv(_make_rows(date(2026, 1, 2), 1))

        with _EverefFixtureServer(
            totals={"2026-01-01": 4, "2026-01-02": 1},
            archives={
                "/market-history/2026/market-history-2026-01-01.csv.bz2": day1_4,
                "/market-history/2026/market-history-2026-01-02.csv.bz2": day2_1,
            },
        ) as server:
            config = EverefMarketHistoryCliConfig(
                storage=StorageCliConfig(local=True, data_root=str(data_root)),
                everef_base_url=server.base_url,
                http_max_retries=0,
            )
            assert run_pipeline(config) == 0

            original_before = storage.read_bytes(market_history_original_key(date(2026, 1, 1)))
            parquet_before = storage.read_bytes(market_history_typed_key(date(2026, 1, 1)))

            # Advertise growth to 6, but serve a smaller 3-row archive.
            server.totals["2026-01-01"] = 6
            server.archives["/market-history/2026/market-history-2026-01-01.csv.bz2"] = day1_3

            caplog.clear()
            with caplog.at_level(logging.ERROR, logger="eve_ingest.sources.everef.market_history"):
                exit_code = run_pipeline(config)

            assert exit_code == 1
            assert any(
                record.levelno == logging.ERROR and "Rejecting smaller market history archive" in record.getMessage()
                for record in caplog.records
            )

        assert storage.read_bytes(market_history_original_key(date(2026, 1, 1))) == original_before
        assert storage.read_bytes(market_history_typed_key(date(2026, 1, 1))) == parquet_before
        assert load_accepted_counts(storage) == {"2026-01-01": 4, "2026-01-02": 1}
        assert len([row for row in _query_duckdb_rows(data_root) if row[0] == date(2026, 1, 1)]) == 4

    def test_interrupted_index_advance_converges_and_protects_published_parquet_floor(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        data_root = tmp_path / "interrupted-index"
        day1_5 = _bz2_csv(_make_rows(date(2026, 1, 1), 5))
        day1_3 = _bz2_csv(_make_rows(date(2026, 1, 1), 3))
        day1_6 = _bz2_csv(_make_rows(date(2026, 1, 1), 6))

        class _FailIndexWriteStorage(LocalFilesystemStorage):
            def write_bytes(self, key: str, data: bytes) -> None:
                if key == MARKET_HISTORY_ACCEPTED_COUNTS_KEY:
                    raise OSError("simulated index write interruption")
                super().write_bytes(key, data)

        # Simulate interrupted first publication: original + 5-row Parquet written, index fails.
        failing_storage = _FailIndexWriteStorage(data_root)
        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 5},
                archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": day1_5},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            failed_summary = backfill_market_history(storage=failing_storage, client=client)
            assert "2026-01-01" in failed_summary.failed_dates

        storage = LocalFilesystemStorage(data_root)
        assert storage.exists(market_history_original_key(date(2026, 1, 1)))
        assert storage.exists(market_history_typed_key(date(2026, 1, 1)))
        assert load_accepted_counts(storage) == {}

        # Case 1: Set accepted-counts.json to an older value (2) while published Parquet has 5 rows.
        # A retry with a smaller 3-row archive (3 > accepted 2, but 3 < published Parquet 5) MUST fail!
        save_accepted_counts(storage, {"2026-01-01": 2})
        parquet_5_bytes = storage.read_bytes(market_history_typed_key(date(2026, 1, 1)))
        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 6},
                archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": day1_3},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
            caplog.at_level(logging.ERROR, logger="eve_ingest.sources.everef.market_history"),
        ):
            shrink_summary = backfill_market_history(storage=storage, client=client)
            assert "2026-01-01" in shrink_summary.failed_dates
            assert any(
                record.levelno == logging.ERROR and "Rejecting smaller market history archive" in record.getMessage()
                for record in caplog.records
            )
            assert storage.read_bytes(market_history_typed_key(date(2026, 1, 1))) == parquet_5_bytes
            assert load_accepted_counts(storage) == {"2026-01-01": 2}

        # Case 2: Retry with equal 5-row archive (while totals advertises 6) converges index to 5 with WARNING.
        caplog.clear()
        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 6},
                archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": day1_5},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
            caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"),
        ):
            converge_summary = backfill_market_history(storage=storage, client=client)
            assert converge_summary.failed_dates == {}
            assert converge_summary.published_dates == {"2026-01-01": 5}
            assert storage.read_bytes(market_history_typed_key(date(2026, 1, 1))) == parquet_5_bytes
            assert load_accepted_counts(storage) == {"2026-01-01": 5}
            assert any(
                record.levelno == logging.WARNING and "advertised_rows=6" in record.getMessage()
                for record in caplog.records
            )

        # Case 3: Retry when accepted is absent, 5-row original + Parquet exist, and totals == 5 ->
        # converges with zero HTTP archive downloads!
        (data_root / MARKET_HISTORY_ACCEPTED_COUNTS_KEY).unlink()
        with (
            _EverefFixtureServer(totals={"2026-01-01": 5}, archives={}) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            zero_dl_summary = backfill_market_history(storage=storage, client=client)
            assert zero_dl_summary.failed_dates == {}
            assert zero_dl_summary.published_dates == {"2026-01-01": 5}
            assert server.requested_paths == ["/market-history/totals.json"]
            assert load_accepted_counts(storage) == {"2026-01-01": 5}

        # Case 4: Interrupted with accepted absent, 5-row original + Parquet exist, and totals grows to 6 ->
        # downloads 6-row archive and upgrades cleanly.
        (data_root / MARKET_HISTORY_ACCEPTED_COUNTS_KEY).unlink()
        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 6},
                archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": day1_6},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            grow_summary = backfill_market_history(storage=storage, client=client)
            assert grow_summary.failed_dates == {}
            assert grow_summary.published_dates == {"2026-01-01": 6}
            assert load_accepted_counts(storage) == {"2026-01-01": 6}
            assert len(_query_duckdb_rows(data_root)) == 6

    def test_corrupt_existing_parquet_warns_and_rebuilds_cleanly(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        data_root = tmp_path / "corrupt-parquet"
        storage = LocalFilesystemStorage(data_root)
        storage.write_bytes(market_history_typed_key(date(2026, 1, 1)), b"not-a-valid-parquet-file")
        day1_2 = _bz2_csv(_make_rows(date(2026, 1, 1), 2))

        with (
            _EverefFixtureServer(
                totals={"2026-01-01": 2},
                archives={"/market-history/2026/market-history-2026-01-01.csv.bz2": day1_2},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
            caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"),
        ):
            summary = backfill_market_history(storage=storage, client=client)

        assert summary.failed_dates == {}
        assert summary.published_dates == {"2026-01-01": 2}
        assert any(
            record.levelno == logging.WARNING and "unreadable" in record.getMessage() for record in caplog.records
        )
        assert load_accepted_counts(storage) == {"2026-01-01": 2}
        assert len(_query_duckdb_rows(data_root)) == 2

    def test_seeded_original_equal_to_totals_reuses_without_download_and_preserves_neighbors(
        self,
        tmp_path: Path,
    ) -> None:
        data_root = tmp_path / "seeded-equal"
        storage = LocalFilesystemStorage(data_root)
        neighbor_bytes = _bz2_csv(_make_rows(date(2026, 1, 2), 1))
        seeded_bytes = _bz2_csv(_make_rows(date(2026, 1, 1), 2))

        # Publish neighbor 2026-01-02 first.
        with (
            _EverefFixtureServer(
                totals={"2026-01-02": 1},
                archives={"/market-history/2026/market-history-2026-01-02.csv.bz2": neighbor_bytes},
            ) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            assert backfill_market_history(storage=storage, client=client).published_dates == {"2026-01-02": 1}

        # Manually seed compressed original for 2026-01-01; presence alone does NOT mark it accepted.
        storage.write_bytes(market_history_original_key(date(2026, 1, 1)), seeded_bytes)
        assert "2026-01-01" not in load_accepted_counts(storage)
        assert not storage.exists(market_history_typed_key(date(2026, 1, 1)))

        # Ordinary backfill reuses seeded original with ZERO archive HTTP download.
        with (
            _EverefFixtureServer(totals={"2026-01-01": 2, "2026-01-02": 1}, archives={}) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = backfill_market_history(storage=storage, client=client)
            assert summary.failed_dates == {}
            assert summary.published_dates == {"2026-01-01": 2}
            assert server.requested_paths == ["/market-history/totals.json"]

        assert load_accepted_counts(storage) == {"2026-01-01": 2, "2026-01-02": 1}
        assert _query_duckdb_rows(data_root) == [
            (date(2026, 1, 1), 10000002, 34),
            (date(2026, 1, 1), 10000002, 35),
            (date(2026, 1, 2), 10000002, 34),
        ]

    def test_seeded_original_greater_than_totals_warns_and_reuses_without_shrinking(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        data_root = tmp_path / "seeded-greater"
        storage = LocalFilesystemStorage(data_root)
        seeded_bytes = _bz2_csv(_make_rows(date(2026, 1, 1), 3))
        storage.write_bytes(market_history_original_key(date(2026, 1, 1)), seeded_bytes)

        with (
            _EverefFixtureServer(totals={"2026-01-01": 2}, archives={}) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
            caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"),
        ):
            summary = backfill_market_history(storage=storage, client=client)
            assert summary.failed_dates == {}
            assert summary.published_dates == {"2026-01-01": 3}
            assert server.requested_paths == ["/market-history/totals.json"]

        assert any(
            record.levelno == logging.WARNING
            and "more rows than totals.json" in record.getMessage()
            and "local_rows=3" in record.getMessage()
            and "advertised_rows=2" in record.getMessage()
            for record in caplog.records
        )
        assert load_accepted_counts(storage) == {"2026-01-01": 3}
        assert len(_query_duckdb_rows(data_root)) == 3

    def test_seeded_original_smaller_than_totals_redownloads_and_enforces_shrink_guard(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        data_root = tmp_path / "seeded-smaller"
        storage = LocalFilesystemStorage(data_root)

        # Day 1: local has 2, totals advertises 4, remote has 4 -> replaces original & publishes 4.
        day1_local = _bz2_csv(_make_rows(date(2026, 1, 1), 2))
        day1_remote = _bz2_csv(_make_rows(date(2026, 1, 1), 4))
        storage.write_bytes(market_history_original_key(date(2026, 1, 1)), day1_local)

        # Day 2: local has 3, totals advertises 5, remote has 2 (smaller!) -> ERROR + fail + keep local 3.
        day2_local = _bz2_csv(_make_rows(date(2026, 1, 2), 3))
        day2_remote_shrunk = _bz2_csv(_make_rows(date(2026, 1, 2), 2))
        storage.write_bytes(market_history_original_key(date(2026, 1, 2)), day2_local)

        # Day 3: local has 3, totals advertises 5, remote ALSO has 3 -> mismatch warning + accept 3.
        day3_local = _bz2_csv(_make_rows(date(2026, 1, 3), 3))
        day3_remote_same = _bz2_csv(_make_rows(date(2026, 1, 3), 3))
        storage.write_bytes(market_history_original_key(date(2026, 1, 3)), day3_local)

        totals = {"2026-01-01": 4, "2026-01-02": 5, "2026-01-03": 5}
        archives = {
            "/market-history/2026/market-history-2026-01-01.csv.bz2": day1_remote,
            "/market-history/2026/market-history-2026-01-02.csv.bz2": day2_remote_shrunk,
            "/market-history/2026/market-history-2026-01-03.csv.bz2": day3_remote_same,
        }

        with (
            _EverefFixtureServer(totals=totals, archives=archives) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
            caplog.at_level(logging.WARNING, logger="eve_ingest.sources.everef.market_history"),
        ):
            summary = backfill_market_history(storage=storage, client=client)

        assert summary.published_dates == {"2026-01-01": 4, "2026-01-03": 3}
        assert "2026-01-02" in summary.failed_dates
        assert storage.read_bytes(market_history_original_key(date(2026, 1, 1))) == day1_remote
        assert storage.read_bytes(market_history_original_key(date(2026, 1, 2))) == day2_local
        assert not storage.exists(market_history_typed_key(date(2026, 1, 2)))
        assert storage.read_bytes(market_history_original_key(date(2026, 1, 3))) == day3_local
        assert load_accepted_counts(storage) == {"2026-01-01": 4, "2026-01-03": 3}
        assert any(record.levelno == logging.ERROR and "2026-01-02" in record.getMessage() for record in caplog.records)
        assert any(
            record.levelno == logging.WARNING and "2026-01-03" in record.getMessage() for record in caplog.records
        )

    @pytest.mark.parametrize(
        "bad_original",
        [
            b"corrupt-not-bz2-bytes",
            _bz2_csv(
                [
                    "10.5,2026-01-01,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34",
                    "11.0,2026-01-01,12.5,10.0,15,1100,2026-01-02T11:01:55Z,10000002,34",
                ]
            ),
            _bz2_csv(
                [
                    "10.5,2026-01-09,12.0,9.5,14,1000,2026-01-02T11:01:55Z,10000002,34",
                ]
            ),
        ],
    )
    def test_seeded_corrupt_or_invalid_original_rejected_without_publishing(
        self,
        tmp_path: Path,
        bad_original: bytes,
    ) -> None:
        data_root = tmp_path / "seeded-invalid"
        storage = LocalFilesystemStorage(data_root)
        storage.write_bytes(market_history_original_key(date(2026, 1, 1)), bad_original)

        with (
            _EverefFixtureServer(totals={"2026-01-01": 2}, archives={}) as server,
            EverefMarketHistoryClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = backfill_market_history(storage=storage, client=client)
            assert server.requested_paths == ["/market-history/totals.json"]

        assert "2026-01-01" in summary.failed_dates
        assert summary.published_dates == {}
        assert not storage.exists(market_history_typed_key(date(2026, 1, 1)))
        assert load_accepted_counts(storage) == {}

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
