import marimo

__generated_with = "0.26.0"
app = marimo.App(width="columns")


@app.cell
def _(alt, archive_coverage_df, mo, pl):
    _first_date = archive_coverage_df["archive_date"].min()
    _last_date = archive_coverage_df["archive_date"].max()
    _calendar_months_df = (
        pl.DataFrame({"calendar_date": pl.date_range(_first_date, _last_date, "1d", eager=True)})
        .with_columns(pl.col("calendar_date").dt.truncate("1mo").alias("month"))
        .group_by("month")
        .agg(pl.len().alias("calendar_days"))
    )

    _monthly_cadence_df = (
        archive_coverage_df.with_columns(pl.col("archive_date").dt.truncate("1mo").alias("month"))
        .group_by("month")
        .agg(pl.len().alias("archives_published"))
        .join(_calendar_months_df, on="month", how="right")
        .with_columns(pl.col("archives_published").fill_null(0))
        .with_columns((pl.col("archives_published") / pl.col("calendar_days")).alias("pct_calendar_days"))
        .sort("month")
    )

    _cadence = (
        alt.Chart(_monthly_cadence_df)
        .mark_bar()
        .encode(
            x=alt.X("yearmonth(month):O", title=None, axis=alt.Axis(labelAngle=-45)),
            y=alt.Y("archives_published:Q", title="Archives Published"),
            color=alt.Color(
                "pct_calendar_days:Q",
                title="% of Month Published",
                scale=alt.Scale(scheme="blues", domain=[0, 1]),
                legend=alt.Legend(format=".0%"),
            ),
            tooltip=[
                alt.Tooltip("yearmonth(month):T", title="Month"),
                alt.Tooltip("archives_published:Q", title="Archives Published"),
                alt.Tooltip("calendar_days:Q", title="Calendar Days in Span"),
                alt.Tooltip("pct_calendar_days:Q", title="Share of Days Published", format=".1%"),
            ],
        )
        .properties(
            width="container",
            height=200,
            title="Everef Reference Archive Publishing Cadence (Archives per Month)",
        )
    )

    archive_cadence_chart = mo.ui.altair_chart(_cadence)
    return (archive_cadence_chart,)


@app.cell
def _(alt, archive_gaps_df, mo):
    _gaps = (
        alt.Chart(archive_gaps_df)
        .mark_bar(size=4)
        .encode(
            x=alt.X("archive_date:T", title="Resume Date"),
            y=alt.Y("gap_days:Q", title="Missing Days"),
            tooltip=[
                alt.Tooltip("prev_archive_date:T", title="Last Archive Before Gap"),
                alt.Tooltip("archive_date:T", title="Next Archive"),
                alt.Tooltip("gap_days:Q", title="Missing Days"),
            ],
        )
        .properties(
            width="container",
            height=160,
            title="Missing-Day Gaps Between Consecutive Published Archives",
        )
    )

    archive_gaps_chart = mo.ui.altair_chart(_gaps)
    return (archive_gaps_chart,)


@app.cell
def _(alt, member_churn_summary_df, mo, pl):
    _member_order = member_churn_summary_df["member"].to_list()
    _stage_order = ["Downloaded Archives", "Unique Full-Canonical", "Unique Core-Projected"]

    _counts_long_df = member_churn_summary_df.select(
        "member",
        pl.col("archives_present").alias("Downloaded Archives"),
        pl.col("unique_full_canonical").alias("Unique Full-Canonical"),
        pl.col("unique_core").alias("Unique Core-Projected"),
    ).unpivot(index="member", variable_name="stage", value_name="count")

    _counts_spec = (
        alt.Chart(_counts_long_df)
        .mark_bar()
        .encode(
            y=alt.Y("member:N", sort=_member_order, title="Member"),
            yOffset=alt.YOffset("stage:N", sort=_stage_order),
            x=alt.X("count:Q", title="Number of Archive Versions"),
            color=alt.Color(
                "stage:N",
                sort=_stage_order,
                title="Deduplication Stage",
                scale=alt.Scale(
                    domain=_stage_order,
                    range=["#64748b", "#3b82f6", "#10b981"],
                ),
            ),
            tooltip=[
                alt.Tooltip("member:N", title="Member"),
                alt.Tooltip("stage:N", title="Stage"),
                alt.Tooltip("count:Q", title="Versions"),
            ],
        )
        .properties(
            width="container",
            height=260,
            title="Archive Deduplication: Downloaded vs Full-Canonical vs Core-Projected Versions",
        )
    )

    churn_counts_chart = mo.ui.altair_chart(_counts_spec)
    return (churn_counts_chart,)


@app.cell
def _(alt, member_churn_summary_df, member_hashes_df, mo, pl):
    _member_order = member_churn_summary_df["member"].to_list()
    _monthly_core_changes_df = (
        member_hashes_df.filter(pl.col("is_core_change"))
        .with_columns(pl.col("archive_date").dt.truncate("1mo").alias("month"))
        .group_by("month", "member")
        .agg(pl.len().alias("core_changes"))
        .sort("month", "member")
    )

    _timeline_spec = (
        alt.Chart(_monthly_core_changes_df)
        .mark_bar()
        .encode(
            x=alt.X("yearmonth(month):O", title=None, axis=alt.Axis(labelAngle=-45)),
            y=alt.Y("core_changes:Q", title="Core-Schema Change Events"),
            color=alt.Color("member:N", sort=_member_order, title="Member"),
            tooltip=[
                alt.Tooltip("yearmonth(month):T", title="Month"),
                alt.Tooltip("member:N", title="Member"),
                alt.Tooltip("core_changes:Q", title="Core Change Events"),
            ],
        )
        .properties(
            width="container",
            height=240,
            title="Monthly Core-Field Change Events Across Tracked Reference Members",
        )
    )

    churn_timeline_chart = mo.ui.altair_chart(_timeline_spec)
    return (churn_timeline_chart,)


@app.cell
def _(alt, dim_field_changes_df, mo, pl):
    _pub_monthly_df = (
        dim_field_changes_df.filter((pl.col("member") == "types.json") & (pl.col("field") == "published"))
        .with_columns(
            pl.col("archive_date").dt.truncate("1mo").alias("month"),
            pl.when(pl.col("new_value") == "True")
            .then(pl.lit("Published (False → True)"))
            .otherwise(pl.lit("Unpublished (True → False)"))
            .alias("direction"),
        )
        .group_by("month", "direction")
        .agg(pl.len().alias("transitions"))
        .sort("month", "direction")
    )

    _pub_spec = (
        alt.Chart(_pub_monthly_df)
        .mark_bar()
        .encode(
            x=alt.X("yearmonth(month):O", title=None, axis=alt.Axis(labelAngle=-45)),
            y=alt.Y("transitions:Q", title="Type Transitions"),
            color=alt.Color(
                "direction:N",
                title="Direction",
                scale=alt.Scale(
                    domain=["Published (False → True)", "Unpublished (True → False)"],
                    range=["#10b981", "#ef4444"],
                ),
            ),
            tooltip=[
                alt.Tooltip("yearmonth(month):T", title="Month"),
                alt.Tooltip("direction:N", title="Direction"),
                alt.Tooltip("transitions:Q", title="Count"),
            ],
        )
        .properties(
            width="container",
            height=230,
            title="Monthly Publication-Status Transitions in types.json",
        )
    )

    published_flips_chart = mo.ui.altair_chart(_pub_spec)
    return (published_flips_chart,)


