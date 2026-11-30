"""Multiprocessing-safe helpers for scanning and projecting Everef reference archives.

Kept as an importable module alongside reference_data_exploration.py so
ProcessPoolExecutor workers under the 'spawn' start method can pickle worker
entrypoints and Stage 2a / Stage 2b share identical core-field projections.
"""

from __future__ import annotations

import hashlib
import multiprocessing
import tarfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, Any

import orjson
import polars as pl

if TYPE_CHECKING:
    from collections.abc import Callable

REFERENCE_MEMBERS: tuple[str, ...] = (
    "types.json",
    "groups.json",
    "categories.json",
    "market_groups.json",
    "regions.json",
    "blueprints.json",
    "meta_groups.json",
)

DIMENSION_MEMBERS: tuple[str, ...] = (
    "types.json",
    "groups.json",
    "categories.json",
    "market_groups.json",
    "regions.json",
    "meta_groups.json",
)

DIMENSION_SPECS: dict[str, tuple[str, dict[str, pl.DataType]]] = {
    "types.json": (
        "type_id",
        {
            "type_id": pl.Int64,
            "name_en": pl.String,
            "description_en": pl.String,
            "group_id": pl.Int64,
            "category_id": pl.Int64,
            "market_group_id": pl.Int64,
            "published": pl.Boolean,
            "volume": pl.Float64,
            "icon_id": pl.Int64,
            "meta_group_id": pl.Int64,
        },
    ),
    "groups.json": (
        "group_id",
        {
            "group_id": pl.Int64,
            "name_en": pl.String,
            "category_id": pl.Int64,
            "published": pl.Boolean,
            "icon_id": pl.Int64,
        },
    ),
    "categories.json": (
        "category_id",
        {
            "category_id": pl.Int64,
            "name_en": pl.String,
            "published": pl.Boolean,
            "icon_id": pl.Int64,
        },
    ),
    "market_groups.json": (
        "market_group_id",
        {
            "market_group_id": pl.Int64,
            "name_en": pl.String,
            "description_en": pl.String,
            "parent_group_id": pl.Int64,
            "has_types": pl.Boolean,
            "icon_id": pl.Int64,
        },
    ),
    "regions.json": (
        "region_id",
        {
            "region_id": pl.Int64,
            "name_en": pl.String,
            "description_en": pl.String,
            "universe_id": pl.String,
            "faction_id": pl.Int64,
            "wormhole_class_id": pl.Int64,
        },
    ),
    "meta_groups.json": (
        "meta_group_id",
        {
            "meta_group_id": pl.Int64,
            "name_en": pl.String,
            "description_en": pl.String,
            "icon_id": pl.Int64,
        },
    ),
}


def _english_text(value: Any) -> str | None:
    if isinstance(value, dict):
        text = value.get("en")
        return text if isinstance(text, str) else None
    return value if isinstance(value, str) else None


def _normalize_item_quantities(raw: Any) -> list[list[Any]]:
    if not raw:
        return []
    items = raw.values() if isinstance(raw, dict) else raw
    pairs = []
    for entry in items:
        if isinstance(entry, dict):
            pairs.append([entry.get("type_id"), entry.get("quantity")])
    pairs.sort(key=lambda pair: (pair[0] is None, pair[0], pair[1] is None, pair[1]))
    return pairs


