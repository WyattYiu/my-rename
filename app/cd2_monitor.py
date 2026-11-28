"""Watch local CloudDrive2 mount points and aggregate change events.

NanShare's CD2 helper talks to a local CD2 service.  my-rename does not need
to bundle CloudDrive2: it can watch the already-mounted local directories and
use the CD2 URL only for a connectivity check.  This module deliberately uses
the filesystem, so it works with CD2, rclone, or a plain local bind mount.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

import httpx


@dataclass
class ChangeEvent:
    ts: float
    kind: str
    path: str
    size: int = 0


class CD2Monitor:
    def __init__(
        self,
        dirs: list[str],
        *,
        interval: float = 5.0,
        max_events: int = 500,
        max_files: int = 50_000,
    ) -> None:
        self.dirs = [os.path.normpath(item) for item in dirs if str(item).strip()]
        self.interval = max(0.1, float(interval))
        self.max_events = max(10, int(max_events))
        self.max_files = max(100, int(max_files))
        self.events: deque[ChangeEvent] = deque(maxlen=self.max_events)
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._snapshot: dict[str, tuple[float, int]] = {}
        self.started_at: float = 0.0
        self.last_scan: float = 0.0
        self.truncated = False

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _scan(self) -> dict[str, tuple[float, int]]:
        snapshot: dict[str, tuple[float, int]] = {}
        self.truncated = False
        for root in self.dirs:
            if not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [
                    name for name in dirnames
                    if not name.startswith(".") and name not in {"@eaDir", "#recycle"}
                ]
                for name in filenames:
                    if name.startswith(".") or name.endswith((".tmp", ".part")):
                        continue
                    path = os.path.join(dirpath, name)
                    try:
                        stat = os.stat(path)
                    except OSError:
                        continue
                    snapshot[path] = (stat.st_mtime, stat.st_size)
                    if len(snapshot) >= self.max_files:
                        self.truncated = True
                        return snapshot
        return snapshot

    def _diff(self, old: dict[str, tuple[float, int]], new: dict[str, tuple[float, int]]) -> list[ChangeEvent]:
        now = time.time()
        events: list[ChangeEvent] = []
        for path, meta in new.items():
            previous = old.get(path)
            if previous is None:
                events.append(ChangeEvent(now, "created", path, meta[1]))
            elif previous != meta:
                events.append(ChangeEvent(now, "modified", path, meta[1]))
        for path, meta in old.items():
            if path not in new:
                events.append(ChangeEvent(now, "deleted", path, meta[1]))
        return events

    async def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._snapshot = await asyncio.to_thread(self._scan)
        self.started_at = time.time()
        self.last_scan = self.started_at
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _loop(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.interval)
                    break
                except asyncio.TimeoutError:
                    pass
                new = await asyncio.to_thread(self._scan)
                for event in self._diff(self._snapshot, new):
                    self.events.appendleft(event)
                self._snapshot = new
                self.last_scan = time.time()
        except asyncio.CancelledError:
            raise

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        return [asdict(event) for event in list(self.events)[:max(1, min(500, limit))]]

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "dirs": self.dirs,
            "interval": self.interval,
            "started_at": self.started_at,
            "last_scan": self.last_scan,
            "events": len(self.events),
            "truncated": self.truncated,
            "max_files": self.max_files,
        }


async def test_cd2(
    url: str, token: str = "", username: str = "", password: str = ""
) -> dict[str, Any]:
    url = (url or "").strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError("CD2 地址必须以 http:// 或 https:// 开头")
    if username and password:
        from .cd2_grpc import get_token
        try:
            session = await asyncio.to_thread(get_token, url, username, password)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"CD2 gRPC 登录失败：{exc}") from exc
        return {
            "ok": True,
            "status_code": 0,
            "url": url,
            "auth": "username_password",
            "target": session.get("target", ""),
            "expiration": session.get("expiration", ""),
            "note": "CD2 用户名/密码验证成功；文件监听使用本地 CD2 挂载目录",
        }
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    parsed = httpx.URL(url)
    candidates = [url]
    if parsed.host in ("localhost", "127.0.0.1", "::1"):
        candidates.append(f"{parsed.scheme}://host.docker.internal:{parsed.port or 19798}")
    last_error = ""
    for candidate in dict.fromkeys(candidates):
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=True) as client:
                response = await client.get(candidate + "/", headers=headers)
        except httpx.HTTPError as exc:
            last_error = str(exc)
            continue
        return {
            "ok": response.status_code < 500,
            "status_code": response.status_code,
            "url": candidate,
            "requested_url": url,
            "note": "CD2 Web 服务可达；文件监听使用本地 CD2 挂载目录",
        }
    hint = (
        "容器内的 localhost 指向容器自身；bridge 网络请填 NAS 的局域网 IP，"
        "或使用 http://host.docker.internal:19798（compose 已加 host-gateway）。"
    )
    raise ValueError(f"连接 CD2 失败：{last_error or '无响应'}。{hint}")