@app.cell
def _(alt, dim_field_changes_df, mo, pl):
    _field_mut_df = (
        dim_field_changes_df.filter(pl.col("transition_kind") == "val_changed")
        .group_by("member", "field")
        .agg(pl.len().alias("changes"))
        .with_columns(
            (pl.col("member").str.strip_suffix(".json") + pl.lit(".") + pl.col("field")).alias("member_field")
        )
        .sort("changes", descending=True)
        .head(15)
    )

    _mut_spec = (
        alt.Chart(_field_mut_df)
        .mark_bar()
        .encode(
            y=alt.Y("member_field:N", sort="-x", title="Dimension Field"),
            x=alt.X("changes:Q", title="Value-to-Value Mutations"),
            color=alt.Color("member:N", title="Member"),
            tooltip=[
                alt.Tooltip("member:N", title="Member"),
                alt.Tooltip("field:N", title="Field"),
                alt.Tooltip("changes:Q", title="Mutations"),
            ],
        )
        .properties(
            width="container",
            height=280,
            title="Top 15 Non-Null Field Mutations Across Dimension Snapshots",
        )
    )

    field_mutations_chart = mo.ui.altair_chart(_mut_spec)
    return (field_mutations_chart,)


@app.cell
def _(alt, mo, pl, pub_transitions_by_group_df):
    _cat_pub_df = pub_transitions_by_group_df.group_by("direction", "category_name").agg(pl.col("transitions").sum())
    _top_cats = (
        _cat_pub_df.group_by("category_name")
        .agg(pl.col("transitions").sum())
        .sort("transitions", descending=True)
        .head(10)["category_name"]
        .to_list()
    )

    _cat_pub_spec = (
        alt.Chart(_cat_pub_df.filter(pl.col("category_name").is_in(_top_cats)))
        .mark_bar()
        .encode(
            y=alt.Y("category_name:N", sort=_top_cats, title="Item Category"),
            yOffset=alt.YOffset("direction:N"),
            x=alt.X("transitions:Q", title="Publication-Status Transitions"),
            color=alt.Color(
                "direction:N",
                title="Direction",
                scale=alt.Scale(
                    domain=["Published (False → True)", "Unpublished (True → False)"],
                    range=["#10b981", "#ef4444"],
                ),
            ),
            tooltip=[
                alt.Tooltip("category_name:N", title="Category"),
                alt.Tooltip("direction:N", title="Direction"),
                alt.Tooltip("transitions:Q", title="Transitions"),
            ],
        )
        .properties(
            width="container",
            height=280,
            title="types.json Publication Transitions by Item Category and Direction",
        )
    )

    published_by_category_chart = mo.ui.altair_chart(_cat_pub_spec)
    return (published_by_category_chart,)


@app.cell(column=0)
def _(alt, bp_recipe_events_named_df, mo, pl):
    _patch_bps_df = (
        bp_recipe_events_named_df.group_by("archive_date")
        .agg(pl.col("blueprint_type_id").n_unique().alias("blueprints_changed"))
        .sort("archive_date")
        .with_columns(
            (
                pl.col("archive_date").dt.to_string("%Y-%m-%d")
                + pl.lit(" (")
                + pl.col("blueprints_changed").cast(pl.String)
                + pl.lit(" bps)")
            ).alias("patch_label")
        )
    )
    _patch_order = _patch_bps_df["patch_label"].to_list()

    _patch_waves_df = (
        bp_recipe_events_named_df.with_columns(
            (pl.col("component_role") + pl.lit(": ") + pl.col("event_type")).alias("change_kind")
        )
        .group_by("archive_date", "change_kind")
        .agg(pl.len().alias("recipe_diffs"))
        .join(_patch_bps_df, on="archive_date", how="left")
        .sort("archive_date", "change_kind")
    )

    _wave_spec = (
        alt.Chart(_patch_waves_df)
        .mark_bar()
        .encode(
            y=alt.Y("patch_label:N", sort=_patch_order, title="Patch Date (Blueprints Changed)"),
            x=alt.X("recipe_diffs:Q", title="Recipe Line-Item Diffs"),
            color=alt.Color(
                "change_kind:N",
                title="Change Type",
                scale=alt.Scale(
                    domain=[
                        "material: quantity_changed",
                        "material: removed",
                        "material: added",
                        "product: quantity_changed",
                    ],
                    range=["#3b82f6", "#ef4444", "#10b981", "#f59e0b"],
                ),
            ),
            tooltip=[
                alt.Tooltip("archive_date:T", title="Archive Date"),
                alt.Tooltip("blueprints_changed:Q", title="Distinct Blueprints"),
                alt.Tooltip("change_kind:N", title="Change Type"),
                alt.Tooltip("recipe_diffs:Q", title="Line-Item Diffs"),
            ],
        )
        .properties(
            width="container",
            height=300,
            title="Manufacturing Recipe Changes by Patch Date (Chronological)",
        )
    )

    bp_recipe_timeline_chart = mo.ui.altair_chart(_wave_spec)
    return (bp_recipe_timeline_chart,)


@app.cell(column=0)
def _(alt, bp_recipe_events_named_df, mo, pl):
    _top_bps = (
        bp_recipe_events_named_df.group_by("blueprint_name")
        .agg(pl.len().alias("total_diffs"))
        .sort("total_diffs", descending=True)
        .head(15)["blueprint_name"]
        .to_list()
    )

    _top_bp_df = (
        bp_recipe_events_named_df.filter(pl.col("blueprint_name").is_in(_top_bps))
        .group_by("blueprint_name", "event_type")
        .agg(pl.len().alias("diffs"))
    )

    _top_bp_spec = (
        alt.Chart(_top_bp_df)
        .mark_bar()
        .encode(
            y=alt.Y("blueprint_name:N", sort=_top_bps, title="Blueprint"),
            x=alt.X("diffs:Q", title="Cumulative Recipe Diffs"),
            color=alt.Color(
                "event_type:N",
                title="Event Type",
                scale=alt.Scale(
                    domain=["quantity_changed", "removed", "added"],
                    range=["#3b82f6", "#ef4444", "#10b981"],
                ),
            ),
            tooltip=[
                alt.Tooltip("blueprint_name:N", title="Blueprint"),
                alt.Tooltip("event_type:N", title="Event Type"),
                alt.Tooltip("diffs:Q", title="Diffs"),
            ],
        )
        .properties(
            width="container",
            height=300,
            title="Top 15 Blueprints by Cumulative Manufacturing Recipe Changes",
        )
    )

    bp_most_changed_chart = mo.ui.altair_chart(_top_bp_spec)
    return (bp_most_changed_chart,)


@app.cell(column=1)
def _():
    from datetime import date
    from pathlib import Path

    import altair as alt
    import marimo as mo
    import orjson
    import polars as pl

    return Path, alt, date, mo, orjson, pl


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    # Reference Data Exploration
    """)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    The `reference_data` dataset is a series of compressed archives on Everef describing every entity ID used in EVE Online.

    For this project, we track seven JSON members:
    - `types.json`: names, descriptions, and attributes of all item types
    - `groups.json`, `categories.json`, `market_groups.json`: inventory and market-browser classifications
    - `meta_groups.json`: item meta-group / Tech classifications (Tech I, Tech II, Faction, etc.)
    - `regions.json`: universe regions and metadata
    - `blueprints.json`: production recipes, including manufacturing materials and outputs

    Before finalizing the typed Parquet schemas (`#52` / `#53`), we need empirical answers to two questions:
    1. **ID & attribute stability:** Are dimension IDs ever deleted across historical extracts, or do developers retain IDs and toggle `published`? How often do modeled attributes change?
    2. **Blueprint evolution:** How often do manufacturing recipes change over time, and what structural edge cases appear across `2023`-`2026`?

    This notebook assumes the retained Everef archives already exist locally under `.local/data/originals/everef/reference-data` (populated via Airflow `backfill_references` or `eve-ingest everef references --history --local`).
    """)


