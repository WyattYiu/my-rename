from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.scanner import ScanItem, parse_release_name


def test_worker_survives_plan_failure(tmp_path: Path, monkeypatch):
    """回归：计划生成阶段抛异常不得杀死队列 worker——
    第一组失败归为 error，第二组仍被正常消费整理。"""
    import app.main as main_mod

    root = tmp_path / "lib"
    shows = []
    all_files = []
    for n in ("Show A", "Show B"):
        show = root / f"{n} (2020)"
        show.mkdir(parents=True)
        fs = []
        for ep in (1,):
            f = show / f"{n.replace(' ', '.')}.2020.S01E{ep:02d}.1080p.WEB-DL.H.264.AAC.mkv"
            f.write_bytes(b"x")
            fs.append(f)
        shows.append(show)
        all_files.append(fs)

    scan_started = threading.Event()
    release_event = threading.Event()
    group_done_event = threading.Event()

    def fake_scan_cd2(root_path, settings, runner, tmdb, **kwargs):
        scan_started.set()
        on_item = kwargs.get("on_item")
        items = []
        for fs in all_files:
            for f in fs:
                item = ScanItem(path=str(f), name=f.name, size=1, mtime=1.0,
                                release=parse_release_name(f.name), media={})
                items.append(item)
                if on_item:
                    on_item(item)
        release_event.wait(10)
        on_group_done = kwargs.get("on_group_done")
        if on_group_done:
            # 真实扫描器按目录逐组回调
            by_dir = {}
            for item in items:
                by_dir.setdefault(str(Path(item.path).parent), []).append(item)
            for group in by_dir.values():
                on_group_done(group)
        group_done_event.set()
        return {"root": root_path, "mode": "inplace", "native": "cd2",
                "items": [i.to_dict() for i in items],
                "stats": {"total": len(items), "truncated": False, "elapsed": 0}}

    def fake_build_plan_cd2(*args, **kwargs):
        requests = args[0]
        first = str(requests[0].get("path") or "")
        if "Show.A" in first:
            raise ValueError("CD2 FindFileByPath 失败：模拟网络抖动")
        return {"summary": {"files": len(requests), "conflict": 0, "same": 0},
                "ops": [{"source": r["path"], "target": r["path"] + ".x",
                         "kind": "file", "status": "ok", "mode": "inplace"} for r in requests]}

    monkeypatch.setattr(main_mod, "scan_cd2", fake_scan_cd2)
    monkeypatch.setattr(main_mod, "build_plan_cd2", fake_build_plan_cd2)

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        client.put("/api/settings", json={"roots": [{"name": "lib", "path": str(root)}]})
        job_id = client.post("/api/scan", json={
            "root": str(root), "auto_organize": True, "mode": "inplace"}).json()["job_id"]
        assert scan_started.wait(5)

        for fs in all_files:
            payload_items = [
                {"path": str(f), "mode": "inplace", "tmdb_id": 96761, "media_type": "tv",
                 "season": 1, "episode": 1, "title": None, "year": 2020, "manual": {}}
                for f in fs
            ]
            resp = client.post(f"/api/jobs/{job_id}/queue", json={"items": payload_items, "defer": True})
            assert resp.status_code == 200, resp.text

        release_event.set()
        assert group_done_event.wait(10)
        for _ in range(300):
            job = client.get(f"/api/jobs/{job_id}").json()
            if job.get("status") == "done":
                break
            time.sleep(0.05)
        assert job.get("status") == "done", job
        result = (client.get(f"/api/jobs/{job_id}/result").json() or {}).get("result") or {}
        auto_states = result.get("auto_states") or {}
        statuses = {k: (v or {}).get("status") for k, v in auto_states.items()}
        a_status = next(v for k, v in statuses.items() if "Show A" in k)
        b_status = next(v for k, v in statuses.items() if "Show B" in k)
        assert a_status == "error", statuses          # 第一组失败但已消费
        assert b_status != "queued", statuses  # 第二组仍被消费，worker 存活
        assert all(s != "queued" for s in statuses.values()), statuses
