"""Tests for CLI configuration builders."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from eve_ingest.__main__ import main
from eve_ingest.cli.config_builders import (
    build_everef_market_history_config,
    build_everef_order_snapshots_config,
)
from eve_ingest.cli.parser import build_parser
from eve_ingest.logging_config import configure_logging
from eve_ingest.sources.everef.market_history_client import DEFAULT_EVEREF_BASE_URL
from eve_ingest.util import DEFAULT_DATA_ROOT


def test_market_history_defaults_to_s3_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "eve-market-prod")
    monkeypatch.setenv("EVE_MARKET_S3_PREFIX", "analytics")
    monkeypatch.delenv("EVE_MARKET_S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            "market-history",
            "--start-date",
            "2025-01-01",
            "--end-date",
            "2025-01-31",
        ]
    )
    config = build_everef_market_history_config(args)

    assert config.storage.local is False
    assert config.storage.s3_bucket == "eve-market-prod"
    assert config.storage.s3_prefix == "analytics"
    assert config.storage.data_root is None
    assert config.everef_base_url == DEFAULT_EVEREF_BASE_URL
    assert config.http_timeout_seconds == 30.0
    assert config.http_max_retries == 3


def test_market_history_local_mode_ignores_s3_env_and_needs_no_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "should-be-ignored")
    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            "market-history",
            "--start-date",
            "2025-01-01",
            "--end-date",
            "2025-01-31",
            "--local",
        ]
    )
    config = build_everef_market_history_config(args)

    assert config.storage.local is True
    assert config.storage.data_root == DEFAULT_DATA_ROOT
    assert config.storage.s3_bucket is None


def test_market_history_omits_date_bounds_for_full_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(["everef", "market-history", "--local"])
    config = build_everef_market_history_config(args)

    assert config.start_date is None
    assert config.end_date is None
    assert config.storage.local is True


def test_market_history_blank_date_bounds_treated_as_full_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            "market-history",
            "--start-date",
            "",
            "--end-date",
            "",
            "--local",
        ]
    )
    config = build_everef_market_history_config(args)

    assert config.start_date is None
    assert config.end_date is None


def test_market_history_allows_open_ended_start_date_with_blank_or_omitted_end_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date

    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    for argv in (
        ["everef", "market-history", "--start-date", "2025-01-01", "--local"],
        ["everef", "market-history", "--start-date", "2025-01-01", "--end-date", "", "--local"],
    ):
        config = build_everef_market_history_config(parser.parse_args(argv))
        assert config.start_date == date(2025, 1, 1)
        assert config.end_date is None


@pytest.mark.parametrize(
    ("argv", "error_message"),
    [
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
            ],
            "S3 mode requires --s3-bucket or EVE_MARKET_S3_BUCKET",
        ),
        (
            [
                "everef",
                "market-history",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "--end-date requires --start-date",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--local",
                "--s3-bucket",
                "conflicting-bucket",
            ],
            "--s3-bucket cannot be combined with --local",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-13-01",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "start_date must be a valid YYYY-MM-DD date",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-02-01",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "start_date must be on or before end_date",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--local",
                "--everef-base-url",
                "ftp://invalid.example",
            ],
            "everef_base_url must start with http:// or https://",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--local",
                "--http-timeout-seconds",
                "0",
            ],
            "http_timeout_seconds must be greater than 0",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--local",
                "--http-max-retries",
                "-1",
            ],
            "http_max_retries must be non-negative",
        ),
    ],
)
def test_market_history_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    error_message: str,
) -> None:
    monkeypatch.delenv("EVE_MARKET_S3_BUCKET", raising=False)
    parser = build_parser()
    args = parser.parse_args(argv)

    with pytest.raises(ValueError, match=error_message):
        build_everef_market_history_config(args)


@pytest.mark.parametrize("subcommand", ["market-orders", "fuzzwork-orders"])
def test_order_snapshots_defaults_to_s3_mode(monkeypatch: pytest.MonkeyPatch, subcommand: str) -> None:
    from datetime import date

    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "eve-market-prod")
    monkeypatch.setenv("EVE_MARKET_S3_PREFIX", "analytics")
    monkeypatch.delenv("EVE_MARKET_S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            subcommand,
            "--start-date",
            "2025-01-01",
            "--end-date",
            "2025-01-31",
        ]
    )
    config = build_everef_order_snapshots_config(args)

    assert config.start_date == date(2025, 1, 1)
    assert config.end_date == date(2025, 1, 31)
    assert config.storage.local is False
    assert config.storage.s3_bucket == "eve-market-prod"
    assert config.storage.s3_prefix == "analytics"
    assert config.storage.data_root is None
    assert config.everef_base_url == DEFAULT_EVEREF_BASE_URL
    assert config.download_workers == 4
    assert config.http_timeout_seconds == 30.0
    assert config.http_max_retries == 3


@pytest.mark.parametrize("subcommand", ["market-orders", "fuzzwork-orders"])
def test_order_snapshots_local_mode_and_workers(monkeypatch: pytest.MonkeyPatch, subcommand: str) -> None:
    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "should-be-ignored")
    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            subcommand,
            "--start-date",
            "2025-01-01",
            "--end-date",
            "2025-01-02",
            "--download-workers",
            "8",
            "--local",
        ]
    )
    config = build_everef_order_snapshots_config(args)

    assert config.storage.local is True
    assert config.storage.data_root == DEFAULT_DATA_ROOT
    assert config.storage.s3_bucket is None
    assert config.download_workers == 8


@pytest.mark.parametrize(
    ("argv", "error_message"),
    [
        (
            [
                "everef",
                "market-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
            ],
            "S3 mode requires --s3-bucket or EVE_MARKET_S3_BUCKET",
        ),
        (
            [
                "everef",
                "fuzzwork-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--local",
                "--s3-bucket",
                "conflicting-bucket",
            ],
            "--s3-bucket cannot be combined with --local",
        ),
        (
            [
                "everef",
                "market-orders",
                "--start-date",
                "2025-13-01",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "start_date must be a valid YYYY-MM-DD date",
        ),
        (
            [
                "everef",
                "fuzzwork-orders",
                "--start-date",
                "2025-02-01",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "start_date must be on or before end_date",
        ),
        (
            [
                "everef",
                "market-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--download-workers",
                "0",
                "--local",
            ],
            "download_workers must be at least 1",
        ),
        (
            [
                "everef",
                "fuzzwork-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--everef-base-url",
                "ftp://invalid.example",
                "--local",
            ],
            "everef_base_url must start with http:// or https://",
        ),
        (
            [
                "everef",
                "market-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--http-timeout-seconds",
                "0",
                "--local",
            ],
            "http_timeout_seconds must be greater than 0",
        ),
        (
            [
                "everef",
                "fuzzwork-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--http-max-retries",
                "-1",
                "--local",
            ],
            "http_max_retries must be non-negative",
        ),
    ],
)
def test_order_snapshots_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    error_message: str,
) -> None:
    monkeypatch.delenv("EVE_MARKET_S3_BUCKET", raising=False)
    parser = build_parser()
    args = parser.parse_args(argv)

    with pytest.raises(ValueError, match=error_message):
        build_everef_order_snapshots_config(args)


@pytest.mark.parametrize(
    ("argv", "expected_message"),
    [
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
            ],
            "S3 mode requires --s3-bucket or EVE_MARKET_S3_BUCKET",
        ),
        (
            [
                "everef",
                "market-history",
                "--start-date",
                "2025-02-01",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "start_date must be on or before end_date",
        ),
        (
            [
                "everef",
                "market-history",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "--end-date requires --start-date",
        ),
        (
            [
                "everef",
                "market-orders",
                "--start-date",
                "2025-01-01",
                "--end-date",
                "2025-01-31",
                "--download-workers",
                "0",
                "--local",
            ],
            "download_workers must be at least 1",
        ),
    ],
)
def test_main_surfaces_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    expected_message: str,
) -> None:
    monkeypatch.setenv("INGEST_LOG_LEVEL", "CRITICAL")
    monkeypatch.delenv("EVE_MARKET_S3_BUCKET", raising=False)

    with pytest.raises(SystemExit) as exc_info:
        main(argv)

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert expected_message in captured.err


def test_main_propagates_non_zero_handler_return(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INGEST_LOG_LEVEL", "CRITICAL")

    class _FakeParser:
        def parse_args(self, argv: list[str]):
            class _Args:
                @staticmethod
                def handler(args, parser) -> int:
                    return 1

            return _Args()

    monkeypatch.setattr("eve_ingest.__main__.build_parser", lambda: _FakeParser())

    assert main(["ignored"]) == 1


def test_main_logs_cli_dispatch(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr("eve_ingest.__main__.configure_logging", lambda: None)
    monkeypatch.setattr("eve_ingest.__main__.log_runtime_context", lambda: None)
    ingest_logger = logging.getLogger("eve_ingest")

    class _FakeParser:
        def parse_args(self, argv: list[str]):
            class _Args:
                command = "everef"
                sub_command = "market-history"
                pipeline_module = "eve_ingest.sources.everef.market_history"

                @staticmethod
                def handler(args, parser) -> int:
                    return 0

            return _Args()

    monkeypatch.setattr("eve_ingest.__main__.build_parser", lambda: _FakeParser())

    ingest_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="eve_ingest"):
            assert main(["ignored"]) == 0
    finally:
        ingest_logger.removeHandler(caplog.handler)

    assert (
        "cli_dispatch provider=everef subcommand=market-history pipeline_module=eve_ingest.sources.everef.market_history"
        in caplog.text
    )


def test_parser_logs_cli_run_start(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    ingest_logger = logging.getLogger("eve_ingest")
    parser = build_parser()
    args = parser.parse_args(
        [
            "everef",
            "market-history",
            "--start-date",
            "2025-01-01",
            "--end-date",
            "2025-01-31",
            "--local",
        ]
    )

    ingest_logger.addHandler(caplog.handler)
    try:
        with patch("importlib.import_module") as import_module:
            import_module.return_value.run_pipeline.return_value = 0
            with caplog.at_level(logging.INFO, logger="eve_ingest"):
                assert args.handler(args, parser) == 0
    finally:
        ingest_logger.removeHandler(caplog.handler)

    assert (
        "cli_run_start provider=everef subcommand=market-history pipeline_module=eve_ingest.sources.everef.market_history"
        in caplog.text
    )
    assert "start_date=2025-01-01" in caplog.text
    assert "end_date=2025-01-31" in caplog.text
    assert "local=True" in caplog.text
    assert f"data_root={DEFAULT_DATA_ROOT}" in caplog.text


def test_configure_logging_warns_on_invalid_env_level(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("INGEST_LOG_LEVEL", "banana")

    configure_logging(force=True)

    logging.getLogger("eve_ingest.test").info("info still logs")

    captured = capsys.readouterr()
    assert "Invalid INGEST_LOG_LEVEL='BANANA'; falling back to INFO" in captured.err
    assert captured.err.count("info still logs") == 1


def test_references_defaults_to_s3_latest_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from eve_ingest.cli.config_builders import build_everef_references_config

    monkeypatch.setenv("EVE_MARKET_S3_BUCKET", "eve-market-prod")
    monkeypatch.setenv("EVE_MARKET_S3_PREFIX", "analytics")
    monkeypatch.delenv("EVE_MARKET_S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("EVE_MARKET_EVEREF_BASE_URL", raising=False)
    parser = build_parser()

    args = parser.parse_args(["everef", "references"])
    config = build_everef_references_config(args)

    assert config.storage.local is False
    assert config.storage.s3_bucket == "eve-market-prod"
    assert config.storage.s3_prefix == "analytics"
    assert config.storage.data_root is None
    assert config.everef_base_url == DEFAULT_EVEREF_BASE_URL
    assert config.history is False
    assert config.replay_originals is False
    assert config.start_date is None
    assert config.end_date is None
    assert config.download_workers == 1
    assert config.http_timeout_seconds == 60.0
    assert config.http_max_retries == 3


def test_references_history_defaults_and_blank_end_date(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from eve_ingest.cli.config_builders import build_everef_references_config

    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            "references",
            "--history",
            "--end-date",
            "",
            "--download-workers",
            "4",
            "--http-timeout-seconds",
            "45",
            "--local",
        ]
    )
    config = build_everef_references_config(args)

    assert config.storage.local is True
    assert config.storage.data_root == DEFAULT_DATA_ROOT
    assert config.history is True
    assert config.start_date == date(2023, 4, 29)
    assert config.end_date is None
    assert config.download_workers == 4
    assert config.http_timeout_seconds == 45.0


def test_references_history_explicit_date_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from eve_ingest.cli.config_builders import build_everef_references_config

    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(
        [
            "everef",
            "references",
            "--history",
            "--start-date",
            "2024-01-01",
            "--end-date",
            "2024-06-30",
            "--local",
            "--data-root",
            "/tmp/eve-data",
        ]
    )
    config = build_everef_references_config(args)

    assert config.history is True
    assert config.start_date == date(2024, 1, 1)
    assert config.end_date == date(2024, 6, 30)
    assert config.storage.data_root == "/tmp/eve-data"


def test_references_blank_end_date_allowed_without_history(monkeypatch: pytest.MonkeyPatch) -> None:
    from eve_ingest.cli.config_builders import build_everef_references_config

    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    args = parser.parse_args(["everef", "references", "--end-date", "", "--local"])
    config = build_everef_references_config(args)

    assert config.history is False
    assert config.replay_originals is False
    assert config.start_date is None
    assert config.end_date is None


def test_references_replay_originals_with_optional_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import date

    from eve_ingest.cli.config_builders import build_everef_references_config

    monkeypatch.delenv("EVE_MARKET_DATA_ROOT", raising=False)
    parser = build_parser()

    unbounded = build_everef_references_config(
        parser.parse_args(["everef", "references", "--replay-originals", "--local"])
    )
    assert unbounded.replay_originals is True
    assert unbounded.history is False
    assert unbounded.start_date is None
    assert unbounded.end_date is None

    bounded = build_everef_references_config(
        parser.parse_args(
            [
                "everef",
                "references",
                "--replay-originals",
                "--start-date",
                "2023-04-29",
                "--end-date",
                "2024-12-31",
                "--local",
            ]
        )
    )
    assert bounded.replay_originals is True
    assert bounded.start_date == date(2023, 4, 29)
    assert bounded.end_date == date(2024, 12, 31)


@pytest.mark.parametrize(
    ("argv", "error_message"),
    [
        (
            ["everef", "references"],
            "S3 mode requires --s3-bucket or EVE_MARKET_S3_BUCKET",
        ),
        (
            ["everef", "references", "--local", "--s3-bucket", "conflicting"],
            "--s3-bucket cannot be combined with --local",
        ),
        (
            ["everef", "references", "--history", "--replay-originals", "--local"],
            "--history and --replay-originals cannot be used together",
        ),
        (
            ["everef", "references", "--start-date", "2023-04-29", "--local"],
            "--start-date requires --history or --replay-originals",
        ),
        (
            ["everef", "references", "--end-date", "2026-01-01", "--local"],
            "--end-date requires --history or --replay-originals",
        ),
        (
            ["everef", "references", "--history", "--start-date", "2025-13-01", "--local"],
            "start_date must be a valid YYYY-MM-DD date",
        ),
        (
            [
                "everef",
                "references",
                "--history",
                "--start-date",
                "2025-02-01",
                "--end-date",
                "2025-01-31",
                "--local",
            ],
            "start_date must be on or before end_date",
        ),
        (
            ["everef", "references", "--download-workers", "0", "--local"],
            "download_workers must be at least 1",
        ),
        (
            ["everef", "references", "--everef-base-url", "ftp://invalid.example", "--local"],
            "everef_base_url must start with http:// or https://",
        ),
        (
            ["everef", "references", "--http-timeout-seconds", "0", "--local"],
            "http_timeout_seconds must be greater than 0",
        ),
        (
            ["everef", "references", "--http-max-retries", "-1", "--local"],
            "http_max_retries must be non-negative",
        ),
    ],
)
def test_references_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    error_message: str,
) -> None:
    from eve_ingest.cli.config_builders import build_everef_references_config

    monkeypatch.delenv("EVE_MARKET_S3_BUCKET", raising=False)
    parser = build_parser()
    args = parser.parse_args(argv)

    with pytest.raises(ValueError, match=error_message):
        build_everef_references_config(args)
