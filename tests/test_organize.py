from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.db import Database
from app.renamer import apply_plan, build_plan, undo_batch


class FakeProbe:
    def probe(self, path):
        return {
            "video": {
                "resolution": "1080p", "codec": "H.264", "codec_short": "H.264",
                "width": 1920, "height": 1080, "fps": 24,
                "hdr": {"label": ""},
            },
            "audios": [{"label": "AAC2.0", "codec": "AAC", "channel_layout": "stereo"}],
            "best_audio_index": 0,
            "container": "MKV",
        }


def _settings(tmp_path: Path, mode: str) -> Settings:
    root = tmp_path / "library"
    root.mkdir()
    settings = Settings(str(tmp_path / "config.json"), {
        "roots": [{"name": "library", "path": str(root)}],
        "rename_mode": mode,
        "movie_template": "{title}.{year}.{resolution}.{audio}",
        "tv_template": "{title}.{year}.{season_episode}.{resolution}.{audio}",
        "organize_movie_template": "{title}.{year}.{resolution}.{audio}",
        "organize_tv_template": "{title}.{year}.{season_episode}.{resolution}.{audio}",
        "movie_folder_template": "{title} ({year})",
        "tv_folder_template": "{title} ({year})",
        "organize_movie_folder_template": "{title} ({year})",
        "organize_tv_folder_template": "{title} ({year})",
        "organize_season_folder_template": "Season {season}",
        "include_tmdb_tag": False,
        "min_size_mb": 0,
        "strict_validation": False,
    })
    return settings


def test_organize_mode_moves_file_and_undo_removes_dirs(tmp_path: Path):
    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    source = root / "Inception.2010.1080p.mkv"
    source.write_bytes(b"test")
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    plan = build_plan(
        [{"path": str(source), "title": "Inception", "year": 2010, "media_type": "movie"}],
        settings, db, FakeProbe(), None,
    )
    assert plan["settings"]["rename_mode"] == "organize"
    assert plan["ops"]
    file_op = next(op for op in plan["ops"] if op["kind"] == "file")
    target = Path(file_op["target"])
    assert target.parent.name == "Inception (2010)"
    assert target.parent != source.parent

    result = apply_plan(plan, db, dry_run=False, confirm=True)
    assert result["summary"]["error"] == 0
    assert target.exists()
    assert not source.exists()
    assert file_op["create_dirs"]
    assert target.parent.exists()

    undone = undo_batch(result["batch_id"], db)
    assert undone["summary"]["restored"] == 1
    assert source.exists()
    assert not target.exists()
    assert not target.parent.exists()


def test_inplace_mode_keeps_parent(tmp_path: Path):
    settings = _settings(tmp_path, "inplace")
    root = Path(settings.data["roots"][0]["path"])
    source = root / "Inception.2010.1080p.mkv"
    source.write_bytes(b"test")
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    plan = build_plan(
        [{"path": str(source), "title": "Inception", "year": 2010, "media_type": "movie"}],
        settings, db, FakeProbe(), None,
    )
    file_op = next(op for op in plan["ops"] if op["kind"] == "file")
    assert Path(file_op["target"]).parent == source.parent
    assert file_op["create_dirs"] == []


def test_organize_tv_creates_show_and_season_folder(tmp_path: Path):
    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    source = root / "Show.S01E03.mkv"
    source.write_bytes(b"test")
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    plan = build_plan(
        [{"path": str(source), "title": "Show", "year": 2024, "media_type": "tv",
          "season": 1, "episode": 3}],
        settings, db, FakeProbe(), None,
    )
    file_op = next(op for op in plan["ops"] if op["kind"] == "file")
    target = Path(file_op["target"])
    assert target.parent.name == "Season 1"
    assert target.parent.parent.name == "Show (2024)"
    assert target.name.startswith("Show.2024.S01E03.")


def test_plan_supports_mixed_modes_per_item(tmp_path: Path):
    settings = _settings(tmp_path, "inplace")
    root = Path(settings.data["roots"][0]["path"])
    first = root / "Movie.2024.mkv"
    second = root / "Show.S01E01.mkv"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    plan = build_plan(
        [
            {"path": str(first), "title": "Movie", "year": 2024, "media_type": "movie", "mode": "inplace"},
            {"path": str(second), "title": "Show", "year": 2024, "media_type": "tv",
             "season": 1, "episode": 1, "mode": "organize"},
        ],
        settings, db, FakeProbe(), None,
    )
    assert plan["settings"]["rename_mode"] == "mixed"
    file_ops = [op for op in plan["ops"] if op["kind"] == "file"]
    assert {op["mode"] for op in file_ops} == {"inplace", "organize"}
    organize = next(op for op in file_ops if op["mode"] == "organize")
    assert Path(organize["target"]).parent != second.parent


