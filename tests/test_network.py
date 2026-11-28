from __future__ import annotations

import httpx

from app.tmdb import API, TMDBClient


def test_tmdb_connectivity_test_covers_api_and_image():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/movie/550"):
            return httpx.Response(200, json={"poster_path": "/poster.jpg"})
        if request.url.host == "image.tmdb.org":
            return httpx.Response(200, content=b"image-bytes", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    client = TMDBClient("token", proxy="http://127.0.0.1:7890")
    client._client = httpx.Client(base_url=API, transport=httpx.MockTransport(handler))
    try:
        result = client.test()
    finally:
        client.close()
    assert result["ok"] is True
    assert result["api"]["ok"] is True
    assert result["image"]["ok"] is True
    assert result["proxy"] == "http://127.0.0.1:7890"
    assert result["image"]["url"].endswith("/poster.jpg")


def test_cd2_username_password_uses_grpc(monkeypatch):
    import asyncio
    from app import cd2_monitor

    def fake_token(url, username, password, timeout=8.0):
        assert username == "user"
        assert password == "pass"
        return {"token": "jwt", "expiration": "", "target": "127.0.0.1:19798"}

    monkeypatch.setattr("app.cd2_grpc.get_token", fake_token)
    result = asyncio.run(cd2_monitor.test_cd2(
        "http://127.0.0.1:19798", username="user", password="pass"
    ))
    assert result["ok"] is True
    assert result["auth"] == "username_password"
    assert result["target"] == "127.0.0.1:19798"
