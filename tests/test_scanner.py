from __future__ import annotations

import threading
import time
from pathlib import Path

from app.config import Settings
from app.scanner import scan_cd2


class FakeProbe:
    def __init__(self):
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()

    def peek_cached(self, path, size=None, mtime=None):
        return None

    def probe_remote(self, path, url, *, size=0, mtime=0, refetch_url=None):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.08)
            return {
                "container": "MKV",
                "video": {
                    "resolution": "1080p", "codec": "H.264", "codec_short": "H.264",
                    "width": 1920, "height": 1080, "fps": 24, "fps_text": "24",
                    "bit_depth": 8, "hdr": {"label": "SDR", "display": "SDR"},
                },
                "audios": [{"label": "AAC2.0", "codec": "AAC", "channel_layout": "stereo"}],
                "best_audio_index": 0,
            }
        finally:
            with self.lock:
                self.active -= 1


class FakeTMDB:
    enabled = False


def test_scan_cd2_uses_probe_pool(monkeypatch, tmp_path: Path):
    files = [f"/115open/test/F{i:02d}.mkv" for i in range(8)]
    entries = [
        {
            "id": index, "name": Path(path).name, "path": path,
            "is_dir": False, "size": 1000, "mtime": 1,
        }
        for index, path in enumerate(files)
    ]

    def fake_list(url, path, **kwargs):
        return entries if path == "/115open/test" else []

    monkeypatch.setattr("app.scanner.list_subfiles", fake_list)
    monkeypatch.setattr("app.scanner.download_url", lambda *args, **kwargs: "http://fake/stream")

    settings = Settings(str(tmp_path / "config.json"), {
        "roots": [{"name": "test", "path": "/115open/test"}],
        "settings_version": 5,
        "concurrency": 4,
        "scan_interval": 0,
        "min_size_mb": 0,
        "probe_on_scan": True,
    })
    probe = FakeProbe()
    items = []
    groups = []
    result = scan_cd2(
        "/115open/test", settings, probe, FakeTMDB(),
        mode="inplace", on_item=items.append, on_group_done=groups.append,
    )

    # Discovery order is preserved even though probing ran in parallel.
    assert [item.name for item in items] == [Path(path).name for path in files]
    assert [item.group_index for item in items] == list(range(1, 9))
    assert max(item.group_total for item in items) == 8
    assert len(groups) == 1 and len(groups[0]) == 8
    assert 2 <= probe.peak <= 4
    assert result["stats"]["probed"] == 8