@pytest.mark.parametrize(
    ("context", "media_type", "expected"),
    [
        # 基本国家/地区
        ({"origin_country": ["US"]}, "movie", ["电影", "欧美电影"]),
        ({"origin_country": ["GB"]}, "movie", ["电影", "欧美电影"]),
        ({"origin_country": ["FR"]}, "movie", ["电影", "欧美电影"]),
        ({"origin_country": ["DE"]}, "movie", ["电影", "欧美电影"]),
        ({"origin_country": ["KR"]}, "movie", ["电影", "韩国电影"]),
        ({"origin_country": ["JP"]}, "movie", ["电影", "日本电影"]),
        ({"origin_country": ["HK"]}, "movie", ["电影", "港台电影"]),
        ({"origin_country": ["TW"]}, "movie", ["电影", "港台电影"]),
        ({"origin_country": ["CN"]}, "movie", ["电影", "国产电影"]),
        ({"origin_country": ["IN"]}, "movie", ["电影", "印度电影"]),
        ({"origin_country": ["TH"]}, "movie", ["电影", "泰国电影"]),
        ({"origin_country": ["SG"]}, "movie", ["电影", "其他电影"]),
        # 动画优先
        ({"genres": ["动画"], "origin_country": ["CN"]}, "movie", ["电影", "动画电影"]),
        ({"genres": ["Animation"], "origin_country": ["JP"]}, "movie", ["电影", "动画电影"]),
        ({"genres": ["动画"], "origin_country": ["CN"]}, "tv", ["剧集", "动画剧"]),
        # 合拍片：origin 为主，production 不能把美国片拉成国产
        (
            {"origin_country": ["US"], "production_countries": ["CN", "US"]},
            "movie", ["电影", "欧美电影"],
        ),
        (
            {"origin_country": ["US"], "production_countries": ["HK", "US"],
             "original_language": "en"},
            "movie", ["电影", "欧美电影"],
        ),
        (
            {"origin_country": ["CN"], "production_countries": ["CN", "HK"],
             "original_language": "zh"},
            "movie", ["电影", "国产电影"],
        ),
        # 粤语港产片：即使 origin 写成 CN/US，也归港台
        (
            {"origin_country": ["CN"], "production_countries": ["HK"],
             "original_language": "cn"},
            "movie", ["电影", "港台电影"],
        ),
        (
            {"origin_country": ["US"], "production_countries": ["HK"],
             "original_language": "cn"},
            "movie", ["电影", "港台电影"],
        ),
        (
            {"origin_country": ["CN"], "production_countries": ["TW"],
             "original_language": "cn"},
            "movie", ["电影", "港台电影"],
        ),
        # 多 origin 按 TMDB 顺序：第一个为主产国
        ({"origin_country": ["HK", "CN"]}, "movie", ["电影", "港台电影"]),
        ({"origin_country": ["CN", "HK"]}, "movie", ["电影", "国产电影"]),
        ({"origin_country": ["HK", "TW"]}, "movie", ["电影", "港台电影"]),
        (
            {"origin_country": ["TW"], "production_countries": ["CN", "HK", "TW", "US"]},
            "movie", ["电影", "港台电影"],
        ),
        ({"origin_country": ["HK"], "production_countries": ["US"]}, "movie", ["电影", "港台电影"]),
        # origin 缺失时才使用 production
        ({"production_countries": ["CN"]}, "movie", ["电影", "国产电影"]),
        ({"production_countries": ["HK"]}, "movie", ["电影", "港台电影"]),
        (
            {"production_countries": ["CN", "HK"], "original_language": "zh"},
            "movie", ["电影", "国产电影"],
        ),
        (
            {"production_countries": ["CN", "HK"], "original_language": "cn"},
            "movie", ["电影", "港台电影"],
        ),
        # 国家缺失时按 original_language 兜底
        ({"original_language": "zh"}, "movie", ["电影", "国产电影"]),
        ({"original_language": "cn"}, "movie", ["电影", "港台电影"]),
        ({"original_language": "en"}, "movie", ["电影", "欧美电影"]),
        ({"original_language": "fr"}, "movie", ["电影", "欧美电影"]),
        ({"original_language": "ko"}, "movie", ["电影", "韩国电影"]),
        ({"original_language": "ja"}, "movie", ["电影", "日本电影"]),
        ({"original_language": "th"}, "movie", ["电影", "泰国电影"]),
        ({}, "movie", ["电影", "其他电影"]),
        # 剧集
        ({"origin_country": ["US"]}, "tv", ["剧集", "美剧"]),
        ({"origin_country": ["GB"]}, "tv", ["剧集", "美剧"]),
        ({"origin_country": ["FR"]}, "tv", ["剧集", "美剧"]),
        ({"origin_country": ["KR"]}, "tv", ["剧集", "韩剧"]),
        ({"origin_country": ["JP"]}, "tv", ["剧集", "日剧"]),
        ({"origin_country": ["HK"]}, "tv", ["剧集", "港台剧"]),
        ({"origin_country": ["TW"]}, "tv", ["剧集", "港台剧"]),
        ({"origin_country": ["CN"]}, "tv", ["剧集", "国产剧"]),
        ({"origin_country": ["TH"]}, "tv", ["剧集", "泰剧"]),
        ({"origin_country": ["IN"]}, "tv", ["剧集", "其他剧"]),
        (
            {"origin_country": ["CN"], "production_countries": ["HK"],
             "original_language": "cn"},
            "tv", ["剧集", "港台剧"],
        ),
        (
            {"origin_country": ["CN"], "production_countries": ["CN", "HK"],
             "original_language": "zh"},
            "tv", ["剧集", "国产剧"],
        ),
        (
            {"origin_country": ["US"], "production_countries": ["HK", "US"],
             "original_language": "en"},
            "tv", ["剧集", "美剧"],
        ),
        ({"original_language": "zh"}, "tv", ["剧集", "国产剧"]),
    ],
)
def test_category_matrix(context, media_type, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, media_type) == expected
