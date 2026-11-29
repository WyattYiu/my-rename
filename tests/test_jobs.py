from __future__ import annotations

import threading

from app.db import Database
from app.jobs import JobManager


def test_scan_submit_respects_limit(tmp_path):
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    manager = JobManager(db, max_workers=2)
    gate = threading.Event()

    def run(progress, cancel):
        gate.wait(5)

    first = manager.submit("scan", run, limit=1)
    second = manager.submit("scan", run, limit=1)
    assert first is not None
    assert second is None

    gate.set()
    manager.executor.shutdown(wait=True)
    db.close()


def test_group_override_applies_to_every_episode():
    from app.jobs import apply_group_override, group_override

    override = group_override([{
        "path": "/115open/show/S01E01.mkv",
        "manual": {"source": "WEB-DL"},
        "tmdb_id": 100088,
        "media_type": "tv",
        "title": "最后生还者",
        "year": 2023,
    }])
    merged = apply_group_override(
        {"path": "/115open/show/S01E02.mkv", "manual": {"resolution": "2160p"}},
        override,
    )
    assert merged["manual"] == {"resolution": "2160p", "source": "WEB-DL"}
    assert merged["tmdb_id"] == 100088
    assert merged["media_type"] == "tv"
    assert merged["title"] == "最后生还者"
    assert merged["year"] == 2023


def test_clear_scan_root_drops_jobs_and_probe_cache(tmp_path):
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    for job_id, status, root in (
        ("old", "cancelled", "/cloud/movie"),
        ("running", "running", "/cloud/movie"),
        ("other", "done", "/cloud/tv"),
    ):
        db.upsert_job(job_id, kind="scan", status=status, result={"items": []})
        db.set_job_meta(job_id, {"root": root})
    db.set_probe("/cloud/movie/a.mkv", 1, 1.0, {}, {"format": {}})
    db.set_probe("/cloud/movie", 1, 1.0, {}, {"format": {}})
    db.set_probe("/cloud/movie2/b.mkv", 1, 1.0, {}, {"format": {}})

    assert db.delete_scan_jobs("/cloud/movie") == 1
    assert db.get_job("old") is None
    assert db.get_job("running") is not None
    assert db.get_job("other") is not None
    assert db.delete_probe_cache_prefix("/cloud/movie") == 2
    assert db.probe_cache_count() == 1
    db.close()
