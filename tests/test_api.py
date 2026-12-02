from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def test_health_settings_and_validation(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["ok"] is True

        status = client.get("/api/status")
        assert status.status_code == 200
        assert status.json()["version"]

        settings = client.get("/api/settings").json()
        assert "roots" in settings
        assert "tmdb_token" not in settings
        assert settings["tmdb_token_set"] in (True, False)

        bad = client.put("/api/settings", json={"roots": [{"name": "bad", "path": "relative"}]})
        assert bad.status_code == 400

        probe = client.post("/api/probe", json={"path": "/etc/passwd"})
        assert probe.status_code == 400

        apply = client.post("/api/apply", json={"plan_id": "missing"})
        assert apply.status_code == 404

        scan = client.post("/api/scan", json={"root": "/etc"})
        assert scan.status_code == 400


def test_settings_cd2_proxy_and_template_preview(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        public = client.get("/api/settings").json()
        assert "cd2_password" not in public
        assert public["cd2_password_set"] is False

        rematch = client.post("/api/rematch", json={"paths": ["/tmp/x.mkv"]})
        assert rematch.status_code == 400

        bad_proxy = client.put("/api/settings", json={"proxy_url": "socks5://127.0.0.1:1080"})
        assert bad_proxy.status_code == 400
        bad_image = client.get("/api/tmdb/image", params={"path": "../etc/passwd"})
        assert bad_image.status_code == 400
        bad_size = client.get("/api/tmdb/image", params={"path": "/x.jpg", "size": "huge"})
        assert bad_size.status_code == 400

        preview = client.post("/api/templates/preview", json={})
        assert preview.status_code == 200
        assert preview.json()["movie"]["file"].endswith(".mkv")
        assert "Season 1" in preview.json()["organize"]["tv_path"]

        root = tmp_path / "cd2"
        root.mkdir()
        (root / "115").mkdir()
        client.put("/api/settings", json={"cd2_root": str(root)})
        started = client.post("/api/cd2/start")
        assert started.status_code == 200
        assert started.json()["monitor"]["dirs"] == [str(root)]
        client.post("/api/cd2/stop")

        saved_cd2 = client.put("/api/settings", json={
            "cd2_username": "user@example.com",
            "cd2_password": "secret",
        })
        assert saved_cd2.status_code == 200
        public = client.get("/api/settings").json()
        assert public["cd2_username"] == "user@example.com"
        assert public["cd2_password_set"] is True
        assert "cd2_password" not in public

def test_index_and_assets(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        index = client.get("/")
        assert index.status_code == 200
        assert "my-rename" in index.text
        script = client.get("/assets/app.js")
        assert script.status_code == 200
        assert "startRootScan" in script.text


def test_basic_auth(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("WEB_PASSWORD", "secret")
    monkeypatch.setenv("WEB_USERNAME", "admin")
    app = create_app(str(data))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/status", auth=("admin", "wrong")).status_code == 401
        assert client.get("/api/status", auth=("admin", "secret")).status_code == 200


def _wait_job(client, job_id):
    import time

    for _ in range(200):
        response = client.get(f"/api/jobs/{job_id}")
        if response.status_code != 200:
            return None
        data = response.json()
        if data["status"] in ("done", "error", "cancelled"):
            return data
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish")


def test_rescan_and_root_removal_clear_scan_job_records(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    root = tmp_path / "library"
    root.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        client.put("/api/settings", json={"roots": [{"name": "lib", "path": str(root)}]})

        first = client.post("/api/scan", json={"root": str(root)}).json()["job_id"]
        assert _wait_job(client, first) is not None

        # Starting a fresh scan of the same library supersedes the old job.
        second = client.post("/api/scan", json={"root": str(root)}).json()["job_id"]
        assert client.get(f"/api/jobs/{first}").status_code == 404
        assert _wait_job(client, second) is not None

        # Removing the library also drops its scan task records.
        removed = client.put("/api/settings", json={"roots": []})
        assert removed.status_code == 200
        assert client.get(f"/api/jobs/{second}").status_code == 404


def test_matching_rules_are_shared_and_create_aliases(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    override = {
        "tmdb_id": 100,
        "media_type": "tv",
        "source_title": "My Show",
        "year": 2020,
        "manual": {"source": "WEB-DL"},
    }
    with TestClient(app) as client:
        saved = client.put("/api/overrides", json={
            "overrides": {"/library/My.Show.S01E01.mkv": override},
        })
        assert saved.status_code == 200
        restored = client.get("/api/overrides").json()["overrides"]
        assert restored["/library/My.Show.S01E01.mkv"] == override
        assert app.state.db.match_alias("my show", 2020, "tv") == 100
        assert app.state.db.match_alias("my show", 2021, "tv") is None

def test_queue_group_uses_scan_group_key(tmp_path: Path):
    """Regression: 整剧匹配跨 Season 子目录提交整理队列时，入队组键必须与
    扫描引擎的 _group_dir 一致（Season 合并到剧集根目录）。否则 defer 条目
    存在季目录键下，on_group_done 合并不到手动 override，整组会永久卡在
    「已确认待整理」且被审核闸门误判为低置信度。"""
    from app.jobs import Job

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        job = Job(id="t-queue-key", kind="scan", status="running", meta={"auto": True})
        with app.state.jobs.lock:
            app.state.jobs.jobs[job.id] = job

        season_dir = "/media/终极一班 (2005)/Season 1"
        resp = client.post(
            f"/api/jobs/{job.id}/queue",
            json={"defer": True, "items": [{"path": f"{season_dir}/E01.mkv", "mode": "inplace"}]},
        )
        assert resp.status_code == 200
        # 状态键是剧集根目录，而不是 Season 子目录
        assert "/media/终极一班 (2005)" in job.auto_states
        assert season_dir not in job.auto_states
        assert job.manual_queue[0]["key"] == "/media/终极一班 (2005)"

def test_queue_group_rejected_after_scan_finished(tmp_path: Path):
    """扫描收尾后 queue worker 即将退出，入队必须 409，否则条目无人消费、
    文件永久卡「已确认待整理」。"""
    from app.jobs import Job

    data = tmp_path / "data"
    data.mkdir()
    app = create_app(str(data))
    with TestClient(app) as client:
        job = Job(id="t-queue-closed", kind="scan", status="running", meta={"auto": True})
        job.queue_closed = True
        with app.state.jobs.lock:
            app.state.jobs.jobs[job.id] = job

        resp = client.post(
            f"/api/jobs/{job.id}/queue",
            json={"items": [{"path": "/media/movie/file.mkv", "mode": "inplace"}]},
        )
        assert resp.status_code == 409
        assert "已结束" in resp.json()["detail"]