@app.cell(hide_code=True)
def _(date, mo):
    repo_root = mo.notebook_location().parents[1]
    reference_archive_dir = repo_root / ".local/data/originals/everef/reference-data"
    reference_index_path = repo_root / ".local/data/state/everef/reference-data/archives.json"
    cache_dir = repo_root / "experiments/.local/cache/reference_data_exploration"
    cache_dir.mkdir(parents=True, exist_ok=True)

    reference_archives = {
        date.fromisoformat(path.name.removesuffix(".tar.xz")): path
        for path in sorted(reference_archive_dir.glob("*.tar.xz"))
    }
    if not reference_archives:
        raise FileNotFoundError(f"No dated reference archives found in {reference_archive_dir}")
    return cache_dir, reference_archives, reference_index_path


@app.cell(hide_code=True)
def _(Path, orjson):
    import tarfile

    reference_members = (
        "types.json",
        "groups.json",
        "categories.json",
        "market_groups.json",
        "regions.json",
        "blueprints.json",
        "meta_groups.json",
    )

    def read_reference_archive(archive_path, members=reference_members, *, decode=orjson.loads, member_decoders=None):
        """Read one extract. Omit missing members; pass None to read every JSON member."""
        requested = None if members is None else set(members)
        data = {}
        with tarfile.open(archive_path, mode="r|xz") as archive:
            for member in archive:
                name = Path(member.name).name
                if not member.isfile() or not name.endswith(".json"):
                    continue
                if requested is not None and name not in requested:
                    continue
                with archive.extractfile(member) as source:
                    data[name] = (member_decoders or {}).get(name, decode)(source.read())
                if requested is not None and data.keys() == requested:
                    break
        return data

    return (reference_members,)


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 1. Archive & Member Coverage

    Start with a fast metadata pass over `state/everef/reference-data/archives.json` (no decompression yet) to verify parity with the `.tar.xz` files on disk, check calendar continuity, and see when each of the seven target members first enters Everef's history.
    """)


@app.cell
def _(
    date,
    orjson,
    pl,
    reference_archives,
    reference_index_path,
    reference_members,
):
    _raw_index = orjson.loads(reference_index_path.read_bytes())["archives"]
    _archive_rows = []
    _member_date_rows = []

    for _date_key in sorted(_raw_index):
        _entry = _raw_index[_date_key]
        _archive_date = date.fromisoformat(_date_key)
        _member_set = set(_entry["members"])
        _row = {
            "archive_date": _archive_date,
            "size_mb": round(_entry["size"] / 1_000_000, 2),
            "time_basis": _entry["time_basis"],
            "member_count": len(_member_set),
            "on_disk": _archive_date in reference_archives,
        }
        for _member in reference_members:
            _row[f"has_{_member.removesuffix('.json')}"] = _member in _member_set
        _archive_rows.append(_row)
        for _member in sorted(_member_set):
            _member_date_rows.append({"archive_date": _archive_date, "member": _member})

    archive_coverage_df = (
        pl.DataFrame(_archive_rows)
        .sort("archive_date")
        .with_columns(
            (pl.col("archive_date").diff().dt.total_days().fill_null(1) - 1).alias("gap_days"),
            pl.col("archive_date").shift(1).alias("prev_archive_date"),
        )
    )

    archive_members_df = pl.DataFrame(_member_date_rows)

    archive_gaps_df = (
        archive_coverage_df.filter(pl.col("gap_days") > 0)
        .select("prev_archive_date", "archive_date", "gap_days")
        .sort("gap_days", descending=True)
    )
    return archive_coverage_df, archive_gaps_df, archive_members_df


@app.cell
def _(archive_coverage_df, archive_members_df, pl, reference_members):
    _all_dates = archive_coverage_df["archive_date"].to_list()
    _date_to_idx = {_d: _i for _i, _d in enumerate(_all_dates)}
    _total_archives = archive_coverage_df.height
    _tracked_set = set(reference_members)

    member_coverage_df = (
        archive_members_df.group_by("member")
        .agg(
            pl.len().alias("archives_present"),
            pl.col("archive_date").min().alias("first_date"),
            pl.col("archive_date").max().alias("last_date"),
        )
        .with_columns(
            (_total_archives - pl.col("first_date").replace_strict(_date_to_idx)).alias("_archives_since_first"),
            pl.col("member").is_in(_tracked_set).alias("in_scope"),
        )
        .with_columns(
            (pl.col("_archives_since_first") - pl.col("archives_present")).alias("dropped_after_first"),
        )
        .select("member", "in_scope", "first_date", "last_date", "archives_present", "dropped_after_first")
        .sort("first_date", "in_scope", "member", descending=[False, True, False])
    )

    member_coverage_df
    return (member_coverage_df,)


@app.cell(hide_code=True)
def _(archive_cadence_chart):
    archive_cadence_chart


@app.cell(hide_code=True)
def _(archive_gaps_chart):
    archive_gaps_chart


@app.cell
def _(archive_coverage_df):
    archive_coverage_df


@app.cell(hide_code=True)
def _(
    archive_coverage_df,
    archive_gaps_df,
    member_coverage_df,
    mo,
    reference_archives,
):
    _span_days = (archive_coverage_df["archive_date"].max() - archive_coverage_df["archive_date"].min()).days + 1
    _missing_days = _span_days - archive_coverage_df.height
    _missing_on_disk = int((~archive_coverage_df["on_disk"]).sum())
    _extra_on_disk = len(reference_archives) - archive_coverage_df.height
    _longest = archive_gaps_df.row(0, named=True)
    _ever_dropped = int((member_coverage_df["dropped_after_first"] > 0).sum())

    mo.md(
        f"""
    **Section 1 takeaways:**
    - **Index/disk parity:** `{archive_coverage_df.height}` published archives downloaded (`{archive_coverage_df["archive_date"].min()}` to `{archive_coverage_df["archive_date"].max()}`), `{_missing_on_disk}` indexed-but-missing on disk, `{_extra_on_disk}` unindexed on disk.
    - **Strictly monotonic member coverage:** `{_ever_dropped}` of `{member_coverage_df.height}` members ever disappeared after their first appearance. Our 7 tracked members rolled out in 2023 (`types.json` `2023-04-29` → `groups`/`categories`/`market_groups` `2023-05-29` → `meta_groups` `2023-06-11` → `blueprints` `2023-06-18` → `regions` `2023-10-02`) and appear in **100%** of subsequent archives.
    - **Publishing cadence & gaps:** `{_missing_days}` of `{_span_days}` calendar days have no published archive across `{archive_gaps_df.height}` gaps (longest: `{_longest["gap_days"]}` days, `{_longest["prev_archive_date"]}` → `{_longest["archive_date"]}`). Notice the publishing cadence shift starting in **Dec 2025** (~24-28 archives/month in 2024-Nov 2025 vs ~12-18 archives/month from Dec 2025 onward). Cross-checking all 18 Everef Deep Archive torrent manifests (`00`-`17`, 899 archives through `2026-10-14`) confirms zero missing dates were offloaded to Deep Archive—these gaps reflect Everef publishing cadence.
    """
    )


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 2. Member Churn & Deduplication Analysis

    **Why hash before extracting?** Uncompressed `types.json` alone is ~254 MB per archive (~230 GB across 907 days), so loading every archive into memory at once would OOM and writing raw JSON copies to disk would waste space. Hashing first lets us:
    - **Prune duplicates before Stage 2b:** identify the minimal set of archive dates where a member actually changed so we only extract unique snapshots into compact Parquet.
    - **Separate upstream noise from analytical changes:** distinguish raw JSON key-order/formatting drift and non-English localization or reverse-index (`type_ids` / `group_ids`) churn from real changes to our modeled columns and manufacturing recipes—directly informing our `#53` storage deduplication strategy.

    In **Stage 2a**, we stream each downloaded `.tar.xz` once in parallel (early-stopping as soon as its tracked members are read, skipping ~375 MB of unused universe files like `moons.json` and `planets.json`) and compute three SHA-256 hashes per member:
    1. **`raw_sha256`** — raw JSON bytes directly from the tarball.
    2. **`full_canonical_sha256`** — full JSON re-serialized with sorted keys (`orjson.OPT_SORT_KEYS`).
    3. **`core_canonical_sha256`** — canonical hash of only our modeled core fields.

    Results persist incrementally to `experiments/.local/cache/reference_data_exploration/member_hashes.parquet` so re-runs skip already-scanned dates.
    """)