def project_member_core(member_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Project a parsed reference JSON object onto only the modeled core fields."""
    if member_name == "types.json":
        return {
            key: [
                rec.get("type_id"),
                _english_text(rec.get("name")),
                _english_text(rec.get("description")),
                rec.get("group_id"),
                rec.get("category_id"),
                rec.get("market_group_id"),
                rec.get("published"),
                rec.get("volume"),
                rec.get("icon_id"),
                rec.get("meta_group_id"),
            ]
            for key, rec in payload.items()
            if isinstance(rec, dict)
        }

    if member_name == "groups.json":
        return {
            key: [
                rec.get("group_id"),
                _english_text(rec.get("name")),
                rec.get("category_id"),
                rec.get("published"),
                rec.get("icon_id"),
            ]
            for key, rec in payload.items()
            if isinstance(rec, dict)
        }

    if member_name == "categories.json":
        return {
            key: [
                rec.get("category_id"),
                _english_text(rec.get("name")),
                rec.get("published"),
                rec.get("icon_id"),
            ]
            for key, rec in payload.items()
            if isinstance(rec, dict)
        }

    if member_name == "market_groups.json":
        return {
            key: [
                rec.get("market_group_id"),
                _english_text(rec.get("name")),
                _english_text(rec.get("description")),
                rec.get("parent_group_id"),
                rec.get("has_types"),
                rec.get("icon_id"),
            ]
            for key, rec in payload.items()
            if isinstance(rec, dict)
        }

    if member_name == "regions.json":
        return {
            key: [
                rec.get("region_id"),
                _english_text(rec.get("name")),
                _english_text(rec.get("description")),
                rec.get("universe_id"),
                rec.get("faction_id"),
                rec.get("wormhole_class_id"),
            ]
            for key, rec in payload.items()
            if isinstance(rec, dict)
        }

    if member_name == "meta_groups.json":
        return {
            key: [
                rec.get("meta_group_id"),
                _english_text(rec.get("name")),
                _english_text(rec.get("description")),
                rec.get("icon_id"),
            ]
            for key, rec in payload.items()
            if isinstance(rec, dict)
        }

    if member_name == "blueprints.json":
        projected: dict[str, Any] = {}
        for key, rec in payload.items():
            if not isinstance(rec, dict):
                continue
            activities = rec.get("activities")
            mfg = activities.get("manufacturing") if isinstance(activities, dict) else None
            if isinstance(mfg, dict):
                mfg_core: Any = [
                    mfg.get("time"),
                    _normalize_item_quantities(mfg.get("materials")),
                    _normalize_item_quantities(mfg.get("products")),
                ]
            else:
                mfg_core = None
            projected[key] = [
                rec.get("blueprint_type_id"),
                rec.get("max_production_limit"),
                mfg_core,
            ]
        return projected

    raise ValueError(f"Unsupported reference member for core projection: {member_name}")


def hash_reference_archive(
    task: tuple[str, str, tuple[str, ...]],
) -> list[dict[str, Any]]:
    """Stream one .tar.xz archive and return raw, full-canonical, and core-canonical hashes."""
    archive_date_iso, archive_path_str, expected_members = task
    expected = set(expected_members)
    if not expected:
        return []

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    with tarfile.open(archive_path_str, mode="r|xz") as archive:
        for member in archive:
            name = Path(member.name).name
            if not member.isfile() or name not in expected:
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            with extracted:
                raw_bytes = extracted.read()

            raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            payload = orjson.loads(raw_bytes)
            del raw_bytes

            full_canonical_bytes = orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)
            full_canonical_sha256 = hashlib.sha256(full_canonical_bytes).hexdigest()
            del full_canonical_bytes

            core_payload = project_member_core(name, payload)
            record_count = len(payload)
            del payload

            core_canonical_bytes = orjson.dumps(core_payload, option=orjson.OPT_SORT_KEYS)
            core_canonical_sha256 = hashlib.sha256(core_canonical_bytes).hexdigest()
            del core_payload, core_canonical_bytes

            rows.append(
                {
                    "archive_date": archive_date_iso,
                    "member": name,
                    "uncompressed_bytes": member.size,
                    "record_count": record_count,
                    "raw_sha256": raw_sha256,
                    "full_canonical_sha256": full_canonical_sha256,
                    "core_canonical_sha256": core_canonical_sha256,
                }
            )
            seen.add(name)
            if seen == expected:
                break

    return rows


_HASH_CACHE_SCHEMA: dict[str, pl.DataType] = {
    "archive_date": pl.Date,
    "member": pl.String,
    "uncompressed_bytes": pl.Int64,
    "record_count": pl.Int64,
    "raw_sha256": pl.String,
    "full_canonical_sha256": pl.String,
    "core_canonical_sha256": pl.String,
}


def scan_member_hashes(
    tasks: list[tuple[str, str, tuple[str, ...]]],
    cache_path: Path,
    *,
    max_workers: int = 8,
    checkpoint_every: int = 100,
    on_progress: Callable[[int, int], None] | None = None,
) -> pl.DataFrame:
    """Incrementally hash all target members across archives and persist to Parquet."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.is_file():
        cached_df = pl.read_parquet(cache_path)
        done_pairs = set(
            zip(
                cached_df["archive_date"].dt.to_string("%Y-%m-%d").to_list(),
                cached_df["member"].to_list(),
                strict=True,
            )
        )
    else:
        cached_df = pl.DataFrame(schema=_HASH_CACHE_SCHEMA)
        done_pairs = set()

    pending_tasks: list[tuple[str, str, tuple[str, ...]]] = []
    for date_iso, path_str, expected_members in tasks:
        missing_members = tuple(m for m in expected_members if (date_iso, m) not in done_pairs)
        if missing_members:
            pending_tasks.append((date_iso, path_str, missing_members))

    if not pending_tasks:
        return cached_df.sort("archive_date", "member")

    def _flush(existing: pl.DataFrame, new_rows: list[dict[str, Any]]) -> pl.DataFrame:
        if not new_rows:
            return existing
        batch_df = (
            pl.DataFrame(new_rows).with_columns(pl.col("archive_date").str.to_date("%Y-%m-%d")).cast(_HASH_CACHE_SCHEMA)
        )
        merged = (
            pl.concat([existing, batch_df], how="vertical")
            .unique(subset=["archive_date", "member"], keep="last")
            .sort("archive_date", "member")
        )
        tmp_path = cache_path.with_suffix(".parquet.tmp")
        merged.write_parquet(tmp_path)
        tmp_path.replace(cache_path)
        return merged

    mp_ctx = multiprocessing.get_context("forkserver")
    buffered_rows: list[dict[str, Any]] = []
    completed = 0
    total = len(pending_tasks)

    with ProcessPoolExecutor(max_workers=max_workers, mp_context=mp_ctx) as executor:
        futures = [executor.submit(hash_reference_archive, task) for task in pending_tasks]
        for future in as_completed(futures):
            buffered_rows.extend(future.result())
            completed += 1
            if on_progress is not None:
                on_progress(completed, total)
            if completed % checkpoint_every == 0:
                cached_df = _flush(cached_df, buffered_rows)
                buffered_rows.clear()

    cached_df = _flush(cached_df, buffered_rows)
    return cached_df


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    return int(value)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    return float(value)


def _to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def _to_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _dimension_rows(member_name: str, payload: dict[str, Any]) -> pl.DataFrame:
    _, schema = DIMENSION_SPECS[member_name]
    rows: list[dict[str, Any]] = []
    if member_name == "types.json":
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            rows.append(
                {
                    "type_id": _to_int(rec.get("type_id")),
                    "name_en": _english_text(rec.get("name")),
                    "description_en": _english_text(rec.get("description")),
                    "group_id": _to_int(rec.get("group_id")),
                    "category_id": _to_int(rec.get("category_id")),
                    "market_group_id": _to_int(rec.get("market_group_id")),
                    "published": _to_bool(rec.get("published")),
                    "volume": _to_float(rec.get("volume")),
                    "icon_id": _to_int(rec.get("icon_id")),
                    "meta_group_id": _to_int(rec.get("meta_group_id")),
                }
            )
    elif member_name == "groups.json":
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            rows.append(
                {
                    "group_id": _to_int(rec.get("group_id")),
                    "name_en": _english_text(rec.get("name")),
                    "category_id": _to_int(rec.get("category_id")),
                    "published": _to_bool(rec.get("published")),
                    "icon_id": _to_int(rec.get("icon_id")),
                }
            )
    elif member_name == "categories.json":
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            rows.append(
                {
                    "category_id": _to_int(rec.get("category_id")),
                    "name_en": _english_text(rec.get("name")),
                    "published": _to_bool(rec.get("published")),
                    "icon_id": _to_int(rec.get("icon_id")),
                }
            )
    elif member_name == "market_groups.json":
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            rows.append(
                {
                    "market_group_id": _to_int(rec.get("market_group_id")),
                    "name_en": _english_text(rec.get("name")),
                    "description_en": _english_text(rec.get("description")),
                    "parent_group_id": _to_int(rec.get("parent_group_id")),
                    "has_types": _to_bool(rec.get("has_types")),
                    "icon_id": _to_int(rec.get("icon_id")),
                }
            )
    elif member_name == "regions.json":
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            rows.append(
                {
                    "region_id": _to_int(rec.get("region_id")),
                    "name_en": _english_text(rec.get("name")),
                    "description_en": _english_text(rec.get("description")),
                    "universe_id": _to_str(rec.get("universe_id")),
                    "faction_id": _to_int(rec.get("faction_id")),
                    "wormhole_class_id": _to_int(rec.get("wormhole_class_id")),
                }
            )
    elif member_name == "meta_groups.json":
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            rows.append(
                {
                    "meta_group_id": _to_int(rec.get("meta_group_id")),
                    "name_en": _english_text(rec.get("name")),
                    "description_en": _english_text(rec.get("description")),
                    "icon_id": _to_int(rec.get("icon_id")),
                }
            )
    else:
        raise ValueError(f"Unsupported dimension member: {member_name}")

    id_col = DIMENSION_SPECS[member_name][0]
    return pl.DataFrame(rows, schema=schema).sort(id_col)


def snapshot_parquet_path(snapshots_dir: Path, member_name: str, core_hash: str) -> Path:
    stem = member_name.removesuffix(".json")
    return snapshots_dir / stem / f"{core_hash}.parquet"


def _extract_archive_snapshots(
    task: tuple[str, list[tuple[str, str, str]]],
) -> int:
    """Extract requested (member, core_hash, out_path) snapshots from one .tar.xz archive."""
    archive_path_str, member_targets = task
    targets = {member: (core_hash, Path(out_str)) for member, core_hash, out_str in member_targets}
    if not targets:
        return 0

    written = 0
    seen: set[str] = set()
    with tarfile.open(archive_path_str, mode="r|xz") as archive:
        for member in archive:
            name = Path(member.name).name
            if not member.isfile() or name not in targets:
                continue
            _, out_path = targets[name]
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            with extracted:
                raw_bytes = extracted.read()
            payload = orjson.loads(raw_bytes)
            del raw_bytes

            df = _dimension_rows(name, payload)
            del payload

            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_suffix(".parquet.tmp")
            df.write_parquet(tmp_path)
            tmp_path.replace(out_path)
            del df

            written += 1
            seen.add(name)
            if len(seen) == len(targets):
                break
    return written


def extract_dimension_snapshots(
    core_change_dates_df: pl.DataFrame,
    reference_archives: dict[Any, Path],
    snapshots_dir: Path,
    *,
    members: tuple[str, ...] = DIMENSION_MEMBERS,
    max_workers: int = 8,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, int]:
    """Stage 2b: extract unique core-projected dimension snapshots to content-addressed Parquet.

    Prunes any stale Parquet files under each member's snapshot folder whose hash is no
    longer in the active core_change_dates_df worklist.
    """
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    work_df = core_change_dates_df.filter(pl.col("member").is_in(list(members)))

    active_hashes_by_member: dict[str, set[str]] = {m: set() for m in members}
    tasks_by_date: dict[str, list[tuple[str, str, str]]] = {}

    for row in work_df.iter_rows(named=True):
        member = row["member"]
        core_hash = row["core_canonical_sha256"]
        first_date = row["first_seen_date"]
        active_hashes_by_member[member].add(core_hash)
        out_path = snapshot_parquet_path(snapshots_dir, member, core_hash)
        if not out_path.is_file():
            date_iso = first_date.isoformat()
            tasks_by_date.setdefault(date_iso, []).append((member, core_hash, str(out_path)))

    extracted_count = 0
    if tasks_by_date:
        archive_tasks: list[tuple[str, list[tuple[str, str, str]]]] = []
        for date_iso in sorted(tasks_by_date):
            from datetime import date as _date

            archive_path = reference_archives[_date.fromisoformat(date_iso)]
            archive_tasks.append((str(archive_path), tasks_by_date[date_iso]))

        mp_ctx = multiprocessing.get_context("forkserver")
        completed = 0
        total = len(archive_tasks)
        with ProcessPoolExecutor(max_workers=max_workers, mp_context=mp_ctx) as executor:
            futures = [executor.submit(_extract_archive_snapshots, task) for task in archive_tasks]
            for future in as_completed(futures):
                extracted_count += future.result()
                completed += 1
                if on_progress is not None:
                    on_progress(completed, total)

    pruned_count = 0
    for member, active_hashes in active_hashes_by_member.items():
        member_dir = snapshots_dir / member.removesuffix(".json")
        if not member_dir.is_dir():
            continue
        for file_path in member_dir.glob("*.parquet"):
            if file_path.stem not in active_hashes:
                file_path.unlink()
                pruned_count += 1

    return {
        "total_unique_snapshots": work_df.height,
        "newly_extracted": extracted_count,
        "pruned_stale": pruned_count,
    }


def _preview_val(value: Any, *, max_len: int = 120) -> str | None:
    if value is None:
        return None
    text = str(value)
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


_ID_EVENTS_SCHEMA: dict[str, pl.DataType] = {
    "member": pl.String,
    "archive_date": pl.Date,
    "prev_archive_date": pl.Date,
    "event_type": pl.String,
    "entity_id": pl.Int64,
    "name_en": pl.String,
    "published": pl.Boolean,
    "is_reappearance": pl.Boolean,
}

_FIELD_CHANGES_SCHEMA: dict[str, pl.DataType] = {
    "member": pl.String,
    "archive_date": pl.Date,
    "prev_archive_date": pl.Date,
    "entity_id": pl.Int64,
    "name_en": pl.String,
    "field": pl.String,
    "transition_kind": pl.String,
    "old_value": pl.String,
    "new_value": pl.String,
}


def reconcile_dimension_transitions(
    member_hashes_df: pl.DataFrame,
    snapshots_dir: Path,
    cache_dir: Path,
    *,
    members: tuple[str, ...] = DIMENSION_MEMBERS,
    force: bool = False,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Stage 2c: serial cross-date ID lifecycle and field-change reconciliation.

    Streams at most two consecutive snapshots in memory at once and caches
    (dimension_id_events.parquet, dimension_field_changes.parquet) keyed by a
    fingerprint of the input change sequence.
    """
    id_events_path = cache_dir / "dimension_id_events.parquet"
    field_changes_path = cache_dir / "dimension_field_changes.parquet"
    meta_path = cache_dir / "dimension_transitions_meta.json"

    seq_df = (
        member_hashes_df.filter(pl.col("member").is_in(list(members)) & pl.col("is_core_change"))
        .select("member", "archive_date", "core_canonical_sha256")
        .sort("member", "archive_date")
    )
    fingerprint = hashlib.sha256(
        orjson.dumps(
            [
                (r["member"], r["archive_date"].isoformat(), r["core_canonical_sha256"])
                for r in seq_df.iter_rows(named=True)
            ]
        )
    ).hexdigest()

    if (
        not force
        and id_events_path.is_file()
        and field_changes_path.is_file()
        and meta_path.is_file()
        and orjson.loads(meta_path.read_bytes()).get("fingerprint") == fingerprint
    ):
        return pl.read_parquet(id_events_path), pl.read_parquet(field_changes_path)

    id_event_rows: list[dict[str, Any]] = []
    field_change_rows: list[dict[str, Any]] = []

    for member in members:
        id_col, schema = DIMENSION_SPECS[member]
        compare_cols = [c for c in schema if c != id_col]
        has_published = "published" in schema

        m_seq = seq_df.filter(pl.col("member") == member).to_dicts()
        if len(m_seq) < 2:
            continue

        prev_date = m_seq[0]["archive_date"]
        prev_df = pl.read_parquet(
            snapshot_parquet_path(snapshots_dir, member, m_seq[0]["core_canonical_sha256"])
        ).filter(pl.col(id_col).is_not_null())
        ever_removed_ids: set[int] = set()

        for step in m_seq[1:]:
            curr_date = step["archive_date"]
            curr_df = pl.read_parquet(
                snapshot_parquet_path(snapshots_dir, member, step["core_canonical_sha256"])
            ).filter(pl.col(id_col).is_not_null())

            # 1. Added IDs (in curr, not in prev)
            added_df = curr_df.join(prev_df.select(id_col), on=id_col, how="anti")
            for r in added_df.iter_rows(named=True):
                eid = r[id_col]
                id_event_rows.append(
                    {
                        "member": member,
                        "archive_date": curr_date,
                        "prev_archive_date": prev_date,
                        "event_type": "added",
                        "entity_id": eid,
                        "name_en": r.get("name_en"),
                        "published": r.get("published") if has_published else None,
                        "is_reappearance": eid in ever_removed_ids,
                    }
                )

            # 2. Removed IDs (in prev, not in curr)
            removed_df = prev_df.join(curr_df.select(id_col), on=id_col, how="anti")
            for r in removed_df.iter_rows(named=True):
                eid = r[id_col]
                ever_removed_ids.add(eid)
                id_event_rows.append(
                    {
                        "member": member,
                        "archive_date": curr_date,
                        "prev_archive_date": prev_date,
                        "event_type": "removed",
                        "entity_id": eid,
                        "name_en": r.get("name_en"),
                        "published": r.get("published") if has_published else None,
                        "is_reappearance": False,
                    }
                )

            # 3. Field-level mutations for overlapping IDs
            joined = prev_df.join(curr_df, on=id_col, how="inner", suffix="_new")
            for col in compare_cols:
                diff_df = joined.filter(pl.col(col).ne_missing(pl.col(f"{col}_new"))).select(
                    pl.col(id_col).alias("entity_id"),
                    pl.col("name_en_new").fill_null(pl.col("name_en")).alias("entity_name"),
                    pl.col(col).alias("old_val"),
                    pl.col(f"{col}_new").alias("new_val"),
                )
                if diff_df.height == 0:
                    continue
                for r in diff_df.iter_rows(named=True):
                    old_v = r["old_val"]
                    new_v = r["new_val"]
                    if old_v is None and new_v is not None:
                        kind = "null_to_val"
                    elif old_v is not None and new_v is None:
                        kind = "val_to_null"
                    else:
                        kind = "val_changed"
                    field_change_rows.append(
                        {
                            "member": member,
                            "archive_date": curr_date,
                            "prev_archive_date": prev_date,
                            "entity_id": r["entity_id"],
                            "name_en": r["entity_name"],
                            "field": col,
                            "transition_kind": kind,
                            "old_value": _preview_val(old_v),
                            "new_value": _preview_val(new_v),
                        }
                    )

            prev_date = curr_date
            prev_df = curr_df

    id_events_df = pl.DataFrame(id_event_rows, schema=_ID_EVENTS_SCHEMA).sort("member", "archive_date", "entity_id")
    field_changes_df = pl.DataFrame(field_change_rows, schema=_FIELD_CHANGES_SCHEMA).sort(
        "member", "archive_date", "field", "entity_id"
    )

    tmp_id = id_events_path.with_suffix(".parquet.tmp")
    id_events_df.write_parquet(tmp_id)
    tmp_id.replace(id_events_path)

    tmp_fc = field_changes_path.with_suffix(".parquet.tmp")
    field_changes_df.write_parquet(tmp_fc)
    tmp_fc.replace(field_changes_path)

    meta_path.write_bytes(orjson.dumps({"fingerprint": fingerprint}))
    return id_events_df, field_changes_df


_BP_ACTIVITIES_SCHEMA: dict[str, pl.DataType] = {
    "blueprint_type_id": pl.Int64,
    "max_production_limit": pl.Int64,
    "has_manufacturing": pl.Boolean,
    "manufacturing_time": pl.Int64,
    "material_count": pl.Int64,
    "product_count": pl.Int64,
}

_BP_MATERIALS_SCHEMA: dict[str, pl.DataType] = {
    "blueprint_type_id": pl.Int64,
    "material_type_id": pl.Int64,
    "quantity": pl.Int64,
}

_BP_PRODUCTS_SCHEMA: dict[str, pl.DataType] = {
    "blueprint_type_id": pl.Int64,
    "product_type_id": pl.Int64,
    "quantity": pl.Int64,
}


def blueprint_snapshot_dir(snapshots_dir: Path, core_hash: str) -> Path:
    return snapshots_dir / "blueprints" / core_hash


def _blueprint_tables(
    payload: dict[str, Any],
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    activity_rows: list[dict[str, Any]] = []
    material_rows: list[dict[str, Any]] = []
    product_rows: list[dict[str, Any]] = []

    for rec in payload.values():
        if not isinstance(rec, dict):
            continue
        bp_id = _to_int(rec.get("blueprint_type_id"))
        max_limit = _to_int(rec.get("max_production_limit"))
        activities = rec.get("activities")
        mfg = activities.get("manufacturing") if isinstance(activities, dict) else None
        has_mfg = isinstance(mfg, dict)

        if has_mfg:
            mfg_time = _to_int(mfg.get("time"))
            mats = _normalize_item_quantities(mfg.get("materials"))
            prods = _normalize_item_quantities(mfg.get("products"))
            for mat_id, qty in mats:
                material_rows.append(
                    {
                        "blueprint_type_id": bp_id,
                        "material_type_id": _to_int(mat_id),
                        "quantity": _to_int(qty),
                    }
                )
            for prod_id, qty in prods:
                product_rows.append(
                    {
                        "blueprint_type_id": bp_id,
                        "product_type_id": _to_int(prod_id),
                        "quantity": _to_int(qty),
                    }
                )
            mat_count = len(mats)
            prod_count = len(prods)
        else:
            mfg_time = None
            mat_count = 0
            prod_count = 0

        activity_rows.append(
            {
                "blueprint_type_id": bp_id,
                "max_production_limit": max_limit,
                "has_manufacturing": has_mfg,
                "manufacturing_time": mfg_time,
                "material_count": mat_count,
                "product_count": prod_count,
            }
        )

    return (
        pl.DataFrame(activity_rows, schema=_BP_ACTIVITIES_SCHEMA).sort("blueprint_type_id"),
        pl.DataFrame(material_rows, schema=_BP_MATERIALS_SCHEMA).sort("blueprint_type_id", "material_type_id"),
        pl.DataFrame(product_rows, schema=_BP_PRODUCTS_SCHEMA).sort("blueprint_type_id", "product_type_id"),
    )


def _extract_single_blueprint_snapshot(task: tuple[str, str]) -> int:
    archive_path_str, out_dir_str = task
    out_dir = Path(out_dir_str)
    with tarfile.open(archive_path_str, mode="r|xz") as archive:
        for member in archive:
            if not member.isfile() or Path(member.name).name != "blueprints.json":
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                return 0
            with extracted:
                payload = orjson.loads(extracted.read())
            act_df, mat_df, prod_df = _blueprint_tables(payload)
            del payload

            out_dir.mkdir(parents=True, exist_ok=True)
            for fname, df in (
                ("activities.parquet", act_df),
                ("materials.parquet", mat_df),
                ("products.parquet", prod_df),
            ):
                target = out_dir / fname
                tmp = target.with_suffix(".parquet.tmp")
                df.write_parquet(tmp)
                tmp.replace(target)
            return 1
    return 0


def extract_blueprint_snapshots(
    core_change_dates_df: pl.DataFrame,
    reference_archives: dict[Any, Path],
    snapshots_dir: Path,
    *,
    max_workers: int = 8,
) -> dict[str, int]:
    """Stage 2b for blueprints.json: extract normalized manufacturing Parquet snapshots."""
    bp_root = snapshots_dir / "blueprints"
    bp_root.mkdir(parents=True, exist_ok=True)
    work_df = core_change_dates_df.filter(pl.col("member") == "blueprints.json")

    active_hashes: set[str] = set()
    tasks: list[tuple[str, str]] = []
    for row in work_df.iter_rows(named=True):
        core_hash = row["core_canonical_sha256"]
        active_hashes.add(core_hash)
        out_dir = blueprint_snapshot_dir(snapshots_dir, core_hash)
        if not all((out_dir / f).is_file() for f in ("activities.parquet", "materials.parquet", "products.parquet")):
            tasks.append((str(reference_archives[row["first_seen_date"]]), str(out_dir)))

    extracted = 0
    if tasks:
        mp_ctx = multiprocessing.get_context("forkserver")
        with ProcessPoolExecutor(max_workers=min(max_workers, len(tasks)), mp_context=mp_ctx) as executor:
            for n in executor.map(_extract_single_blueprint_snapshot, tasks):
                extracted += n

    pruned = 0
    for child in bp_root.iterdir():
        if child.is_dir() and child.name not in active_hashes:
            for sub in child.glob("*"):
                sub.unlink()
            child.rmdir()
            pruned += 1

    return {
        "total_unique_snapshots": work_df.height,
        "newly_extracted": extracted,
        "pruned_stale": pruned,
    }


_BP_ACTIVITY_EVENTS_SCHEMA: dict[str, pl.DataType] = {
    "archive_date": pl.Date,
    "prev_archive_date": pl.Date,
    "blueprint_type_id": pl.Int64,
    "event_type": pl.String,
    "old_value": pl.String,
    "new_value": pl.String,
}

_BP_RECIPE_EVENTS_SCHEMA: dict[str, pl.DataType] = {
    "archive_date": pl.Date,
    "prev_archive_date": pl.Date,
    "blueprint_type_id": pl.Int64,
    "component_role": pl.String,
    "item_type_id": pl.Int64,
    "event_type": pl.String,
    "old_quantity": pl.Int64,
    "new_quantity": pl.Int64,
    "qty_delta": pl.Int64,
    "qty_pct_change": pl.Float64,
}


def reconcile_blueprint_transitions(
    member_hashes_df: pl.DataFrame,
    snapshots_dir: Path,
    cache_dir: Path,
    *,
    force: bool = False,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Stage 2c for blueprints.json: serial cross-date manufacturing activity & recipe diffs."""
    act_events_path = cache_dir / "blueprint_activity_events.parquet"
    rec_events_path = cache_dir / "blueprint_recipe_events.parquet"
    meta_path = cache_dir / "blueprint_transitions_meta.json"

    seq_df = (
        member_hashes_df.filter((pl.col("member") == "blueprints.json") & pl.col("is_core_change"))
        .select("archive_date", "core_canonical_sha256")
        .sort("archive_date")
    )
    fingerprint = hashlib.sha256(
        orjson.dumps(
            [(r["archive_date"].isoformat(), r["core_canonical_sha256"]) for r in seq_df.iter_rows(named=True)]
        )
    ).hexdigest()

    if (
        not force
        and act_events_path.is_file()
        and rec_events_path.is_file()
        and meta_path.is_file()
        and orjson.loads(meta_path.read_bytes()).get("fingerprint") == fingerprint
    ):
        return pl.read_parquet(act_events_path), pl.read_parquet(rec_events_path)

    m_seq = seq_df.to_dicts()
    if len(m_seq) < 2:
        return pl.DataFrame(schema=_BP_ACTIVITY_EVENTS_SCHEMA), pl.DataFrame(schema=_BP_RECIPE_EVENTS_SCHEMA)

    def _load_bp(core_hash: str) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
        d = blueprint_snapshot_dir(snapshots_dir, core_hash)
        return (
            pl.read_parquet(d / "activities.parquet"),
            pl.read_parquet(d / "materials.parquet"),
            pl.read_parquet(d / "products.parquet"),
        )

    act_rows: list[dict[str, Any]] = []
    rec_rows: list[dict[str, Any]] = []

    prev_date = m_seq[0]["archive_date"]
    prev_act, prev_mat, prev_prod = _load_bp(m_seq[0]["core_canonical_sha256"])

    for step in m_seq[1:]:
        curr_date = step["archive_date"]
        curr_act, curr_mat, curr_prod = _load_bp(step["core_canonical_sha256"])

        # 1. Blueprint-level additions & removals
        for r in curr_act.join(prev_act.select("blueprint_type_id"), on="blueprint_type_id", how="anti").iter_rows(
            named=True
        ):
            act_rows.append(
                {
                    "archive_date": curr_date,
                    "prev_archive_date": prev_date,
                    "blueprint_type_id": r["blueprint_type_id"],
                    "event_type": "blueprint_added",
                    "old_value": None,
                    "new_value": f"has_mfg={r['has_manufacturing']}",
                }
            )
        for r in prev_act.join(curr_act.select("blueprint_type_id"), on="blueprint_type_id", how="anti").iter_rows(
            named=True
        ):
            act_rows.append(
                {
                    "archive_date": curr_date,
                    "prev_archive_date": prev_date,
                    "blueprint_type_id": r["blueprint_type_id"],
                    "event_type": "blueprint_removed",
                    "old_value": f"has_mfg={r['has_manufacturing']}",
                    "new_value": None,
                }
            )

        # 2. Overlapping blueprint activity changes
        joined_act = prev_act.join(curr_act, on="blueprint_type_id", how="inner", suffix="_new")
        for r in joined_act.filter(pl.col("has_manufacturing") != pl.col("has_manufacturing_new")).iter_rows(
            named=True
        ):
            act_rows.append(
                {
                    "archive_date": curr_date,
                    "prev_archive_date": prev_date,
                    "blueprint_type_id": r["blueprint_type_id"],
                    "event_type": "mfg_added" if r["has_manufacturing_new"] else "mfg_removed",
                    "old_value": str(r["has_manufacturing"]),
                    "new_value": str(r["has_manufacturing_new"]),
                }
            )
        for r in joined_act.filter(
            pl.col("has_manufacturing")
            & pl.col("has_manufacturing_new")
            & pl.col("manufacturing_time").ne_missing(pl.col("manufacturing_time_new"))
        ).iter_rows(named=True):
            act_rows.append(
                {
                    "archive_date": curr_date,
                    "prev_archive_date": prev_date,
                    "blueprint_type_id": r["blueprint_type_id"],
                    "event_type": "time_changed",
                    "old_value": str(r["manufacturing_time"]),
                    "new_value": str(r["manufacturing_time_new"]),
                }
            )
        for r in joined_act.filter(
            pl.col("max_production_limit").ne_missing(pl.col("max_production_limit_new"))
        ).iter_rows(named=True):
            act_rows.append(
                {
                    "archive_date": curr_date,
                    "prev_archive_date": prev_date,
                    "blueprint_type_id": r["blueprint_type_id"],
                    "event_type": "max_limit_changed",
                    "old_value": str(r["max_production_limit"]),
                    "new_value": str(r["max_production_limit_new"]),
                }
            )

        # 3. Material & product recipe diffs for overlapping manufacturing blueprints
        common_mfg_ids = joined_act.filter(pl.col("has_manufacturing") & pl.col("has_manufacturing_new")).select(
            "blueprint_type_id"
        )

        for role, item_col, p_df, c_df in (
            ("material", "material_type_id", prev_mat, curr_mat),
            ("product", "product_type_id", prev_prod, curr_prod),
        ):
            p_sub = p_df.join(common_mfg_ids, on="blueprint_type_id", how="inner")
            c_sub = c_df.join(common_mfg_ids, on="blueprint_type_id", how="inner")
            full_j = p_sub.join(c_sub, on=["blueprint_type_id", item_col], how="full", coalesce=True, suffix="_new")
            diffs = full_j.filter(pl.col("quantity").ne_missing(pl.col("quantity_new")))
            for r in diffs.iter_rows(named=True):
                old_q = r["quantity"]
                new_q = r["quantity_new"]
                if old_q is None:
                    ev_type = "added"
                    delta = new_q
                    pct = None
                elif new_q is None:
                    ev_type = "removed"
                    delta = -old_q
                    pct = -100.0
                else:
                    ev_type = "quantity_changed"
                    delta = new_q - old_q
                    pct = round(100.0 * (new_q - old_q) / old_q, 2) if old_q else None
                rec_rows.append(
                    {
                        "archive_date": curr_date,
                        "prev_archive_date": prev_date,
                        "blueprint_type_id": r["blueprint_type_id"],
                        "component_role": role,
                        "item_type_id": r[item_col],
                        "event_type": ev_type,
                        "old_quantity": old_q,
                        "new_quantity": new_q,
                        "qty_delta": delta,
                        "qty_pct_change": pct,
                    }
                )

        prev_date = curr_date
        prev_act, prev_mat, prev_prod = curr_act, curr_mat, curr_prod

    act_events_df = pl.DataFrame(act_rows, schema=_BP_ACTIVITY_EVENTS_SCHEMA).sort(
        "archive_date", "event_type", "blueprint_type_id"
    )
    rec_events_df = pl.DataFrame(rec_rows, schema=_BP_RECIPE_EVENTS_SCHEMA).sort(
        "archive_date", "blueprint_type_id", "component_role", "item_type_id"
    )

    tmp_a = act_events_path.with_suffix(".parquet.tmp")
    act_events_df.write_parquet(tmp_a)
    tmp_a.replace(act_events_path)

    tmp_r = rec_events_path.with_suffix(".parquet.tmp")
    rec_events_df.write_parquet(tmp_r)
    tmp_r.replace(rec_events_path)

    meta_path.write_bytes(orjson.dumps({"fingerprint": fingerprint}))
    return act_events_df, rec_events_df
