from __future__ import annotations

import asyncio
import time
from pathlib import Path

from app.cd2_monitor import CD2Monitor


def test_monitor_detects_created_and_modified(tmp_path: Path):
    root = tmp_path / "mount"
    root.mkdir()
    monitor = CD2Monitor([str(root)], interval=0.1)

    async def go():
        await monitor.start()
        await asyncio.sleep(0.15)
        target = root / "new.mkv"
        target.write_bytes(b"hello")
        await asyncio.sleep(0.35)
        target.write_bytes(b"hello world")
        await asyncio.sleep(0.35)
        await monitor.stop()
        return monitor.recent(20)

    events = asyncio.run(go())
    kinds = [event["kind"] for event in events]
    assert "created" in kinds
    assert "modified" in kinds
    assert any(event["path"].endswith("new.mkv") for event in events)


def test_monitor_stop_is_idempotent(tmp_path: Path):
    monitor = CD2Monitor([str(tmp_path)])

    async def go():
        await monitor.stop()
        await monitor.stop()

    asyncio.run(go())
    assert monitor.running is False
