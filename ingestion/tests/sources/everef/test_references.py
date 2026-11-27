from __future__ import annotations

import hashlib
import io
import json
import logging
import tarfile
import threading
from datetime import UTC, date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest
from botocore.exceptions import EndpointConnectionError
from eve_ingest.cli.config import EverefReferencesCliConfig, StorageCliConfig
from eve_ingest.sources.everef.reference_client import (
    DatedReferenceArchive,
    EverefReferenceClient,
)
from eve_ingest.sources.everef.reference_data import (
    ReferenceArchiveValidationError,
    acquire_reference_archives,
    load_reference_archives_index,
    run_pipeline,
    verify_reference_archive,
)
from eve_ingest.storage import (
    REFERENCE_ARCHIVES_INDEX_KEY,
    LocalFilesystemStorage,
    reference_original_key,
)

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType


def make_reference_tar_xz(members: dict[str, str | bytes]) -> bytes:
    """Create a compressed .tar.xz archive in memory from member payloads."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tar:
        for name, content in members.items():
            raw = content.encode("utf-8") if isinstance(content, str) else content
            info = tarfile.TarInfo(name=name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


class EverefReferenceFixtureServer:
    """In-process HTTP server serving Everef reference-data JSON indexes and .tar.xz archives."""

    def __init__(
        self,
        *,
        year_files: dict[int, list[dict[str, Any]]],
        archives: dict[str, bytes],
        extra_directories: list[dict[str, Any]] | None = None,
    ) -> None:
        self.year_files = year_files
        self.archives = archives
        self.extra_directories = extra_directories or []
        self.requested_paths: list[str] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> EverefReferenceFixtureServer:
        fixture = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                with fixture._lock:
                    fixture.requested_paths.append(self.path)

                if self.path == "/reference-data/history/index.json":
                    directories = [
                        {
                            "name": str(year),
                            "index_url": f"https://data.everef.net/reference-data/history/{year}/index.json",
                        }
                        for year in sorted(fixture.year_files)
                    ]
                    directories.extend(fixture.extra_directories)
                    body = json.dumps(
                        {
                            "path": "reference-data/history",
                            "directories": directories,
                            "files": [],
                        }
                    ).encode("utf-8")
                    self._send(200, "application/json", body)
                    return

                for year, files in fixture.year_files.items():
                    if self.path == f"/reference-data/history/{year}/index.json":
                        body = json.dumps(
                            {
                                "path": f"reference-data/history/{year}",
                                "directories": [],
                                "files": files,
                            }
                        ).encode("utf-8")
                        self._send(200, "application/json", body)
                        return

                if self.path in fixture.archives:
                    self._send(200, "application/x-xz", fixture.archives[self.path])
                    return

                self.send_response(404)
                self.end_headers()

            def _send(self, status: int, content_type: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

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


def _index_file_entry(year: int, date_str: str, payload: bytes, *, etag: str | None = None) -> dict[str, Any]:
    filename = f"reference-data-{date_str}.tar.xz"
    return {
        "name": filename,
        # Deliberately point at production host to prove the client rewrites against self.base_url.
        "url": f"https://data.everef.net/reference-data/history/{year}/{filename}",
        "size": len(payload),
        "etag": etag if etag is not None else hashlib.md5(payload).hexdigest(),
        "last_modified": f"{date_str}T12:00:00Z",
    }


class TestEverefReferenceClient:
    def test_lists_dated_archives_across_years_with_bounds_and_rewrites_urls(self, tmp_path: Path) -> None:
        a_2023 = make_reference_tar_xz({"types.json": json.dumps({"1": {"type_id": 1}})})
        a_2024_a = make_reference_tar_xz({"types.json": json.dumps({"2": {"type_id": 2}})})
        a_2024_b = make_reference_tar_xz({"types.json": json.dumps({"3": {"type_id": 3}})})
        a_2026 = make_reference_tar_xz({"types.json": json.dumps({"4": {"type_id": 4}})})

        year_files = {
            2023: [
                _index_file_entry(2023, "2023-04-29", a_2023, etag='"etag-2023"'),
                {"name": "README.txt", "url": "https://data.everef.net/ignore", "size": 10},
            ],
            2024: [
                _index_file_entry(2024, "2024-06-15", a_2024_b, etag="etag-2024-b"),
                _index_file_entry(2024, "2024-01-10", a_2024_a, etag="etag-2024-a"),
            ],
            2026: [_index_file_entry(2026, "2026-11-26", a_2026, etag="etag-2026")],
        }
        archives = {
            "/reference-data/history/2023/reference-data-2023-04-29.tar.xz": a_2023,
            "/reference-data/history/2024/reference-data-2024-01-10.tar.xz": a_2024_a,
            "/reference-data/history/2024/reference-data-2024-06-15.tar.xz": a_2024_b,
            "/reference-data/history/2026/reference-data-2026-11-26.tar.xz": a_2026,
        }

        with (
            EverefReferenceFixtureServer(
                year_files=year_files,
                archives=archives,
                extra_directories=[{"name": "misc"}],
            ) as server,
            EverefReferenceClient(base_url=server.base_url, max_retries=0) as client,
        ):
            assert client.history_index_url() == f"{server.base_url}/reference-data/history/index.json"
            assert client.year_index_url(2024) == f"{server.base_url}/reference-data/history/2024/index.json"

            bounded = client.list_dated_archives(start_date=date(2024, 1, 1), end_date=date(2024, 12, 31))
            assert [e.archive_date for e in bounded] == [date(2024, 1, 10), date(2024, 6, 15)]
            assert bounded[0].url == f"{server.base_url}/reference-data/history/2024/reference-data-2024-01-10.tar.xz"
            assert "/reference-data/history/2023/index.json" not in server.requested_paths
            assert "/reference-data/history/2026/index.json" not in server.requested_paths

            latest = client.get_latest_dated_archive()
            assert latest == DatedReferenceArchive(
                archive_date=date(2026, 11, 26),
                filename="reference-data-2026-11-26.tar.xz",
                url=f"{server.base_url}/reference-data/history/2026/reference-data-2026-11-26.tar.xz",
                etag="etag-2026",
                size=len(a_2026),
                last_modified="2026-11-26T12:00:00Z",
            )

            dest = tmp_path / "downloaded.tar.xz"
            dl = client.download_archive(latest, dest)
            assert dl.sha256 == hashlib.sha256(a_2026).hexdigest()
            assert dl.bytes_downloaded == len(a_2026)
            assert dl.fetched_at.tzinfo is UTC
            assert dest.read_bytes() == a_2026

    def test_get_latest_falls_back_when_newest_year_directory_is_empty(self) -> None:
        a_2025 = make_reference_tar_xz({"types.json": "{}"})
        with (
            EverefReferenceFixtureServer(
                year_files={
                    2025: [_index_file_entry(2025, "2025-12-31", a_2025, etag="etag-2025")],
                    2026: [],
                },
                archives={"/reference-data/history/2025/reference-data-2025-12-31.tar.xz": a_2025},
            ) as server,
            EverefReferenceClient(base_url=server.base_url, max_retries=0) as client,
        ):
            latest = client.get_latest_dated_archive()
            assert latest.archive_date == date(2025, 12, 31)


class TestVerifyReferenceArchive:
    def test_accepts_full_archive_with_meta_build_time(self, tmp_path: Path) -> None:
        archive = tmp_path / "reference-data-2026-11-26.tar.xz"
        archive.write_bytes(
            make_reference_tar_xz(
                {
                    "./types.json": json.dumps({"34": {"type_id": 34}}),
                    "blueprints.json": json.dumps({}),
                    "meta.json": json.dumps({"build_time": "2026-11-26T12:28:19+00:00"}),
                }
            )
        )

        verified = verify_reference_archive(archive)
        assert verified.members == ("blueprints.json", "meta.json", "types.json")
        assert verified.source_build_time == "2026-11-26T12:28:19Z"
        assert verified.time_basis == "build_time"

    def test_accepts_java_zoned_datetime_with_nanoseconds_and_zone_suffix(self, tmp_path: Path) -> None:
        archive = tmp_path / "reference-data-2023-04-30.tar.xz"
        archive.write_bytes(
            make_reference_tar_xz(
                {
                    "types.json": json.dumps({"34": {"type_id": 34}}),
                    "meta.json": json.dumps({"build_time": "2023-04-30T16:30:07.395889856+09:00[Asia/Tokyo]"}),
                }
            )
        )

        verified = verify_reference_archive(archive)
        assert verified.members == ("meta.json", "types.json")
        assert verified.source_build_time == "2023-04-30T07:30:07.395889Z"
        assert verified.time_basis == "build_time"

    def test_accepts_partial_pre_2023_06_18_archive_without_meta_json(self, tmp_path: Path) -> None:
        archive = tmp_path / "reference-data-2023-04-29.tar.xz"
        archive.write_bytes(make_reference_tar_xz({"types.json": json.dumps({"34": {"type_id": 34}})}))

        verified = verify_reference_archive(archive)
        assert verified.members == ("types.json",)
        assert verified.source_build_time is None
        assert verified.time_basis == "archive_date"

    def test_falls_back_to_archive_date_when_meta_lacks_build_time(self, tmp_path: Path) -> None:
        archive = tmp_path / "reference-data-2023-07-01.tar.xz"
        archive.write_bytes(
            make_reference_tar_xz(
                {
                    "meta.json": json.dumps({"sde": {"version": 1}}),
                    "types.json": "{}",
                }
            )
        )

        verified = verify_reference_archive(archive)
        assert verified.source_build_time is None
        assert verified.time_basis == "archive_date"

    def test_rejects_corrupt_archive(self, tmp_path: Path) -> None:
        archive = tmp_path / "corrupt.tar.xz"
        archive.write_bytes(b"definitely-not-an-xz-tarball")

        with pytest.raises(ReferenceArchiveValidationError, match="Corrupt or unreadable"):
            verify_reference_archive(archive)

    def test_rejects_archive_without_json_members(self, tmp_path: Path) -> None:
        archive = tmp_path / "no-json.tar.xz"
        archive.write_bytes(make_reference_tar_xz({"README.txt": "hello"}))

        with pytest.raises(ReferenceArchiveValidationError, match=r"contains no \.json members"):
            verify_reference_archive(archive)

    @pytest.mark.parametrize(
        "meta_content",
        [
            "{not valid json",
            json.dumps(["not", "an", "object"]),
            json.dumps({"build_time": "not-a-timestamp"}),
            json.dumps({"build_time": "2026-11-26T12:28:19"}),
            json.dumps({"build_time": ""}),
            json.dumps({"build_time": 12345}),
        ],
    )
    def test_rejects_malformed_meta_json_or_build_time(self, tmp_path: Path, meta_content: str) -> None:
        archive = tmp_path / "bad-meta.tar.xz"
        archive.write_bytes(
            make_reference_tar_xz(
                {
                    "meta.json": meta_content,
                    "types.json": "{}",
                }
            )
        )

        with pytest.raises(ReferenceArchiveValidationError):
            verify_reference_archive(archive)


class TestAcquireReferenceArchives:
    def test_latest_mode_retains_archive_skips_unchanged_and_logs_metadata(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        payload = make_reference_tar_xz(
            {
                "types.json": json.dumps({"34": {"type_id": 34}}),
                "meta.json": json.dumps({"build_time": "2026-11-26T12:28:19Z"}),
            }
        )
        expected_hash = hashlib.sha256(payload).hexdigest()

        year_files = {
            2025: [_index_file_entry(2025, "2025-12-31", b"unused", etag="etag-old")],
            2026: [
                _index_file_entry(2026, "2026-11-25", b"unused", etag="etag-prev"),
                _index_file_entry(2026, "2026-11-26", payload, etag="etag-latest"),
            ],
        }
        archives = {
            "/reference-data/history/2026/reference-data-2026-11-26.tar.xz": payload,
        }

        data_root = tmp_path / "local-root"
        ref_logger = logging.getLogger("eve_ingest.sources.everef.reference_data")
        ref_logger.addHandler(caplog.handler)
        try:
            with EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server:
                config = EverefReferencesCliConfig(
                    storage=StorageCliConfig(local=True, data_root=str(data_root)),
                    everef_base_url=server.base_url,
                    history=False,
                    http_max_retries=0,
                )
                with caplog.at_level(logging.INFO, logger="eve_ingest.sources.everef.reference_data"):
                    assert run_pipeline(config) == 0

                assert "/reference-data/history/2025/index.json" not in server.requested_paths
                assert "/reference-data/history/2026/reference-data-2026-11-26.tar.xz" in server.requested_paths

                # Re-running with unchanged newest dated archive + etag skips re-download.
                server.requested_paths.clear()
                assert run_pipeline(config) == 0
                assert server.requested_paths == [
                    "/reference-data/history/index.json",
                    "/reference-data/history/2026/index.json",
                ]
        finally:
            ref_logger.removeHandler(caplog.handler)

        storage = LocalFilesystemStorage(data_root)
        assert storage.read_bytes(reference_original_key(date(2026, 11, 26))) == payload

        raw_index = json.loads((data_root / REFERENCE_ARCHIVES_INDEX_KEY).read_text(encoding="utf-8"))
        assert raw_index == {
            "archives": {
                "2026-11-26": {
                    "archive_date": "2026-11-26",
                    "etag": "etag-latest",
                    "extract_hash": expected_hash,
                    "filename": "reference-data-2026-11-26.tar.xz",
                    "members": ["meta.json", "types.json"],
                    "size": len(payload),
                    "source_build_time": "2026-11-26T12:28:19Z",
                    "time_basis": "build_time",
                }
            }
        }
        assert "fetched_at=" in caplog.text
        assert f"extract_hash={expected_hash}" in caplog.text
        assert "time_basis=build_time" in caplog.text
        assert "source_build_time=2026-11-26T12:28:19Z" in caplog.text
        assert "member_count=2" in caplog.text

    def test_redownloads_when_original_blob_missing_despite_matching_etag(self, tmp_path: Path) -> None:
        payload = make_reference_tar_xz({"types.json": "{}"})
        expected_hash = hashlib.sha256(payload).hexdigest()
        year_files = {2026: [_index_file_entry(2026, "2026-11-26", payload, etag="etag-1")]}
        archives = {"/reference-data/history/2026/reference-data-2026-11-26.tar.xz": payload}

        storage = LocalFilesystemStorage(tmp_path / "data")
        with (
            EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server,
            EverefReferenceClient(base_url=server.base_url, max_retries=0) as client,
        ):
            first = acquire_reference_archives(storage=storage, client=client)
            assert first.retained_archives == {"2026-11-26": expected_hash}

            # Remove stored original; second run must detect missing file and restore it.
            storage.resolve_path(reference_original_key(date(2026, 11, 26))).unlink()
            server.requested_paths.clear()
            second = acquire_reference_archives(storage=storage, client=client)

        assert second.skipped_archives == []
        assert second.retained_archives == {"2026-11-26": expected_hash}
        assert storage.read_bytes(reference_original_key(date(2026, 11, 26))) == payload

    def test_history_mode_retains_partial_extracts_by_date_and_leaves_gaps_unfilled(
        self,
        tmp_path: Path,
    ) -> None:
        partial_2023 = make_reference_tar_xz({"types.json": json.dumps({"34": {"type_id": 34}})})
        full_a = make_reference_tar_xz(
            {
                "types.json": json.dumps({"34": {"type_id": 34}}),
                "blueprints.json": json.dumps({"687": {"blueprint_type_id": 687}}),
                "meta.json": json.dumps({"build_time": "2024-01-10T08:00:00Z"}),
            }
        )
        full_b = make_reference_tar_xz(
            {
                "types.json": json.dumps({"34": {"type_id": 34}}),
                "blueprints.json": json.dumps({"687": {"blueprint_type_id": 687}}),
                "meta.json": json.dumps({"build_time": "2024-01-12T08:00:00Z"}),
            }
        )
        hash_partial = hashlib.sha256(partial_2023).hexdigest()
        hash_a = hashlib.sha256(full_a).hexdigest()
        hash_b = hashlib.sha256(full_b).hexdigest()

        year_files = {
            2023: [_index_file_entry(2023, "2023-04-29", partial_2023, etag="etag-2023-04-29")],
            2024: [
                _index_file_entry(2024, "2024-01-10", full_a, etag="etag-2024-01-10"),
                _index_file_entry(2024, "2024-01-12", full_b, etag="etag-2024-01-12"),
            ],
        }
        archives = {
            "/reference-data/history/2023/reference-data-2023-04-29.tar.xz": partial_2023,
            "/reference-data/history/2024/reference-data-2024-01-10.tar.xz": full_a,
            "/reference-data/history/2024/reference-data-2024-01-12.tar.xz": full_b,
        }

        data_root = tmp_path / "data"
        storage = LocalFilesystemStorage(data_root)
        with (
            EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server,
            EverefReferenceClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = acquire_reference_archives(
                storage=storage,
                client=client,
                history=True,
                start_date=date(2023, 4, 29),
            )

        assert summary.discovered_archives == 3
        assert summary.failed_archives == {}
        assert summary.retained_archives == {
            "2023-04-29": hash_partial,
            "2024-01-10": hash_a,
            "2024-01-12": hash_b,
        }

        originals_dir = data_root / "originals/everef/reference-data"
        stored_files = sorted(p.name for p in originals_dir.iterdir())
        assert stored_files == ["2023-04-29.tar.xz", "2024-01-10.tar.xz", "2024-01-12.tar.xz"]

        loaded = load_reference_archives_index(storage)
        assert sorted(loaded.keys()) == ["2023-04-29", "2024-01-10", "2024-01-12"]
        assert "2024-01-11" not in loaded
        assert loaded["2023-04-29"].members == ("types.json",)
        assert loaded["2023-04-29"].time_basis == "archive_date"
        assert loaded["2023-04-29"].source_build_time is None
        assert loaded["2024-01-10"].time_basis == "build_time"
        assert loaded["2024-01-10"].source_build_time == "2024-01-10T08:00:00Z"
        assert loaded["2024-01-12"].extract_hash == hash_b

    def test_corrupt_archive_fails_without_writing_and_continues_remaining_dates(self, tmp_path: Path) -> None:
        good_payload = make_reference_tar_xz({"types.json": "{}"})
        corrupt_payload = b"not-a-valid-tar-xz"

        year_files = {
            2024: [
                _index_file_entry(2024, "2024-02-01", corrupt_payload, etag="etag-bad"),
                _index_file_entry(2024, "2024-02-02", good_payload, etag="etag-good"),
            ]
        }
        archives = {
            "/reference-data/history/2024/reference-data-2024-02-01.tar.xz": corrupt_payload,
            "/reference-data/history/2024/reference-data-2024-02-02.tar.xz": good_payload,
        }

        data_root = tmp_path / "data"
        with EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server:
            config = EverefReferencesCliConfig(
                storage=StorageCliConfig(local=True, data_root=str(data_root)),
                everef_base_url=server.base_url,
                history=True,
                start_date=date(2024, 2, 1),
                end_date=date(2024, 2, 2),
                http_max_retries=0,
            )
            exit_code = run_pipeline(config)

        assert exit_code == 1
        storage = LocalFilesystemStorage(data_root)
        assert not storage.exists(reference_original_key(date(2024, 2, 1)))
        assert storage.exists(reference_original_key(date(2024, 2, 2)))
        index = load_reference_archives_index(storage)
        assert sorted(index.keys()) == ["2024-02-02"]

    def test_archives_index_does_not_update_when_original_write_fails(self, tmp_path: Path) -> None:
        payload = make_reference_tar_xz({"types.json": "{}"})
        year_files = {2026: [_index_file_entry(2026, "2026-01-01", payload, etag="etag-1")]}
        archives = {"/reference-data/history/2026/reference-data-2026-01-01.tar.xz": payload}

        class _FailingOriginalStorage(LocalFilesystemStorage):
            def write_file(self, key: str, src_path: Path) -> None:
                if key.endswith(".tar.xz"):
                    raise OSError("simulated original upload failure")
                super().write_file(key, src_path)

        storage = _FailingOriginalStorage(tmp_path / "data")
        with (
            EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server,
            EverefReferenceClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = acquire_reference_archives(storage=storage, client=client)

        assert "2026-01-01" in summary.failed_archives
        assert not storage.exists(REFERENCE_ARCHIVES_INDEX_KEY)
        assert load_reference_archives_index(storage) == {}

    def test_download_workers_concurrency_serializes_index_updates(self, tmp_path: Path) -> None:
        a1 = make_reference_tar_xz({"types.json": json.dumps({"1": {"type_id": 1}})})
        a2 = make_reference_tar_xz({"types.json": json.dumps({"2": {"type_id": 2}})})
        a3 = make_reference_tar_xz({"types.json": json.dumps({"3": {"type_id": 3}})})

        h1 = hashlib.sha256(a1).hexdigest()
        h2 = hashlib.sha256(a2).hexdigest()
        h3 = hashlib.sha256(a3).hexdigest()

        year_files = {
            2024: [
                _index_file_entry(2024, "2024-03-01", a1, etag="e1"),
                _index_file_entry(2024, "2024-03-02", a2, etag="e2"),
                _index_file_entry(2024, "2024-03-03", a3, etag="e3"),
            ]
        }
        archives = {
            "/reference-data/history/2024/reference-data-2024-03-01.tar.xz": a1,
            "/reference-data/history/2024/reference-data-2024-03-02.tar.xz": a2,
            "/reference-data/history/2024/reference-data-2024-03-03.tar.xz": a3,
        }

        data_root = tmp_path / "data"
        storage = LocalFilesystemStorage(data_root)
        with (
            EverefReferenceFixtureServer(year_files=year_files, archives=archives) as server,
            EverefReferenceClient(base_url=server.base_url, max_retries=0) as client,
        ):
            summary = acquire_reference_archives(
                storage=storage,
                client=client,
                history=True,
                start_date=date(2024, 3, 1),
                download_workers=3,
            )

        assert summary.failed_archives == {}
        assert summary.retained_archives == {
            "2024-03-01": h1,
            "2024-03-02": h2,
            "2024-03-03": h3,
        }

        originals = sorted(p.name for p in (data_root / "originals/everef/reference-data").iterdir())
        assert originals == ["2024-03-01.tar.xz", "2024-03-02.tar.xz", "2024-03-03.tar.xz"]
        assert sorted(load_reference_archives_index(storage).keys()) == [
            "2024-03-01",
            "2024-03-02",
            "2024-03-03",
        ]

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

        config = EverefReferencesCliConfig(
            storage=StorageCliConfig(
                local=False,
                s3_bucket="eve-market-test",
                s3_endpoint_url="http://127.0.0.1:1",
                s3_region="us-east-1",
            ),
            everef_base_url="http://127.0.0.1:1",
            history=False,
            http_timeout_seconds=1.0,
            http_max_retries=0,
        )

        with pytest.raises(EndpointConnectionError):
            run_pipeline(config)

        assert not local_root.exists()
