from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from transform.publish_marts import MartPublishError, publish_analysis_marts, publish_market_marts
from transform.storage import LocalFilesystemStorage, S3Storage, StorageBackend

if TYPE_CHECKING:
    from collections.abc import Sequence

DEFAULT_DATA_ROOT = "/opt/eve-market/data"


def _default_project_dir() -> Path:
    env_dir = os.environ.get("EVE_MARKET_TRANSFORM_PROJECT_DIR") or os.environ.get("DBT_PROJECT_DIR")
    if env_dir and env_dir.strip():
        return Path(env_dir.strip()).resolve()
    # Installed editable in repo: transformation/src/transform/cli.py -> transformation/
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "dbt_project.yml").is_file():
        return candidate
    if Path("/app/dbt_project.yml").is_file():
        return Path("/app")
    return Path.cwd()


def _build_storage(args: argparse.Namespace) -> StorageBackend:
    if args.local:
        if args.s3_bucket:
            raise ValueError("--s3-bucket cannot be combined with --local")
        data_root = args.data_root or os.environ.get("EVE_MARKET_DATA_ROOT") or DEFAULT_DATA_ROOT
        return LocalFilesystemStorage(data_root)

    bucket = (args.s3_bucket or os.environ.get("EVE_MARKET_S3_BUCKET") or "").strip()
    if not bucket:
        raise ValueError("S3 mode requires --s3-bucket or EVE_MARKET_S3_BUCKET (or pass --local)")
    prefix = args.s3_prefix if args.s3_prefix is not None else os.environ.get("EVE_MARKET_S3_PREFIX", "")
    endpoint_url = (
        args.s3_endpoint_url
        if args.s3_endpoint_url is not None
        else (os.environ.get("EVE_MARKET_S3_ENDPOINT_URL") or os.environ.get("AWS_ENDPOINT_URL_S3") or None)
    )
    region = (
        args.s3_region
        if args.s3_region is not None
        else (os.environ.get("EVE_MARKET_S3_REGION") or os.environ.get("AWS_REGION") or None)
    )
    return S3Storage(
        bucket=bucket,
        prefix=prefix,
        endpoint_url=endpoint_url,
        region_name=region,
    )


def _add_common_transform_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--local",
        action="store_true",
        default=False,
        help="Use a local filesystem data root instead of private S3 (requires no AWS credentials).",
    )
    subparser.add_argument(
        "--data-root",
        default=None,
        help="Local filesystem data root used with --local (defaults to EVE_MARKET_DATA_ROOT or /opt/eve-market/data).",
    )
    subparser.add_argument(
        "--s3-bucket",
        default=None,
        help="Private S3 bucket name for durable storage (defaults to EVE_MARKET_S3_BUCKET).",
    )
    subparser.add_argument(
        "--s3-prefix",
        default=None,
        help="Optional S3 key prefix under the bucket (defaults to EVE_MARKET_S3_PREFIX).",
    )
    subparser.add_argument(
        "--s3-endpoint-url",
        default=None,
        help="Optional S3-compatible endpoint URL such as SeaweedFS (defaults to EVE_MARKET_S3_ENDPOINT_URL).",
    )
    subparser.add_argument(
        "--s3-region",
        default=None,
        help="Optional S3 region name (defaults to EVE_MARKET_S3_REGION or AWS defaults).",
    )
    subparser.add_argument(
        "--threads",
        type=int,
        default=int(os.environ.get("DBT_THREADS", "4")),
        help="DuckDB / dbt thread count (default: DBT_THREADS or 4).",
    )
    subparser.add_argument(
        "--prune-older-than-hours",
        type=float,
        default=24.0,
        help="Delete unreferenced build directories older than this many hours (0 disables pruning).",
    )
    subparser.add_argument(
        "--project-dir",
        default=None,
        help="Path to the dbt project directory containing dbt_project.yml and profiles.yml.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run EVE market curated Parquet transformations.")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.required = True

    publish = subparsers.add_parser(
        "publish-marts",
        help="Build, test, and atomically publish curated_daily_prices and curated_trade_volume.",
    )
    _add_common_transform_args(publish)

    export_analysis = subparsers.add_parser(
        "export-analysis",
        help="Build, test, and atomically publish dim_types and Forge study analysis marts.",
    )
    _add_common_transform_args(export_analysis)
    return parser


def _configure_logging() -> None:
    level_name = os.environ.get("TRANSFORM_LOG_LEVEL", os.environ.get("INGEST_LOG_LEVEL", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(levelname)s [%(name)s]: %(message)s",
        stream=sys.stdout,
        force=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    _configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command in {"publish-marts", "export-analysis"}:
        try:
            storage = _build_storage(args)
        except ValueError as exc:
            parser.error(str(exc))
        project_dir = Path(args.project_dir).resolve() if args.project_dir else _default_project_dir()
        try:
            if args.command == "publish-marts":
                publish_market_marts(
                    storage=storage,
                    project_dir=project_dir,
                    threads=args.threads,
                    prune_older_than_hours=args.prune_older_than_hours,
                )
            else:
                publish_analysis_marts(
                    storage=storage,
                    project_dir=project_dir,
                    threads=args.threads,
                    prune_older_than_hours=args.prune_older_than_hours,
                )
        except MartPublishError as exc:
            logging.getLogger(__name__).error("%s", exc)
            return 1
        return 0

    parser.error(f"Unsupported command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
