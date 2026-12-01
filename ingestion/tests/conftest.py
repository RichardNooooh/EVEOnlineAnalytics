from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest
from eve_ingest import logging_config
from testcontainers.postgres import PostgresContainer

if TYPE_CHECKING:
    from collections.abc import Iterator


def _reset_eve_ingest_logging() -> None:
    ingest_logger = logging.getLogger("eve_ingest")
    ingest_logger.handlers.clear()
    ingest_logger.propagate = True
    ingest_logger.setLevel(logging.NOTSET)
    logging_config._configured = False


@pytest.fixture(autouse=True)
def _isolate_eve_ingest_logging() -> Iterator[None]:
    root_logger = logging.getLogger()
    saved_root_handlers = list(root_logger.handlers)
    saved_root_level = root_logger.level
    _reset_eve_ingest_logging()
    try:
        yield
    finally:
        _reset_eve_ingest_logging()
        root_logger.handlers[:] = saved_root_handlers
        root_logger.setLevel(saved_root_level)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-integration",
        action="store_true",
        default=False,
        help="Run tests that require Docker (PostgreSQL containers)",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "integration: tests requiring Docker containers")
    config.addinivalue_line("markers", "real_duckdb: tests validating SQL against a real in-memory DuckDB")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-integration"):
        return
    skip_integration = pytest.mark.skip(reason="use --run-integration to enable")
    for item in items:
        if any(item.iter_markers(name="integration")):
            item.add_marker(skip_integration)


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    with PostgresContainer("postgres:16-alpine") as pg:
        yield pg.get_connection_url().replace("+psycopg2", "+psycopg")
