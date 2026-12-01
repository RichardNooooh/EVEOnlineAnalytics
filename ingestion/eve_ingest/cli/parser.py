import argparse

from eve_ingest.cli.config_builders import (
    build_everef_market_history_config,
    build_everef_order_snapshots_config,
    build_everef_references_config,
)
from eve_ingest.logging_config import log_cli_run_start


def _provider_has_no_commands(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
) -> int:
    parser.error(f"Provider '{args.command}' does not have any commands yet.")


def _run_pipeline(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
) -> int:
    from importlib import import_module

    module = import_module(args.pipeline_module)
    config_builder = getattr(args, "config_builder", None)
    if config_builder is None:
        parser.error("config_builder not set")
    try:
        config = config_builder(args)
    except ValueError as exc:
        parser.error(str(exc))

    log_cli_run_start(
        provider=getattr(args, "command", None),
        subcommand=getattr(args, "sub_command", None),
        pipeline_module=getattr(args, "pipeline_module", None),
        config=config,
    )

    return module.run_pipeline(config)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run EVE market ingestion jobs.")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True

    shared_parents = _build_shared_parents()

    everef_parser = subparsers.add_parser(
        "everef",
        help="Run Everef ingestion commands.",
    )
    everef_parser.set_defaults(handler=_provider_has_no_commands)
    everef_subparsers = everef_parser.add_subparsers(dest="sub_command")
    everef_subparsers.required = False

    everef_market_history_parser = everef_subparsers.add_parser(
        "market-history",
        help="Ingest daily market history CSV archives to Parquet.",
        parents=[
            shared_parents["optional_date_range"],
            shared_parents["parquet_storage"],
            shared_parents["everef_http"],
        ],
    )
    everef_market_history_parser.set_defaults(
        handler=_run_pipeline,
        config_builder=build_everef_market_history_config,
        pipeline_module="eve_ingest.sources.everef.market_history",
    )

    everef_market_orders_parser = everef_subparsers.add_parser(
        "market-orders",
        help="Manually ingest Everef v3 market order snapshot archives to Parquet.",
        parents=[
            shared_parents["date_range"],
            shared_parents["parquet_storage"],
            shared_parents["everef_http"],
        ],
    )
    everef_market_orders_parser.add_argument(
        "--download-workers",
        default=4,
        type=int,
        help="Maximum concurrent order snapshot downloads.",
    )
    everef_market_orders_parser.set_defaults(
        handler=_run_pipeline,
        config_builder=build_everef_order_snapshots_config,
        pipeline_module="eve_ingest.sources.everef.market_orders",
    )

    everef_fuzzwork_orders_parser = everef_subparsers.add_parser(
        "fuzzwork-orders",
        help="Manually ingest archived Fuzzwork order-set snapshots to Parquet.",
        parents=[
            shared_parents["date_range"],
            shared_parents["parquet_storage"],
            shared_parents["everef_http"],
        ],
    )
    everef_fuzzwork_orders_parser.add_argument(
        "--download-workers",
        default=4,
        type=int,
        help="Maximum concurrent order-set snapshot downloads.",
    )
    everef_fuzzwork_orders_parser.set_defaults(
        handler=_run_pipeline,
        config_builder=build_everef_order_snapshots_config,
        pipeline_module="eve_ingest.sources.everef.fuzzwork_orders",
    )

    everef_references_parser = everef_subparsers.add_parser(
        "references",
        help="Acquire dated Everef reference-data archives and publish typed Parquet.",
        conflict_handler="resolve",
        parents=[
            shared_parents["parquet_storage"],
            shared_parents["everef_http"],
        ],
    )
    everef_references_parser.add_argument(
        "--http-timeout-seconds",
        default=60.0,
        type=float,
        help="Per-request HTTP timeout in seconds.",
    )
    everef_references_parser.add_argument(
        "--history",
        action="store_true",
        default=False,
        help="Backfill all available dated reference archives in the selected range.",
    )
    everef_references_parser.add_argument(
        "--replay-originals",
        action="store_true",
        default=False,
        help=(
            "Project typed reference Parquet offline from already-retained originals listed in "
            "state/everef/reference-data/archives.json without making HTTP requests to Everef."
        ),
    )
    everef_references_parser.add_argument(
        "--start-date",
        default=None,
        help="Inclusive YYYY-MM-DD start date for --history (defaults to 2023-04-29) or --replay-originals.",
    )
    everef_references_parser.add_argument(
        "--end-date",
        default=None,
        help="Optional inclusive YYYY-MM-DD end date for --history or --replay-originals (blank means unbounded).",
    )
    everef_references_parser.add_argument(
        "--download-workers",
        default=1,
        type=int,
        help="Maximum concurrent reference archive downloads.",
    )
    everef_references_parser.set_defaults(
        handler=_run_pipeline,
        config_builder=build_everef_references_config,
        pipeline_module="eve_ingest.sources.everef.reference_data",
    )

    esi_parser = subparsers.add_parser(
        "esi",
        help="Run ESI ingestion commands.",
    )
    esi_parser.set_defaults(handler=_provider_has_no_commands)
    esi_subparsers = esi_parser.add_subparsers(dest="sub_command")
    esi_subparsers.required = False

    return parser