@app.cell(hide_code=True)
def _(
    cache_dir,
    date,
    orjson,
    pl,
    reference_archives,
    reference_index_path,
    reference_members,
):
    import reference_scan

    _hash_cache_path = cache_dir / "member_hashes.parquet"
    _raw_index = orjson.loads(reference_index_path.read_bytes())["archives"]
    _tracked_set = set(reference_members)
    _scan_tasks = [
        (
            _date_key,
            str(reference_archives[date.fromisoformat(_date_key)]),
            tuple(sorted(_tracked_set & set(_raw_index[_date_key]["members"]))),
        )
        for _date_key in sorted(_raw_index)
    ]

    _raw_hashes_df = reference_scan.scan_member_hashes(
        _scan_tasks,
        _hash_cache_path,
        max_workers=8,
        checkpoint_every=100,
    )

    member_hashes_df = (
        _raw_hashes_df.sort("member", "archive_date")
        .with_columns(
            (pl.col("raw_sha256") != pl.col("raw_sha256").shift(1).over("member"))
            .fill_null(True)
            .alias("is_raw_change"),
            (pl.col("full_canonical_sha256") != pl.col("full_canonical_sha256").shift(1).over("member"))
            .fill_null(True)
            .alias("is_full_change"),
            (pl.col("core_canonical_sha256") != pl.col("core_canonical_sha256").shift(1).over("member"))
            .fill_null(True)
            .alias("is_core_change"),
        )
        .with_columns(
            pl.col("is_core_change").cum_sum().over("member").alias("core_seq_num"),
        )
    )
    return member_hashes_df, reference_scan


@app.cell(hide_code=True)
def _(member_hashes_df, pl):
    member_churn_summary_df = (
        member_hashes_df.group_by("member")
        .agg(
            pl.len().alias("archives_present"),
            pl.col("raw_sha256").n_unique().alias("unique_raw"),
            pl.col("full_canonical_sha256").n_unique().alias("unique_full_canonical"),
            pl.col("core_canonical_sha256").n_unique().alias("unique_core"),
            pl.col("is_full_change").sum().alias("full_change_events"),
            pl.col("is_core_change").sum().alias("core_change_events"),
            (pl.col("uncompressed_bytes").max() / 1_000_000).round(2).alias("max_mb"),
        )
        .with_columns(
            (pl.col("archives_present") - pl.col("unique_core")).alias("pruned_duplicates"),
            (100.0 * (1.0 - pl.col("unique_core") / pl.col("archives_present"))).round(1).alias("core_pruned_pct"),
        )
        .sort("unique_core", descending=True)
    )

    core_change_dates_df = (
        member_hashes_df.sort("archive_date")
        .group_by("member", "core_canonical_sha256")
        .agg(
            pl.col("archive_date").min().alias("first_seen_date"),
            pl.col("archive_date").max().alias("last_seen_date"),
            pl.len().alias("archive_days_with_hash"),
            pl.col("record_count").first().alias("record_count"),
        )
        .sort("member", "first_seen_date")
    )

    member_churn_summary_df
    return core_change_dates_df, member_churn_summary_df


@app.cell(hide_code=True)
def _(churn_counts_chart):
    churn_counts_chart


@app.cell(hide_code=True)
def _(churn_timeline_chart):
    churn_timeline_chart


