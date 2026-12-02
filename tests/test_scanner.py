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


def test_scan_cd2_delivers_non_contiguous_show_as_one_complete_group(monkeypatch, tmp_path: Path):
    root = "/115open/test"
    tree = {
        root: [
            {"name": "My.Show.S01E01.mkv", "path": root + "/My.Show.S01E01.mkv", "is_dir": False, "size": 1000, "mtime": 1},
            {"name": "Season 1", "path": root + "/Season 1", "is_dir": True, "size": 0, "mtime": 1},
            {"name": "Z Other", "path": root + "/Z Other", "is_dir": True, "size": 0, "mtime": 1},
        ],
        root + "/Z Other": [
            {"name": "Other.Movie.2024.mkv", "path": root + "/Z Other/Other.Movie.2024.mkv", "is_dir": False, "size": 1000, "mtime": 1},
        ],
        root + "/Season 1": [
            {"name": "My.Show.S01E02.mkv", "path": root + "/Season 1/My.Show.S01E02.mkv", "is_dir": False, "size": 1000, "mtime": 1},
        ],
    }
    monkeypatch.setattr("app.scanner.list_subfiles", lambda url, path, **kwargs: tree[path])
    settings = Settings(str(tmp_path / "config.json"), {
        "roots": [{"name": "test", "path": root}],
        "concurrency": 1,
        "scan_interval": 0,
        "discover_batch_pause": 0,
        "min_size_mb": 0,
    })
    groups = []
    result = scan_cd2(
        root, settings, FakeProbe(), FakeTMDB(), fast=True, on_group_done=groups.append
    )

    # 中途即触发回调后，回调顺序变为组完成顺序（Other.Movie 先完成）；
    # 关键语义是非连续剧集仍作为完整组交付。
    assert sorted(sorted(item.name for item in group) for group in groups) == sorted(
        sorted(names) for names in [
            ["My.Show.S01E01.mkv", "My.Show.S01E02.mkv"],
            ["Other.Movie.2024.mkv"],
        ]
    )
    show_items = [item for item in result["items"] if item["name"].startswith("My.Show")]
    assert [item["group_index"] for item in show_items] == [1, 2]
    assert {item["group_total"] for item in show_items} == {2}


def test_scan_cd2_permanent_probe_error_does_not_cool_down(monkeypatch, tmp_path: Path):
    root = "/115open/test"
    entries = [{
        "name": "Broken.mkv", "path": root + "/Broken.mkv", "is_dir": False,
        "size": 1000, "mtime": 1,
    }]
    monkeypatch.setattr("app.scanner.list_subfiles", lambda *args, **kwargs: entries)
    monkeypatch.setattr("app.scanner.download_url", lambda *args, **kwargs: "http://fake/stream")
    monkeypatch.setattr(FakeProbe, "probe_remote", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("invalid media data")))
    settings = Settings(str(tmp_path / "config.json"), {
        "roots": [{"name": "test", "path": root}],
        "concurrency": 1, "scan_interval": 0, "discover_batch_pause": 0, "min_size_mb": 0,
    })
    backoffs = []
    result = scan_cd2(
        root, settings, FakeProbe(), FakeTMDB(),
        on_probe_backoff=lambda *args: backoffs.append(args),
    )
    assert backoffs == []
    assert result["stats"]["probe_permanent"] == 1
    assert result["items"][0]["error_kind"] == "permanent"

def test_scan_cd2_fires_group_done_immediately_when_probes_complete(monkeypatch, tmp_path: Path):
    """回归：CD2 原生扫描不再等整个扫描结束才触发 on_group_done。
    每组探测数达到发现阶段预计数时立即回调，早完成的组才能及时
    进入待处理并触发整理队列。"""
    events = []
    root = "/115open/test"
    tree = {
        root: [
            {"name": "Show.S01E01.mkv", "path": root + "/Show.S01E01.mkv", "is_dir": False, "size": 1000, "mtime": 1},
            {"name": "Show.S01E02.mkv", "path": root + "/Show.S01E02.mkv", "is_dir": False, "size": 1000, "mtime": 1},
            {"name": "Movies", "path": root + "/Movies", "is_dir": True, "size": 0, "mtime": 1},
        ],
        root + "/Movies": [
            {"name": "Movie.2024.mkv", "path": root + "/Movies/Movie.2024.mkv", "is_dir": False, "size": 1000, "mtime": 1},
        ],
    }

    def on_item(item):
        events.append(("item", item.name))

    def on_group_done(group):
        events.append(("group", tuple(item.name for item in group)))

    monkeypatch.setattr("app.scanner.list_subfiles", lambda url, path, **kwargs: tree[path])
    settings = Settings(str(tmp_path / "config.json"), {
        "roots": [{"name": "test", "path": root}],
        "concurrency": 1,
        "scan_interval": 0,
        "discover_batch_pause": 0,
        "min_size_mb": 0,
    })
    scan_cd2(root, settings, FakeProbe(), FakeTMDB(), fast=True, on_item=on_item, on_group_done=on_group_done)

    # 每组最后一个文件处理后、下一个文件开始前，on_group_done 必须已经发生
    # （而不是等扫描收尾）
    def next_item_index(name):
        idx = next(i for i, e in enumerate(events) if e == ("item", name))
        return next((i for i, e in enumerate(events[idx + 1:], idx + 1) if e[0] == "item"), len(events))

    movie_bound = next_item_index("Movie.2024.mkv")
    assert ("group", ("Movie.2024.mkv",)) in events[:movie_bound]
    show_bound = next_item_index("Show.S01E02.mkv")
    assert ("group", ("Show.S01E01.mkv", "Show.S01E02.mkv")) in events[:show_bound]
    # 收尾不重复触发
    assert sum(1 for e in events if e[0] == "group") == 2

def test_scan_cd2_beyond_segment_size_not_truncated(monkeypatch, tmp_path: Path):
    """回归：扫描不再在 max_scan_files（单段大小）处截断——
    超过 5000 的目录全量枚举，所有文件进结果、无 truncated 标记。"""
    root = "/115open/big"
    entries = [
        {"name": f"Big.Show.S01E{index:04d}.mkv", "path": f"{root}/Big.Show.S01E{index:04d}.mkv",
         "is_dir": False, "size": 1000, "mtime": 1}
        for index in range(1, 6001)
    ]
    monkeypatch.setattr("app.scanner.list_subfiles", lambda url, path, **kwargs: entries)
    settings = Settings(str(tmp_path / "config.json"), {
        "roots": [{"name": "big", "path": root}],
        "concurrency": 1,
        "scan_interval": 0,
        "discover_batch_pause": 0,
        "min_size_mb": 0,
        "max_scan_files": 5000,
    })
    result = scan_cd2(root, settings, FakeProbe(), FakeTMDB(), fast=True)
    assert len(result["items"]) == 6000
    assert result["stats"]["truncated"] is False