def _build_shared_parents() -> dict[str, argparse.ArgumentParser]:
    date_range_parent = argparse.ArgumentParser(add_help=False)
    date_range_parent.add_argument(
        "--start-date",
        required=True,
        help="Inclusive YYYY-MM-DD date.",
    )
    date_range_parent.add_argument(
        "--end-date",
        required=True,
        help="Inclusive YYYY-MM-DD date.",
    )

    optional_date_range_parent = argparse.ArgumentParser(add_help=False)
    optional_date_range_parent.add_argument(
        "--start-date",
        default=None,
        help="Optional inclusive YYYY-MM-DD start date (pair with --end-date; omit both for full refresh from 2022-06-01).",
    )
    optional_date_range_parent.add_argument(
        "--end-date",
        default=None,
        help="Optional inclusive YYYY-MM-DD end date (pair with --start-date; omit both for full refresh from 2022-06-01).",
    )

    parquet_storage_parent = argparse.ArgumentParser(add_help=False)
    parquet_storage_parent.add_argument(
        "--local",
        action="store_true",
        default=False,
        help="Use a local filesystem data root instead of private S3 (requires no AWS credentials).",
    )
    parquet_storage_parent.add_argument(
        "--data-root",
        default=None,
        help="Local filesystem data root used with --local (defaults to EVE_MARKET_DATA_ROOT or /opt/eve-market/data).",
    )
    parquet_storage_parent.add_argument(
        "--s3-bucket",
        default=None,
        help="Private S3 bucket name for durable storage (defaults to EVE_MARKET_S3_BUCKET).",
    )
    parquet_storage_parent.add_argument(
        "--s3-prefix",
        default=None,
        help="Optional S3 key prefix under the bucket (defaults to EVE_MARKET_S3_PREFIX).",
    )
    parquet_storage_parent.add_argument(
        "--s3-endpoint-url",
        default=None,
        help="Optional S3-compatible endpoint URL such as SeaweedFS (defaults to EVE_MARKET_S3_ENDPOINT_URL).",
    )
    parquet_storage_parent.add_argument(
        "--s3-region",
        default=None,
        help="Optional S3 region name (defaults to EVE_MARKET_S3_REGION or AWS defaults).",
    )

    everef_http_parent = argparse.ArgumentParser(add_help=False)
    everef_http_parent.add_argument(
        "--everef-base-url",
        default=None,
        help="Base URL for Everef archives (defaults to EVE_MARKET_EVEREF_BASE_URL or https://data.everef.net).",
    )
    everef_http_parent.add_argument(
        "--http-timeout-seconds",
        default=30.0,
        type=float,
        help="Per-request HTTP timeout in seconds.",
    )
    everef_http_parent.add_argument(
        "--http-max-retries",
        default=3,
        type=int,
        help="Maximum HTTP retry attempts for transient errors.",
    )

    return {
        "date_range": date_range_parent,
        "optional_date_range": optional_date_range_parent,
        "parquet_storage": parquet_storage_parent,
        "everef_http": everef_http_parent,
    }
