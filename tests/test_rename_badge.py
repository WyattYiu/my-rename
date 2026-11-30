"""Regression: 手动补全片源（如 WEB-DL）整理后，列表徽标不能丢失。

根因：改名成功后扫描结果条目仍保留旧文件名解析出的 release/proposed，
前端 override 被清除/修剪后，片源徽标失去数据来源。修复会在扫描收尾时
按新文件名刷新 result.items 的 name/release/proposed。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.models import ScanItem, TMDBMatch
from app.naming import parse_release_name

MEDIA = {
    "container": "MKV",
    "video": {
        "resolution": "1080p", "codec": "H.264", "codec_short": "H.264",
        "width": 1920, "height": 1080, "fps": 24, "fps_text": "24",
        "bit_depth": 8, "hdr": {"label": "SDR", "display": "SDR", "sdr": True},
    },
    "audios": [{"label": "AAC2.0", "codec": "AAC", "channel_layout": "stereo"}],
    "best_audio_index": 0,
}


class FakeProbe:
    def peek_cached(self, *args, **kwargs):
        return None

    def probe(self, path, **kwargs):
        return dict(MEDIA)

    def probe_remote(self, *args, **kwargs):
        return dict(MEDIA)


class FakeTMDB:
    enabled = True

    def lookup(self, tmdb_id, media_type):
        return TMDBMatch(
            tmdb_id=int(tmdb_id), media_type=media_type,
            title="My Show", year=2020, score=1.0,
        )

    def episode(self, *args, **kwargs):
        return {"name": ""}

    def close(self):
        pass


def test_manual_source_badge_survives_organize(tmp_path: Path, monkeypatch):
    root = tmp_path / "lib"
    root.mkdir()
    # 文件名缺少片源标签 -> 扫描时 release.source 为空（缺片源）。
    name = "My.Show.S01E01.1080p.H.264.AAC.mkv"
    file = root / name
    file.write_bytes(b"x" * 1024)

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))

    monkeypatch.setattr("app.main._make_probe", lambda settings, db: FakeProbe())
    monkeypatch.setattr("app.main._make_tmdb", lambda settings, db: FakeTMDB())

    ready = threading.Event()

    def fake_scan_root(root_path, settings, runner, tmdb, *, on_item=None,
                       on_group_done=None, **kwargs):
        match = TMDBMatch(tmdb_id=123, media_type="tv", title="My Show",
                          year=2020, score=1.0)
        item = ScanItem(
            path=str(file), name=name, size=1024, mtime=1.0,
            release=parse_release_name(name), media=dict(MEDIA), match=match,
            group_index=1, group_total=1,
        )
        assert item.release.source == ""  # 前提：确实缺片源
        if on_item is not None:
            on_item(item)
        # 等测试把带手动片源的 defer 队列条目提交后再触发整组整理。
        ready.wait(timeout=10)
        if on_group_done is not None:
            on_group_done([item])
        return {
            "root": root_path, "mode": "inplace",
            "items": [item.to_dict()],
            "stats": {"total": 1, "probed": 1, "matched": 1},
        }

    monkeypatch.setattr("app.main.scan_root", fake_scan_root)

    with TestClient(app) as client:
        put = client.put("/api/settings", json={
            "roots": [{"name": "lib", "path": str(root)}],
            "cd2_native": False,
            "min_size_mb": 0,
            "scan_interval": 0,
            "probe_on_scan": True,
            "strict_validation": True,
            "tv_template": "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
        })
        assert put.status_code == 200, put.text

        scan = client.post("/api/scan", json={
            "root": str(root), "mode": "inplace", "auto_organize": True, "fast": True,
        })
        assert scan.status_code == 200, scan.text
        job_id = scan.json()["job_id"]

        # 等扫描发现该文件（on_item 已下发 partial）。
        deadline = time.time() + 10
        seen = False
        while time.time() < deadline:
            partial = client.get(f"/api/jobs/{job_id}/partial").json()
            if partial.get("items"):
                seen = True
                break
            time.sleep(0.02)
        assert seen, "扫描未下发待整理文件"

        # 手动确认：补全片源 WEB-DL，整剧 defer 入队。
        queue = client.post(f"/api/jobs/{job_id}/queue", json={
            "items": [{
                "path": str(file), "media_type": "tv", "tmdb_id": 123,
                "season": 1, "episode": 1, "manual": {"source": "WEB-DL"},
            }],
            "defer": True,
        })
        assert queue.status_code == 200, queue.text
        ready.set()

        # 等任务完成。
        deadline = time.time() + 15
        status = ""
        while time.time() < deadline:
            job = client.get(f"/api/jobs/{job_id}").json()
            status = job.get("status")
            if status in ("done", "error", "cancelled"):
                break
            time.sleep(0.02)
        assert status == "done", f"任务未成功完成：{status}"

        result = client.get(f"/api/jobs/{job_id}/result").json()["result"]
        item = result["items"][0]
        # 修复点：结果条目按新文件名刷新，片源徽标数据来源恢复。
        assert item["release"]["source"] == "WEB-DL", item["release"]
        assert "WEB-DL" in item["name"], item["name"]
        assert "WEB-DL" in item["proposed"], item["proposed"]
        assert item.get("organized") is True
        # 新文件确实落盘且名称含手动片源。
        assert not file.exists()
        assert any("WEB-DL" in p.name for p in root.iterdir())


def test_multi_version_defer_override_scoped_per_path(tmp_path: Path, monkeypatch):
    """同季集两个版本各自 defer 补全不同片源，不能跨版本覆盖。"""
    root = tmp_path / "lib"
    root.mkdir()
    name_a = "My.Show.S01E01.2160p.H.265.DV.10bit.25fps.AAC.mkv"
    name_b = "My.Show.S01E01.2160p.H.265.HDR10.10bit.50fps.AAC.mkv"
    file_a = root / name_a
    file_b = root / name_b
    file_a.write_bytes(b"x" * 1024)
    file_b.write_bytes(b"x" * 1024)

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    monkeypatch.setattr("app.main._make_probe", lambda settings, db: FakeProbe())
    monkeypatch.setattr("app.main._make_tmdb", lambda settings, db: FakeTMDB())

    ready = threading.Event()

    def fake_scan_root(root_path, settings, runner, tmdb, *, on_item=None,
                       on_group_done=None, **kwargs):
        match = TMDBMatch(tmdb_id=123, media_type="tv", title="My Show",
                          year=2020, score=1.0)
        items = []
        for f, n in ((file_a, name_a), (file_b, name_b)):
            it = ScanItem(path=str(f), name=n, size=1024, mtime=1.0,
                          release=parse_release_name(n), media=dict(MEDIA),
                          match=match, group_index=len(items) + 1, group_total=2)
            assert it.release.source == ""
            items.append(it)
            if on_item is not None:
                on_item(it)
        ready.wait(timeout=10)
        if on_group_done is not None:
            on_group_done(items)
        return {"root": root_path, "mode": "inplace",
                "items": [i.to_dict() for i in items],
                "stats": {"total": 2, "probed": 2, "matched": 2}}

    monkeypatch.setattr("app.main.scan_root", fake_scan_root)

    with TestClient(app) as client:
        assert client.put("/api/settings", json={
            "roots": [{"name": "lib", "path": str(root)}],
            "cd2_native": False, "min_size_mb": 0, "scan_interval": 0,
            "probe_on_scan": True, "strict_validation": True,
            "tv_template": "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
        }).status_code == 200
        job_id = client.post("/api/scan", json={
            "root": str(root), "mode": "inplace", "auto_organize": True, "fast": True,
        }).json()["job_id"]

        deadline = time.time() + 10
        while time.time() < deadline:
            if len(client.get(f"/api/jobs/{job_id}/partial").json().get("items", [])) >= 2:
                break
            time.sleep(0.02)

        # 两个版本子组分别 defer 提交不同片源。
        for f, src in ((file_a, "WEB-DL"), (file_b, "BluRay")):
            r = client.post(f"/api/jobs/{job_id}/queue", json={
                "items": [{"path": str(f), "media_type": "tv", "tmdb_id": 123,
                           "season": 1, "episode": 1, "manual": {"source": src}}],
                "defer": True,
            })
            assert r.status_code == 200, r.text
        ready.set()

        deadline = time.time() + 15
        status = ""
        while time.time() < deadline:
            status = client.get(f"/api/jobs/{job_id}").json().get("status")
            if status in ("done", "error", "cancelled"):
                break
            time.sleep(0.02)
        assert status == "done", status

        result = client.get(f"/api/jobs/{job_id}/result").json()["result"]
        by_path = {i["path"]: i for i in result["items"]}
        assert by_path[str(file_a)]["release"]["source"] == "WEB-DL"
        assert by_path[str(file_b)]["release"]["source"] == "BluRay"
        assert "WEB-DL" in by_path[str(file_a)]["name"]
        assert "BluRay" in by_path[str(file_b)]["name"]
