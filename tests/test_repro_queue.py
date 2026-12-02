from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import create_app
from app.scanner import ScanItem, parse_release_name


def test_defer_group_organizes_after_group_done(tmp_path: Path, monkeypatch):
    """复现用户路径：自动扫描运行中 → 整剧匹配确认（defer 入队）→ 组完成 →
    组必须被消费整理，而不是永久卡「已确认待整理」。"""
    import app.main as main_mod

    root = tmp_path / "lib"
    show = root / "Test Show (2020)"
    show.mkdir(parents=True)
    files = []
    for ep in (1, 2):
        name = f"Test.Show.2020.S01E{ep:02d}.1080p.WEB-DL.H.264.AAC-HDR.mkv"
        f = show / name
        f.write_bytes(b"x")
        files.append(f)

    group_done_event = threading.Event()
    scan_started = threading.Event()
    release_event = threading.Event()
    captured = {}

    def fake_scan_root(root_path, settings, runner, tmdb, **kwargs):
        scan_started.set()
        on_item = kwargs.get("on_item")
        items = []
        for f in files:
            item = ScanItem(
                path=str(f), name=f.name, size=1, mtime=1.0,
                release=parse_release_name(f.name), media={},
            )
            items.append(item)
            if on_item:
                on_item(item)
        captured["items"] = items
        # 等测试入队后再触发组完成
        release_event.wait(10)
        on_group_done = kwargs.get("on_group_done")
        if on_group_done:
            on_group_done(items)
        group_done_event.set()
        return {
            "root": root_path, "mode": "inplace", "native": None,
            "items": [i.to_dict() for i in items],
            "stats": {"total": len(items), "truncated": False, "elapsed": 0},
        }

    monkeypatch.setattr(main_mod, "scan_cd2", fake_scan_root)

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        client.put("/api/settings", json={"roots": [{"name": "lib", "path": str(root)}]})
        job_id = client.post("/api/scan", json={
            "root": str(root), "auto_organize": True, "mode": "inplace",
        }).json()["job_id"]
        assert scan_started.wait(5)

        # 整剧匹配确认：defer=True 入队（组尚未完成）
        payload_items = [
            {"path": str(f), "mode": "inplace", "tmdb_id": 96761, "media_type": "tv",
             "season": 1, "episode": idx + 1, "title": None, "year": 2020, "manual": {}}
            for idx, f in enumerate(files)
        ]
        resp = client.post(f"/api/jobs/{job_id}/queue", json={"items": payload_items, "defer": True})
        assert resp.status_code == 200, resp.text

        # 触发组完成
        release_event.set()
        assert group_done_event.wait(10)

        # 等待整理完成
        for _ in range(300):
            result = client.get(f"/api/jobs/{job_id}/result")
            job = client.get(f"/api/jobs/{job_id}").json()
            if job.get("status") == "done":
                break
            time.sleep(0.05)
        assert job.get("status") == "done", job
        data_result = (result.json() or {}).get("result") or {}
        auto_states = data_result.get("auto_states") or {}
        group_key = str(show)
        status = (auto_states.get(group_key) or {}).get("status")
        assert status != "queued", f"组卡在 queued: {auto_states}"
        item_states = data_result.get("item_states") or {}
        assert all(s != "queued" for s in item_states.values()), item_states


def test_queue_entry_must_be_consumed_by_worker(tmp_path: Path, monkeypatch):
    """复现线上卡死路径：扫描运行中点「整理本组」（defer=False 入队）→
    worker 出队消费。worker 必须真正整理该组，而不是出队后丢弃、
    永久卡「已确认待整理」（点「整理本组」还会 409）。"""
    import app.main as main_mod

    root = tmp_path / "lib"
    show = root / "Iron Show (2015)"
    show.mkdir(parents=True)
    files = []
    for ep in (1, 2):
        name = f"Iron.Show.2015.S01E{ep:02d}.1080p.WEB-DL.H.264.AAC-HDR.ts"
        f = show / name
        f.write_bytes(b"x")
        files.append(f)

    scan_started = threading.Event()
    release_event = threading.Event()

    def fake_scan_root(root_path, settings, runner, tmdb, **kwargs):
        scan_started.set()
        on_item = kwargs.get("on_item")
        items = []
        for f in files:
            item = ScanItem(
                path=str(f), name=f.name, size=1, mtime=1.0,
                release=parse_release_name(f.name), media={},
            )
            items.append(item)
            if on_item:
                on_item(item)
        # 该组的目录一直未闭合：不触发 on_group_done，
        # 组只能靠 worker 从队列消费整理。
        release_event.wait(10)
        return {
            "root": root_path, "mode": "inplace", "native": None,
            "items": [i.to_dict() for i in items],
            "stats": {"total": len(items), "truncated": False, "elapsed": 0},
        }

    monkeypatch.setattr(main_mod, "scan_cd2", fake_scan_root)

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        client.put("/api/settings", json={"roots": [{"name": "lib", "path": str(root)}]})
        job_id = client.post("/api/scan", json={
            "root": str(root), "auto_organize": True, "mode": "inplace",
        }).json()["job_id"]
        assert scan_started.wait(5)

        # 整理本组：defer=False 入队
        payload_items = [
            {"path": str(f), "mode": "inplace", "tmdb_id": 112522, "media_type": "tv",
             "season": 1, "episode": idx + 1, "title": None, "year": 2015, "manual": {}}
            for idx, f in enumerate(files)
        ]
        resp = client.post(f"/api/jobs/{job_id}/queue", json={"items": payload_items, "defer": False})
        assert resp.status_code == 200, resp.text

        # 结束扫描，等待 job 完成
        release_event.set()
        job = {}
        for _ in range(300):
            result = client.get(f"/api/jobs/{job_id}/result")
            job = client.get(f"/api/jobs/{job_id}").json()
            if job.get("status") == "done":
                break
            time.sleep(0.05)
        assert job.get("status") == "done", job
        data_result = (result.json() or {}).get("result") or {}
        auto_states = data_result.get("auto_states") or {}
        group_key = str(show)
        status = (auto_states.get(group_key) or {}).get("status")
        assert status != "queued", f"组卡在 queued（worker 出队后丢弃）: {auto_states}"
        item_states = data_result.get("item_states") or {}
        assert all(s != "queued" for s in item_states.values()), item_states