@app.cell(hide_code=True)
def _(
    archive_coverage_df,
    core_change_dates_df,
    member_churn_summary_df,
    member_hashes_df,
    mo,
    pl,
):
    _raw_vs_full_drifts = (
        member_hashes_df.group_by("member", "full_canonical_sha256")
        .agg(pl.col("raw_sha256").n_unique().alias("raw_variants"))
        .filter(pl.col("raw_variants") > 1)
        .height
    )
    _types_row = member_churn_summary_df.filter(pl.col("member") == "types.json").row(0, named=True)
    _bp_row = member_churn_summary_df.filter(pl.col("member") == "blueprints.json").row(0, named=True)
    _stage2b_snapshots = core_change_dates_df.height
    _stage2b_dates = core_change_dates_df["first_seen_date"].n_unique()
    _reversions_df = member_churn_summary_df.filter(pl.col("core_change_events") > pl.col("unique_core"))
    _reversion_members = ", ".join(f"`{m}`" for m in _reversions_df["member"].to_list())

    mo.md(
        f"""
    **Section 2 takeaways:**
    - **Canonicalization mattered:** `{_raw_vs_full_drifts}` identical canonical JSON payloads had multiple raw byte representations (key-order / formatting drift), including `10` in `blueprints.json` (`{_bp_row["unique_raw"]}` raw → `{_bp_row["unique_full_canonical"]}` canonical).
    - **Massive deduplication from core projection:** Stripping non-English locales and reverse-index arrays (`type_ids`, `group_ids`) prunes **`{_types_row["pruned_duplicates"]}` of `{_types_row["archives_present"]}` `types.json` files (`{_types_row["core_pruned_pct"]}%`)**, **`{_bp_row["core_pruned_pct"]}%` of `blueprints.json`** (only `{_bp_row["unique_core"]}` unique manufacturing snapshots over 3.5 years), and **95%-99.8%** of `groups`, `regions`, `categories`, and `meta_groups`.
    - **Reversions detected:** Members where `core_change_events > unique_core` ({_reversion_members}) reverted at least once back to an earlier exact core state—worth checking in Stage 2c.
    - **Minimal Stage 2b worklist:** Extracting every unique core version across all 7 members requires only **`{_stage2b_snapshots}`** `(member, core_hash)` Parquet snapshots pulled from **`{_stage2b_dates}` / `{archive_coverage_df.height}`** archive dates (skipping the other `{archive_coverage_df.height - _stage2b_dates}` completely unchanged dates).
    """
    )


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 3. Dimension ID Stability & Publication Transitions

    **Why stage 2b → 2c instead of loading all archives?** Stage 2a showed that across all 6 dimension members (`types`, `groups`, `categories`, `market_groups`, `regions`, `meta_groups`), only **`442` unique core snapshots** exist across `326` dates (pruning `653` duplicate/noise `types.json` files).
    - **Stage 2b (parallel):** Extract only those `442` unique core versions into compact content-addressed Parquet files under `experiments/.local/cache/reference_data_exploration/snapshots/{member}/{core_hash}.parquet` (~373 MB total vs ~230 GB raw JSON) and prune any stale cache files.
    - **Stage 2c (serial):** Stream at most two consecutive snapshots in memory at once to track every ID addition, deletion, reappearance, `published` flip, and attribute mutation across 2023-2026.
    """)


@app.cell(hide_code=True)
def _(
    cache_dir,
    core_change_dates_df,
    member_hashes_df,
    reference_archives,
    reference_scan,
):
    _snapshots_dir = cache_dir / "snapshots"
    reference_scan.extract_dimension_snapshots(
        core_change_dates_df,
        reference_archives,
        _snapshots_dir,
        max_workers=8,
    )
    dim_id_events_df, dim_field_changes_df = reference_scan.reconcile_dimension_transitions(
        member_hashes_df,
        _snapshots_dir,
        cache_dir,
    )
    return dim_field_changes_df, dim_id_events_df


@app.cell(hide_code=True)
def _(
    cache_dir,
    dim_field_changes_df,
    dim_id_events_df,
    member_hashes_df,
    pl,
    reference_scan,
):
    _latest_hashes = (
        member_hashes_df.filter(pl.col("member").is_in(list(reference_scan.DIMENSION_MEMBERS)))
        .sort("archive_date")
        .group_by("member")
        .last()
    )
    _latest_id_sets = {}
    for _row in _latest_hashes.iter_rows(named=True):
        _m = _row["member"]
        _id_col = reference_scan.DIMENSION_SPECS[_m][0]
        _p = reference_scan.snapshot_parquet_path(cache_dir / "snapshots", _m, _row["core_canonical_sha256"])
        _latest_id_sets[_m] = set(pl.read_parquet(_p, columns=[_id_col])[_id_col].drop_nulls().to_list())

    _pub_df = dim_field_changes_df.filter(pl.col("field") == "published")
    _rows = []
    for _m in reference_scan.DIMENSION_MEMBERS:
        _ev = dim_id_events_df.filter(pl.col("member") == _m)
        _rem_ids = set(_ev.filter(pl.col("event_type") == "removed")["entity_id"].drop_nulls().to_list())
        _perm_del = len(_rem_ids - _latest_id_sets[_m])
        _mpub = _pub_df.filter(pl.col("member") == _m)
        _reversals = _mpub.group_by("entity_id").len().filter(pl.col("len") >= 2).height if _mpub.height > 0 else 0
        _rows.append(
            {
                "member": _m,
                "ids_added": _ev.filter((pl.col("event_type") == "added") & (~pl.col("is_reappearance"))).height,
                "ids_removed": _ev.filter(pl.col("event_type") == "removed").height,
                "reappearances": _ev.filter(pl.col("is_reappearance")).height,
                "permanently_deleted": _perm_del,
                "pub_true_to_false": _mpub.filter(pl.col("old_value") == "True").height,
                "pub_false_to_true": _mpub.filter(pl.col("old_value") == "False").height,
                "pub_reversals": _reversals,
                "val_changed_events": dim_field_changes_df.filter(
                    (pl.col("member") == _m) & (pl.col("transition_kind") == "val_changed")
                ).height,
            }
        )

    dim_stability_summary_df = pl.DataFrame(_rows).sort("ids_added", descending=True)
    dim_stability_summary_df
    return (dim_stability_summary_df,)


@app.cell(hide_code=True)
def _(published_flips_chart):
    published_flips_chart


@app.cell(hide_code=True)
def _(field_mutations_chart):
    field_mutations_chart


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 3.1 Permanently Deleted IDs

    Only **12** IDs across all six dimensions were permanently removed over 3.5 years:
    - **11 item types on `2024-12-18`:** `8` *Shattered Paradigm* Permanent SKINs (added `2024-10-30`, `published=True`) and `3` unpublished *Mercenary Den* NPC encounter spawner beacons (added `2024-11-12`). Cross-checking local `typed/everef/market-history/*.parquet` confirms **`0` market-history rows** for any of these 11 IDs.
    - **1 market group on `2024-11-15`:** `2800` (*Drone Mutaplasmids*), an empty placeholder group (`has_types=null`) with **`0` types** pointing to it in the latest extract.
    """)


@app.cell(hide_code=True)
def _(cache_dir, date, dim_id_events_df, member_hashes_df, pl, reference_scan):
    _latest_h = member_hashes_df.sort("archive_date").group_by("member").last()

    def _snap_for(_member, _hash):
        return pl.read_parquet(reference_scan.snapshot_parquet_path(cache_dir / "snapshots", _member, _hash))

    _groups_latest = _snap_for(
        "groups.json", _latest_h.filter(pl.col("member") == "groups.json")["core_canonical_sha256"].item()
    ).select("group_id", pl.col("name_en").alias("group_name"), "category_id")
    _cats_latest = _snap_for(
        "categories.json", _latest_h.filter(pl.col("member") == "categories.json")["core_canonical_sha256"].item()
    ).select("category_id", pl.col("name_en").alias("category_name"))

    _h_types_pre = member_hashes_df.filter(
        (pl.col("member") == "types.json") & (pl.col("archive_date") == date(2024, 12, 16))
    )["core_canonical_sha256"].item()
    _del_type_events = dim_id_events_df.filter((pl.col("member") == "types.json") & (pl.col("event_type") == "removed"))
    _first_added_types = (
        dim_id_events_df.filter((pl.col("member") == "types.json") & (pl.col("event_type") == "added"))
        .group_by("entity_id")
        .agg(pl.col("archive_date").min().alias("first_added_date"))
    )

    _del_types_df = (
        _snap_for("types.json", _h_types_pre)
        .join(
            _del_type_events.select("entity_id", pl.col("archive_date").alias("removed_date")),
            left_on="type_id",
            right_on="entity_id",
            how="inner",
        )
        .join(_first_added_types, left_on="type_id", right_on="entity_id", how="left")
        .join(_groups_latest, on="group_id", how="left", suffix="_grp")
        .join(_cats_latest, left_on="category_id_grp", right_on="category_id", how="left")
        .select(
            pl.lit("types.json").alias("member"),
            pl.col("type_id").alias("entity_id"),
            "name_en",
            "category_name",
            "group_name",
            "published",
            "first_added_date",
            "removed_date",
        )
    )

    _del_mg_df = dim_id_events_df.filter(
        (pl.col("member") == "market_groups.json") & (pl.col("event_type") == "removed")
    ).select(
        "member",
        "entity_id",
        "name_en",
        pl.lit("Market Group").alias("category_name"),
        pl.lit("Empty placeholder (has_types=null)").alias("group_name"),
        pl.lit(None, dtype=pl.Boolean).alias("published"),
        pl.lit(None, dtype=pl.Date).alias("first_added_date"),
        pl.col("archive_date").alias("removed_date"),
    )

    deleted_entities_df = pl.concat([_del_types_df, _del_mg_df], how="vertical").sort("member", "entity_id")
    deleted_entities_df


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 3.2 Why Did All 13 `meta_groups.json` IDs Disappear and Reappear?

    The `13` removed + `13` reappeared meta groups were **not** a CCP removal: on **`2024-06-12`**—the day immediately after EVE's *Equinox* expansion (`2024-06-11`)—Everef emitted an empty `{}` `meta_groups.json` (`0` records) while all other six members stayed populated. All 13 records returned on `2024-06-13`.
    """)


@app.cell
def _(date, member_hashes_df, pl):
    meta_groups_outage_df = (
        member_hashes_df.filter(
            (pl.col("archive_date") >= date(2024, 6, 10)) & (pl.col("archive_date") <= date(2024, 6, 15))
        )
        .pivot(on="member", index="archive_date", values="record_count")
        .sort("archive_date")
    )
    meta_groups_outage_df


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 3.3 What Drives `types.json` `published` Flips?

    Joining `types.json` publication transitions against `groups` and `categories` shows the two directions come from completely different game-lifecycle mechanics:
    - **`True → False` (`706` unpublish events):** Overwhelmingly **expiring seasonal/limited-time items**—**76.3% (`539`)** are time-limited event *Boosters* (`Expired ... Cerebral Accelerator / Booster`), alongside expired *Special Edition Commodities* (`42`), *Expired Jump Filaments* (`32`), and `29` retired *Infrastructure Upgrade Blueprints* from the Equinox sovereignty rework.
    - **`False → True` (`481` publish events):** Overwhelmingly **pre-staged items going live**—**76.3% (`367`)** are *Personalization → Ship SKIN Design Elements* (SKINNR elements added to the SDE unpublished and released in waves), plus *Permanent SKINs* (`35`), seasonal *Commodities* (`33`), and *Infrastructure Upgrades* (`7`).
    - **Reversals (`31` types with ≥ 2 flips):** Seasonal event filaments and salvage packs (e.g. Winter Nexus / Ice Storm items) pre-staged `False`, activated `True` for the event, and deactivated/renamed `Expired ...` afterward.
    """)


