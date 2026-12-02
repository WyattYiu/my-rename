from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.db import Database
from app.renamer import (
    PlanError, apply_plan, build_plan, recover_interrupted_batches, undo_batch,
)
from app.tmdb import TMDBClient


class FakeProbe:
    def probe(self, path: str, **kwargs):
        return {
            "video": {
                "resolution": "2160p",
                "codec": "HEVC",
                "codec_short": "H.265",
                "bit_depth": 10,
                "fps_text": "23.976",
                "width": 3840,
                "height": 2160,
                "hdr": {
                    "label": "DV P8.HDR10",
                    "display": "Dolby Vision P8 · HDR10",
                    "dolby_vision": {"profile": 8, "compatibility": "HDR10", "settings": "BL+RPU"},
                },
            },
            "audios": [
                {
                    "label": "TrueHD7.1.Atmos",
                    "codec": "TrueHD",
                    "codec_display": "TrueHD",
                    "channel_layout": "7.1",
                    "language": "en",
                    "atmos": True,
                }
            ],
            "best_audio_index": 0,
            "container": "MKV",
            "duration": 7200,
                        "warnings": [],
            "evidence": {},
        }


@pytest.fixture()
def env(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    settings = Settings(
        str(data / "config.json"),
        {
            "roots": [{"name": "test", "path": str(root)}],
            "min_size_mb": 0,
            "strict_validation": False,
        "strict_validation": False,
            "include_tmdb_tag": False,
            "movie_template": "{title} ({year}) {resolution} {hdr} {audio}",
            "tv_template": "{title} - S{season:02d}E{episode:02d}[ - {episode_title}] {resolution} {hdr} {audio}",
            "movie_folder_template": "{title} ({year})",
            "tv_folder_template": "{title} ({year})",
            "rename_sidecars": True,
            "rename_folders": False,
        },
    )
    settings.save()
    db = Database(str(data / "test.db"))
    db.init()
    return root, settings, db


def _make_file(folder: Path, name: str, content: bytes = b"video") -> Path:
    path = folder / name
    path.write_bytes(content)
    return path


def test_plan_dry_run_and_real_apply_then_undo(env):
    root, settings, db = env
    source = _make_file(root, "Old.Movie.2023.1080p.WEB-DL.mkv")
    sidecar = _make_file(root, "Old.Movie.2023.1080p.WEB-DL.zh.nfo", b"1")

    plan = build_plan(
        [{"path": str(source), "title": "新电影", "year": 2023, "media_type": "movie"}],
        settings,
        db,
        FakeProbe(),
        TMDBClient(""),
    )
    assert plan["summary"]["ok"] == 2
    file_op = next(op for op in plan["ops"] if op["kind"] == "file")
    assert Path(file_op["target"]).name == "新电影 (2023) 2160p DV P8.HDR10 TrueHD7.1.Atmos.mkv"
    sidecar_op = next(op for op in plan["ops"] if op["kind"] == "sidecar")
    assert Path(sidecar_op["target"]).name.endswith(".zh.nfo")

    preview = apply_plan(plan, db, dry_run=True)
    assert preview["summary"]["would_rename"] == 2
    assert source.exists() and sidecar.exists()

    result = apply_plan(plan, db, dry_run=False, confirm=True)
    assert result["summary"]["renamed"] == 2
    assert result["batch_id"]
    assert not source.exists()
    assert Path(file_op["target"]).exists()
    assert Path(sidecar_op["target"]).exists()
    assert db.get_batch(result["batch_id"])["operations"][0]["status"] == "renamed"

    undone = undo_batch(result["batch_id"], db)
    assert undone["summary"]["restored"] == 2
    assert source.exists() and sidecar.exists()
    assert not Path(file_op["target"]).exists()


def test_subtitle_files_are_not_renamed(env):
    root, settings, db = env
    source = _make_file(root, "Movie.2023.1080p.WEB-DL.mkv")
    subtitle = _make_file(root, "Movie.2023.1080p.WEB-DL.zh.srt", b"1")
    plan = build_plan(
        [{"path": str(source), "title": "Movie", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    assert not [op for op in plan["ops"] if op["kind"] == "sidecar"]
    apply_plan(plan, db, dry_run=False, confirm=True)
    assert subtitle.exists()
    assert subtitle.read_bytes() == b"1"


def test_apply_requires_confirmation(env):
    root, settings, db = env
    source = _make_file(root, "Movie.2023.1080p.mkv")
    plan = build_plan(
        [{"path": str(source), "title": "Movie", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    with pytest.raises(PlanError):
        apply_plan(plan, db, dry_run=False, confirm=False)


def test_conflict_is_not_overwritten(env):
    root, settings, db = env
    source = _make_file(root, "Old.Movie.2023.1080p.mkv")
    _make_file(root, "新电影 (2023) 2160p DV P8.HDR10 TrueHD7.1.Atmos.mkv", b"existing")

    plan = build_plan(
        [{"path": str(source), "title": "新电影", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    assert plan["summary"]["conflict"] == 1
    result = apply_plan(plan, db, dry_run=False, confirm=True)
    assert result["summary"]["renamed"] == 0
    assert result["summary"]["skipped"] == 1
    assert source.exists()
    assert Path(root / "新电影 (2023) 2160p DV P8.HDR10 TrueHD7.1.Atmos.mkv").read_bytes() == b"existing"


def test_plan_skips_without_tmdb_match(env):
    root, settings, db = env
    source = _make_file(root, "Movie.2023.1080p.WEB-DL.H.265.mkv")
    plan = build_plan(
        [{"path": str(source)}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    assert plan["ops"] == []
    assert any("TMDB" in warning for warning in plan["warnings"])


def test_path_outside_roots_is_ignored(env, tmp_path):
    _root, settings, db = env
    outside = _make_file(tmp_path, "Outside.2023.1080p.mkv")
    plan = build_plan(
        [{"path": str(outside), "title": "Outside", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    assert plan["ops"] == []
    assert plan["warnings"]


def test_folder_rename(env):
    root, settings, db = env
    settings.update({"rename_folders": True})
    folder = root / "Old.Movie.2023.1080p.WEB-DL"
    folder.mkdir()
    source = _make_file(folder, "Old.Movie.2023.1080p.WEB-DL.mkv")

    plan = build_plan(
        [{"path": str(source), "title": "新电影", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    folder_ops = [op for op in plan["ops"] if op["kind"] == "folder"]
    assert len(folder_ops) == 1
    target_folder = Path(folder_ops[0]["target"])
    assert target_folder.name == "新电影 (2023)"

    result = apply_plan(plan, db, dry_run=False, confirm=True)
    assert result["summary"]["renamed"] >= 2
    assert target_folder.is_dir()
    assert (target_folder / "新电影 (2023) 2160p DV P8.HDR10 TrueHD7.1.Atmos.mkv").exists()


def test_two_videos_in_folder_do_not_trigger_folder_rename(env):
    root, settings, db = env
    settings.update({"rename_folders": True})
    folder = root / "Old.Movie.2023.1080p.WEB-DL"
    folder.mkdir()
    source = _make_file(folder, "Old.Movie.2023.1080p.WEB-DL.mkv")
    _make_file(folder, "Old.Movie.2023.1080p.WEB-DL.extra.mkv")

    plan = build_plan(
        [{"path": str(source), "title": "新电影", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    assert not [op for op in plan["ops"] if op["kind"] == "folder"]


def test_batch_cannot_be_undone_twice(env):
    root, settings, db = env
    source = _make_file(root, "Movie.2023.1080p.mkv")
    plan = build_plan(
        [{"path": str(source), "title": "Movie", "year": 2023}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    result = apply_plan(plan, db, dry_run=False, confirm=True)
    undo_batch(result["batch_id"], db)
    with pytest.raises(PlanError):
        undo_batch(result["batch_id"], db)


def test_interrupted_apply_is_reconciled_and_undoable(env, monkeypatch):
    root, settings, db = env
    source = _make_file(root, "Movie.2023.1080p.mkv")
    plan = build_plan(
        [{"path": str(source), "title": "Recovered", "year": 2023, "media_type": "movie"}],
        settings, db, FakeProbe(), TMDBClient(""),
    )
    target = Path(plan["ops"][0]["target"])
    from app import renamer
    original_rename = renamer._rename

    def crash_after_rename(source_path, target_path):
        batch_id = db.running_batches()[0]
        operation = db.get_batch(batch_id)["operations"][0]
        assert operation["status"] == "pending"
        original_rename(source_path, target_path)
        raise RuntimeError("simulated process interruption")

    monkeypatch.setattr(renamer, "_rename", crash_after_rename)
    with pytest.raises(RuntimeError, match="simulated"):
        apply_plan(plan, db, dry_run=False, confirm=True)

    assert target.exists() and not source.exists()
    assert db.list_batches()[0]["status"] == "running"
    recovery = recover_interrupted_batches(db)
    assert recovery["renamed"] == 1
    batch = db.list_batches()[0]
    assert batch["status"] == "done"
    assert batch["summary"]["renamed"] == 1

    monkeypatch.setattr(renamer, "_rename", original_rename)
    undone = undo_batch(batch["id"], db)
    assert undone["summary"]["restored"] == 1
    assert source.exists() and not target.exists()
