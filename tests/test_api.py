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
        assert "startScan" in script.text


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