@app.cell(hide_code=True)
def _(cache_dir, dim_field_changes_df, member_hashes_df, pl, reference_scan):
    _latest_h = member_hashes_df.sort("archive_date").group_by("member").last()

    def _latest_snap(_member):
        _h = _latest_h.filter(pl.col("member") == _member)["core_canonical_sha256"].item()
        return pl.read_parquet(reference_scan.snapshot_parquet_path(cache_dir / "snapshots", _member, _h))

    _types_cat_df = (
        _latest_snap("types.json")
        .select("type_id", "group_id")
        .join(
            _latest_snap("groups.json").select("group_id", pl.col("name_en").alias("group_name"), "category_id"),
            on="group_id",
            how="left",
        )
        .join(
            _latest_snap("categories.json").select("category_id", pl.col("name_en").alias("category_name")),
            on="category_id",
            how="left",
        )
    )

    _pub_enriched_df = (
        dim_field_changes_df.filter((pl.col("member") == "types.json") & (pl.col("field") == "published"))
        .join(_types_cat_df, left_on="entity_id", right_on="type_id", how="left")
        .with_columns(
            pl.when(pl.col("new_value") == "True")
            .then(pl.lit("Published (False → True)"))
            .otherwise(pl.lit("Unpublished (True → False)"))
            .alias("direction"),
            pl.col("category_name").fill_null("Unknown"),
            pl.col("group_name").fill_null("Unknown"),
        )
    )

    pub_transitions_by_group_df = (
        _pub_enriched_df.group_by("direction", "category_name", "group_name")
        .agg(
            pl.len().alias("transitions"),
            pl.col("entity_id").n_unique().alias("distinct_types"),
            pl.col("name_en").first().alias("example_type"),
        )
        .sort("transitions", descending=True)
    )

    pub_transitions_by_group_df
    return (pub_transitions_by_group_df,)


@app.cell(hide_code=True)
def _(published_by_category_chart):
    published_by_category_chart


@app.cell
def _(mo):
    dim_event_view = mo.ui.dropdown(
        options=[
            "Removed IDs (all dimensions)",
            "Published reversals (types.json)",
            "Group & category field mutations",
        ],
        value="Removed IDs (all dimensions)",
        label="Inspect dimension events",
    )
    dim_event_view
    return (dim_event_view,)


@app.cell
def _(dim_event_view, dim_field_changes_df, dim_id_events_df, pl):
    if dim_event_view.value == "Removed IDs (all dimensions)":
        _inspect_df = (
            dim_id_events_df.filter(pl.col("event_type") == "removed")
            .select("member", "archive_date", "prev_archive_date", "entity_id", "name_en", "published")
            .sort("member", "archive_date", "entity_id")
        )
    elif dim_event_view.value == "Published reversals (types.json)":
        _rev_ids = (
            dim_field_changes_df.filter((pl.col("member") == "types.json") & (pl.col("field") == "published"))
            .group_by("entity_id")
            .agg(pl.len().alias("flip_count"))
            .filter(pl.col("flip_count") >= 2)
        )
        _inspect_df = (
            dim_field_changes_df.filter((pl.col("member") == "types.json") & (pl.col("field") == "published"))
            .join(_rev_ids, on="entity_id", how="inner")
            .select("entity_id", "name_en", "flip_count", "archive_date", "old_value", "new_value")
            .sort(["flip_count", "entity_id", "archive_date"], descending=[True, False, False])
        )
    else:
        _inspect_df = (
            dim_field_changes_df.filter(
                pl.col("member").is_in(["groups.json", "categories.json"])
                & (pl.col("transition_kind") == "val_changed")
            )
            .select("member", "archive_date", "entity_id", "name_en", "field", "old_value", "new_value")
            .sort("member", "archive_date", "entity_id")
        )

    _inspect_df


