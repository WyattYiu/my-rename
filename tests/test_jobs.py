from __future__ import annotations

import threading
import time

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


def test_waiting_job_automatically_starts_after_active_job(tmp_path):
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    manager = JobManager(db, max_workers=2)
    gate = threading.Event()
    calls = []

    def first(progress, cancel):
        calls.append("first")
        gate.wait(5)

    def second(progress, cancel):
        calls.append("second")

    one = manager.submit("scan", first, limit=1, queue=True)
    two = manager.submit("scan", second, limit=1, queue=True)
    assert two.status == "queued" and two.queue_position == 1
    assert manager.pause_all(True) == 2
    assert one.paused and two.paused
    assert manager.pause_all(False) == 2
    gate.set()
    for _ in range(200):
        if two.status == "done":
            break
        time.sleep(0.01)
    assert calls == ["first", "second"]
    assert two.status == "done"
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


def test_partial_paging_versioned_states_and_terminal_eviction(tmp_path):
    from app.jobs import VersionedDict

    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    manager = JobManager(db, max_workers=1, terminal_ttl=10)

    start = threading.Event()
    holder = {}

    def run(progress, cancel):
        start.wait(2)
        job = holder["job"]
        job.partial.extend({"path": f"/{index}.mkv"} for index in range(1200))
        job.auto_states = VersionedDict()
        job.auto_states["/a"] = {"status": "probing"}
        job.auto_states["/b"] = {"status": "probing"}
        first_revision = job.auto_states.revision
        job.auto_states["/a"] = {"status": "done"}
        assert job.auto_states.changes_since(first_revision) == {"/a": {"status": "done"}}
        return {"items": job.partial}

    job = manager.submit("scan", run)
    holder["job"] = job
    start.set()
    for _ in range(100):
        if job.status == "done":
            break
        time.sleep(0.01)
    assert job.status == "done"
    page, total = manager.partial_page(job.id, since=500)
    assert len(page) == 500 and total == 1200
    manager.executor.shutdown(wait=True)
    db.upsert_job(job.id, kind="scan", status="done", result=job.result, created_at=job.created_at)
    job.updated_at = time.time() - 20
    assert manager.get(job.id)["status"] == "done"
    assert job.id not in manager.jobs
    assert len(manager.result(job.id)["items"]) == 1200
    db.close()


def test_auto_organize_requires_trusted_match_and_bounded_group():
    from app.main import AUTO_ORGANIZE_MAX_FILES, auto_group_review_reason
    from app.models import ScanItem, TMDBMatch

    low = ScanItem(path="/show/e01.mkv", match=TMDBMatch(tmdb_id=1, auto=False))
    assert "低置信度" in auto_group_review_reason([low], {})
    assert auto_group_review_reason([low], {low.path: {"tmdb_id": 1}}) == ""
    low.match.auto = True
    assert auto_group_review_reason([low], {}) == ""
    unmatched = ScanItem(path="/show/e02.mkv")
    assert "未匹配" in auto_group_review_reason([unmatched], {})
    many = [ScanItem(path=f"/show/{index}.mkv") for index in range(AUTO_ORGANIZE_MAX_FILES + 1)]
    assert "上限" in auto_group_review_reason(many, {})