@app.cell(hide_code=True)
def _(cache_dir, dim_stability_summary_df, mo, pl):
    _stub_snapshots = sum(
        1
        for _p in (cache_dir / "snapshots/types").glob("*.parquet")
        if pl.read_parquet(_p, columns=["type_id"])["type_id"].null_count() > 0
    )
    _types_s = dim_stability_summary_df.filter(pl.col("member") == "types.json").row(0, named=True)
    _mg_s = dim_stability_summary_df.filter(pl.col("member") == "market_groups.json").row(0, named=True)
    _grp_s = dim_stability_summary_df.filter(pl.col("member") == "groups.json").row(0, named=True)

    mo.md(
        f"""
    **Section 3 takeaways:**
    - **ID permanence (with tiny real exceptions):** `groups`, `categories`, and `regions` had **`0` ID deletions** across 3.5 years. Only **`{_types_s["permanently_deleted"]}` types** (all on `2024-12-18`: 8 *Shattered Paradigm SKIN* items + 3 unpublished *Mercenary Den* NPC spawners, **none of which ever traded in market history**) and **`{_mg_s["permanently_deleted"]}` market group** (`2800`: *Drone Mutaplasmids*, `2024-11-15`) were permanently deleted—confirming latest-only current dimensions (`#52`) are safe for joining historical market facts.
    - **Two upstream Everef data-quality hazards caught for `#52`/`#53` validation:**
      1. **`2024-06-12` empty `meta_groups.json` (`{{}}`):** All `13` meta groups vanished for one extract and returned in the next—ingestion validation must reject empty core dimension members before promoting `latest`.
      2. **`{_stub_snapshots}` `types.json` snapshots with null-`type_id` stubs:** Unreleased Hoboleaks `type_materials`-only objects occasionally appear in `types.json` without `type_id`, `name`, or `published`; ingestion must detect/filter stub entries instead of crashing.
    - **Publication-status history (`#53`) is genuinely needed:** `types.json` saw **`{_types_s["pub_false_to_true"]}`** `False → True` and **`{_types_s["pub_true_to_false"]}`** `True → False` transitions, including **`{_types_s["pub_reversals"]}` types with ≥ 2 flips (reversals)** (e.g. seasonal Yoiul/Ice Storm items). `groups.json` had `{_grp_s["pub_false_to_true"]}` `False → True` transitions (`0` unpublished).
    - **2023 `market_groups.json` blank-name scrape noise:** The `market_groups.name_en` mutation bar is dominated by 2023 ESI scrape hiccups where English names intermittently dropped to `""` and recovered the next day.
    """
    )


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 4. Blueprint Manufacturing Evolution

    **Why track `blueprints.json` historically?** Unlike slowly evolving dimension labels, manufacturing recipes (material lists and input/output quantities) directly define production cost curves for manufacturing-IO analysis. Stage 2a showed that across `897` archives, `blueprints.json` has only **`29` unique core manufacturing states** (`96.8%` pruned).

    Here we run **Stage 2b** (extracting all `29` unique states into `3.17 MB` of normalized `activities`, `materials`, and `products` Parquet) and **Stage 2c** (serial consecutive diffing) to measure real recipe churn, patch waves, and structural edge cases for `#52`/`#53`.
    """)


@app.cell
def _(
    cache_dir,
    core_change_dates_df,
    member_hashes_df,
    reference_archives,
    reference_scan,
):
    _snapshots_dir = cache_dir / "snapshots"
    reference_scan.extract_blueprint_snapshots(
        core_change_dates_df,
        reference_archives,
        _snapshots_dir,
        max_workers=8,
    )
    bp_activity_events_df, bp_recipe_events_df = reference_scan.reconcile_blueprint_transitions(
        member_hashes_df,
        _snapshots_dir,
        cache_dir,
    )
    return bp_activity_events_df, bp_recipe_events_df


@app.cell
def _(
    bp_activity_events_df,
    bp_recipe_events_df,
    cache_dir,
    member_hashes_df,
    pl,
    reference_scan,
):
    _latest_h = member_hashes_df.sort("archive_date").group_by("member").last()
    _bp_h = _latest_h.filter(pl.col("member") == "blueprints.json")["core_canonical_sha256"].item()
    _types_h = _latest_h.filter(pl.col("member") == "types.json")["core_canonical_sha256"].item()

    _types_latest = pl.read_parquet(
        reference_scan.snapshot_parquet_path(cache_dir / "snapshots", "types.json", _types_h)
    )
    _bp_dir = reference_scan.blueprint_snapshot_dir(cache_dir / "snapshots", _bp_h)
    _act = pl.read_parquet(_bp_dir / "activities.parquet")
    _mat = pl.read_parquet(_bp_dir / "materials.parquet")
    _prod = pl.read_parquet(_bp_dir / "products.parquet")

    _prod_pub = _prod.join(
        _types_latest.select("type_id", "published"), left_on="blueprint_type_id", right_on="type_id", how="left"
    )

    bp_edge_cases_df = pl.DataFrame(
        [
            {"check": "Total blueprints (latest)", "count": _act.height},
            {"check": "With manufacturing activity", "count": _act.filter(pl.col("has_manufacturing")).height},
            {
                "check": "Without manufacturing activity (e.g. invention/reaction)",
                "count": _act.filter(~pl.col("has_manufacturing")).height,
            },
            {
                "check": "Manufacturing with 0 materials",
                "count": _act.filter(pl.col("has_manufacturing") & (pl.col("material_count") == 0)).height,
            },
            {
                "check": "Manufacturing with 0 products",
                "count": _act.filter(pl.col("has_manufacturing") & (pl.col("product_count") == 0)).height,
            },
            {
                "check": "Manufacturing with >1 product",
                "count": _act.filter(pl.col("has_manufacturing") & (pl.col("product_count") > 1)).height,
            },
            {
                "check": "Non-positive material or product quantities",
                "count": _mat.filter(pl.col("quantity") <= 0).height + _prod.filter(pl.col("quantity") <= 0).height,
            },
            {
                "check": "Products with >1 blueprint (all blueprints)",
                "count": _prod_pub.group_by("product_type_id").len().filter(pl.col("len") > 1).height,
            },
            {
                "check": "Products with >1 blueprint (published blueprints only)",
                "count": _prod_pub.filter(pl.col("published").fill_null(False))
                .group_by("product_type_id")
                .len()
                .filter(pl.col("len") > 1)
                .height,
            },
            {
                "check": "Blueprints permanently removed (2023-2026)",
                "count": bp_activity_events_df.filter(pl.col("event_type") == "blueprint_removed").height,
            },
        ]
    )

    bp_recipe_events_named_df = bp_recipe_events_df.join(
        _types_latest.select(
            "type_id", pl.col("name_en").alias("blueprint_name"), pl.col("published").alias("bp_published")
        ),
        left_on="blueprint_type_id",
        right_on="type_id",
        how="left",
    ).join(
        _types_latest.select("type_id", pl.col("name_en").alias("item_name")),
        left_on="item_type_id",
        right_on="type_id",
        how="left",
    )

    bp_edge_cases_df
    return (bp_recipe_events_named_df,)


@app.cell(hide_code=True)
def _(bp_recipe_timeline_chart):
    bp_recipe_timeline_chart


@app.cell(hide_code=True)
def _(bp_most_changed_chart):
    bp_most_changed_chart


@app.cell
def _(bp_recipe_events_named_df, mo, pl):
    _patch_options = (
        bp_recipe_events_named_df.group_by("archive_date")
        .agg(pl.len().alias("diffs"), pl.col("blueprint_type_id").n_unique().alias("bps"))
        .sort("diffs", descending=True)
    )
    _patch_labels = {
        f"{r['archive_date']} ({r['diffs']} diffs across {r['bps']} blueprints)": r["archive_date"]
        for r in _patch_options.iter_rows(named=True)
    }
    bp_patch_picker = mo.ui.dropdown(
        options=_patch_labels,
        value=next(iter(_patch_labels)),
        label="Inspect manufacturing recipe changes on patch date",
    )
    bp_patch_picker
    return (bp_patch_picker,)


@app.cell
def _(bp_patch_picker, bp_recipe_events_named_df, pl):
    bp_recipe_events_named_df.filter(pl.col("archive_date") == bp_patch_picker.value).select(
        "archive_date",
        "blueprint_type_id",
        "blueprint_name",
        "bp_published",
        "component_role",
        "item_name",
        "event_type",
        "old_quantity",
        "new_quantity",
        "qty_pct_change",
    ).sort("blueprint_name", "component_role", "item_name")


@app.cell(hide_code=True)
def _(bp_activity_events_df, bp_recipe_events_df, mo, pl):
    _n_added = bp_activity_events_df.filter(pl.col("event_type") == "blueprint_added").height
    _n_removed = bp_activity_events_df.filter(pl.col("event_type") == "blueprint_removed").height
    _n_mat_qty = bp_recipe_events_df.filter(
        (pl.col("component_role") == "material") & (pl.col("event_type") == "quantity_changed")
    ).height
    _n_mat_rem = bp_recipe_events_df.filter(
        (pl.col("component_role") == "material") & (pl.col("event_type") == "removed")
    ).height
    _n_mat_add = bp_recipe_events_df.filter(
        (pl.col("component_role") == "material") & (pl.col("event_type") == "added")
    ).height
    _n_prod_qty = bp_recipe_events_df.filter(pl.col("component_role") == "product").height
    _n_patch_dates = bp_recipe_events_df["archive_date"].n_unique()

    mo.md(
        f"""
    **Section 4 takeaways:**
    - **Real, discrete industrial rebalances:** Across `29` unique core manufacturing states (`3.17 MB` total Parquet), **`{_n_added}` blueprints were added** (`{_n_removed}` removed) and **`{bp_recipe_events_df.height}` recipe line-item diffs** occurred across `{_n_patch_dates}` patch dates: `{_n_mat_qty}` material quantity changes, `{_n_mat_rem}` material removals, `{_n_mat_add}` material additions, and `{_n_prod_qty}` product output-quantity changes (e.g., `2024-09-19` `20 → 1` output changes, `2023-06-24` Jump Freighter material removals, `2025-03-12` ship build rebalance).
    - **Clean structural invariants for `#52`/`#53`:** `0` blueprints have `>1` manufacturing product, `0` have non-positive quantities, and `0` products are produced by `>1` *published* blueprint (`4` collisions exist only when including unpublished blueprints).
    - **Edge cases the parser must preserve:** `210` blueprints have no `manufacturing` activity, `17` manufacturing entries have `0` materials, and `23` have `0` products—normalizing `activities`, `materials`, and `products` as separate tables preserves blueprint identity cleanly without dropping sparse activities.
    """
    )


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### 4.1 All-History Invariant Audit

    Verify that our `#52`/`#53` parser invariants hold not just on the latest extract, but across **all `29` historical blueprint snapshots** and **all `442` historical dimension snapshots** (`2023-04-29` - `2026-10-30`).
    """)


@app.cell
def _(cache_dir, member_hashes_df, pl, reference_scan):
    _snaps = cache_dir / "snapshots"
    _bp_first = (
        member_hashes_df.filter(pl.col("member") == "blueprints.json")
        .group_by("core_canonical_sha256")
        .agg(pl.col("archive_date").min().alias("first_date"))
        .sort("first_date")
    )
    _types_by_date = dict(
        zip(
            member_hashes_df.filter(pl.col("member") == "types.json")["archive_date"].to_list(),
            member_hashes_df.filter(pl.col("member") == "types.json")["core_canonical_sha256"].to_list(),
            strict=True,
        )
    )

    _bp_multi_prod = 0
    _bp_nonpos_qty = 0
    _bp_null_ids = 0
    _bp_pub_collisions = 0
    for _row in _bp_first.iter_rows(named=True):
        _bdir = reference_scan.blueprint_snapshot_dir(_snaps, _row["core_canonical_sha256"])
        _a = pl.read_parquet(_bdir / "activities.parquet")
        _m = pl.read_parquet(_bdir / "materials.parquet")
        _p = pl.read_parquet(_bdir / "products.parquet")
        _bp_multi_prod += _a.filter(pl.col("product_count") > 1).height
        _bp_nonpos_qty += _m.filter(pl.col("quantity") <= 0).height + _p.filter(pl.col("quantity") <= 0).height
        _bp_null_ids += (
            _a["blueprint_type_id"].null_count()
            + _m["material_type_id"].null_count()
            + _p["product_type_id"].null_count()
        )
        _t = pl.read_parquet(
            reference_scan.snapshot_parquet_path(_snaps, "types.json", _types_by_date[_row["first_date"]]),
            columns=["type_id", "published"],
        )
        _bp_pub_collisions += (
            _p.join(_t, left_on="blueprint_type_id", right_on="type_id", how="left")
            .filter(pl.col("published").fill_null(False))
            .group_by("product_type_id")
            .len()
            .filter(pl.col("len") > 1)
            .height
        )

    _dup_id_snaps = 0
    _null_pub_nonstub = 0
    _empty_dim_snaps = 0
    for _member in reference_scan.DIMENSION_MEMBERS:
        _id_col, _schema = reference_scan.DIMENSION_SPECS[_member]
        _has_pub = "published" in _schema
        for _path in (_snaps / _member.removesuffix(".json")).glob("*.parquet"):
            _cols = [_id_col, "published"] if _has_pub else [_id_col]
            _df = pl.read_parquet(_path, columns=_cols)
            if _df.height == 0:
                _empty_dim_snaps += 1
                continue
            _non_null = _df.filter(pl.col(_id_col).is_not_null())
            if _non_null[_id_col].n_unique() != _non_null.height:
                _dup_id_snaps += 1
            if _has_pub:
                _null_pub_nonstub += _non_null["published"].null_count()

    historical_invariants_df = pl.DataFrame(
        [
            {"invariant": "Blueprint snapshots with >1 manufacturing product", "violations": _bp_multi_prod},
            {"invariant": "Blueprint snapshots with non-positive material/product qty", "violations": _bp_nonpos_qty},
            {"invariant": "Blueprint snapshots with null blueprint/material/product IDs", "violations": _bp_null_ids},
            {
                "invariant": "Published multi-blueprint product collisions (all 29 snapshots)",
                "violations": _bp_pub_collisions,
            },
            {
                "invariant": "Dimension snapshots with duplicate primary IDs (all 442 snapshots)",
                "violations": _dup_id_snaps,
            },
            {
                "invariant": "Non-stub dimension records with null `published` (types/groups/categories)",
                "violations": _null_pub_nonstub,
            },
            {"invariant": "Empty dimension snapshots (2024-06-12 meta_groups.json)", "violations": _empty_dim_snaps},
        ]
    )
    historical_invariants_df


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ## 5. Implications for Typed Reference Parquet (`#52` / `#53`)

    The empirical evidence across all `907` Everef archives (`2023-04-29` - `2026-10-30`) directly locks in the Phase 3 typed Parquet design:

    1. **Latest-only current dimensions (`#52`) are safe and complete:**
       - `groups`, `categories`, and `regions` had **`0` deletions**; `meta_groups` had **`0` permanent deletions**; `market_groups` lost `1` empty placeholder; and the `11` permanently deleted `types` (`2024-12-18`: 8 SKINs + 3 NPC spawners) have **`0` rows in market history**.
       - Include `meta_groups` alongside the 5 existing core dimensions (`types`, `regions`, `groups`, `categories`, `market_groups`) under immutable per-extract paths referenced atomically by `typed/everef/reference-data/latest.json`.
    2. **Historical manufacturing & publication status (`#53`) are both warranted and compact:**
       - `blueprints.json` had `922` manufacturing recipe diffs across `14` patch waves—yet only **`29` unique core manufacturing states** (`3.17 MB` total Parquet) over 3.5 years. Store normalized `activities`, `materials`, and `products` tables preserving non-manufacturing (`210`), zero-material (`17`), and zero-product (`23`) entries; all 29 snapshots satisfy `product_count <= 1`, `quantity > 0`, and `0` published multi-blueprint product collisions.
       - `types.json` had `706` unpublish events, `481` publish events, and `31` multi-flip reversals (`groups.json`: `3` `False → True`), with **`0` null `published` flags** on non-stub records—justifying explicit boolean publication-status history distinct from absence.
    3. **Deduplication & hashing rules:**
       - Always hash **core-projected canonical JSON** (`sort_keys=True`), never raw archive bytes (`20` payloads had raw key-order drift; core projection prunes `72%`-`99.8%` of redundant daily snapshots driven by non-English locales and reverse-index `type_ids` arrays).
    4. **Validator guardrails required in `#52` / `#53`:**
       - **Reject empty core dimension members** before promoting `latest` (guards against single-day build glitches like `2024-06-12` empty `{}` `meta_groups.json`).
       - **Handle `types.json` null-`type_id` Hoboleaks stubs** (`8` historical snapshots / `162` `type_materials`-only stub rows) cleanly instead of failing extraction.
       - **Respect staggered 2023 rollout & schema evolution:** full 7-member extracts begin `2023-10-02` (earlier partial archives can populate historical tables where present without promoting `latest`), and `types.category_id` must remain nullable for 2023 extracts.
    """)


if __name__ == "__main__":
    app.run()
