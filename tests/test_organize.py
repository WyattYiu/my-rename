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
        # 电影：国家/地区基础分类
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
        # 动漫 / 纪录片提升为一级分类；动画优先于纪录片
        ({"genres": ["动画"], "origin_country": ["CN"]}, "movie", ["动漫", "国漫"]),
        ({"genres": ["Animation"], "origin_country": ["JP"]}, "movie", ["动漫", "日漫"]),
        ({"genres": ["动画"], "origin_country": ["US"]}, "movie", ["动漫", "欧美动漫"]),
        ({"genres": ["动画"], "origin_country": ["KR"]}, "movie", ["动漫", "其他动漫"]),
        ({"genres": ["纪录"], "origin_country": ["CN"]}, "movie", ["纪录片"]),
        ({"genres": ["纪录", "冒险"], "origin_country": ["US"]}, "movie", ["纪录片"]),
        ({"genres": ["动画", "纪录"], "origin_country": ["JP"]}, "movie", ["纪录片"]),
        # 电影：合拍片 origin 为主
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
        # 电影：粤语港产片，即使 origin 写成 CN/US 也归港台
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
        # 电影：多 origin 按 TMDB 顺序
        ({"origin_country": ["HK", "CN"]}, "movie", ["电影", "港台电影"]),
        ({"origin_country": ["CN", "HK"]}, "movie", ["电影", "国产电影"]),
        ({"origin_country": ["HK", "TW"]}, "movie", ["电影", "港台电影"]),
        (
            {"origin_country": ["TW"], "production_countries": ["CN", "HK", "TW", "US"]},
            "movie", ["电影", "港台电影"],
        ),
        ({"origin_country": ["HK"], "production_countries": ["US"]}, "movie", ["电影", "港台电影"]),
        # 电影：origin 缺失时才使用 production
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
        # 电影：国家缺失时按 original_language 兜底
        ({"original_language": "zh"}, "movie", ["电影", "国产电影"]),
        ({"original_language": "cn"}, "movie", ["电影", "港台电影"]),
        ({"original_language": "en"}, "movie", ["电影", "欧美电影"]),
        ({"original_language": "fr"}, "movie", ["电影", "欧美电影"]),
        ({"original_language": "ko"}, "movie", ["电影", "韩国电影"]),
        ({"original_language": "ja"}, "movie", ["电影", "日本电影"]),
        ({"original_language": "th"}, "movie", ["电影", "泰国电影"]),
        ({}, "movie", ["电影", "其他电影"]),
        # 剧集：国家/地区基础分类，其余归入其他剧
        ({"origin_country": ["US"]}, "tv", ["电视剧", "欧美剧"]),
        ({"origin_country": ["GB"]}, "tv", ["电视剧", "欧美剧"]),
        ({"origin_country": ["FR"]}, "tv", ["电视剧", "欧美剧"]),
        ({"origin_country": ["KR"]}, "tv", ["电视剧", "韩剧"]),
        ({"origin_country": ["JP"]}, "tv", ["电视剧", "日剧"]),
        ({"origin_country": ["HK"]}, "tv", ["电视剧", "港台剧"]),
        ({"origin_country": ["TW"]}, "tv", ["电视剧", "港台剧"]),
        ({"origin_country": ["CN"]}, "tv", ["电视剧", "国产剧"]),
        ({"origin_country": ["TH"]}, "tv", ["电视剧", "其他剧"]),
        ({"origin_country": ["IN"]}, "tv", ["电视剧", "其他剧"]),
        ({"origin_country": ["SG"]}, "tv", ["电视剧", "其他剧"]),
        # 动漫：一级分类，按国家拆成国漫/日漫/欧美动漫/其他动漫
        ({"genres": ["动画"], "origin_country": ["CN"]}, "tv", ["动漫", "国漫"]),
        ({"genres": ["动画"], "origin_country": ["HK"]}, "tv", ["动漫", "国漫"]),
        ({"genres": ["动画"], "origin_country": ["TW"]}, "tv", ["动漫", "国漫"]),
        ({"genres": ["动画"], "origin_country": ["JP"]}, "tv", ["动漫", "日漫"]),
        ({"genres": ["动画"], "origin_country": ["US"]}, "tv", ["动漫", "欧美动漫"]),
        ({"genres": ["Animation"], "origin_country": ["GB"]}, "tv", ["动漫", "欧美动漫"]),
        ({"genres": ["动画"], "origin_country": ["KR"]}, "tv", ["动漫", "其他动漫"]),
        ({"genres": ["动画"], "origin_country": ["SG"]}, "tv", ["动漫", "其他动漫"]),
        ({"genres": ["动画"], "original_language": "zh"}, "tv", ["动漫", "国漫"]),
        # 剧集：综艺（真人秀/脱口秀），一级分类，不再按国家分
        ({"genres": ["真人秀"], "origin_country": ["HK"]}, "tv", ["综艺"]),
        ({"genres": ["脱口秀"], "origin_country": ["TW"]}, "tv", ["综艺"]),
        ({"genres": ["真人秀"], "origin_country": ["CN"]}, "tv", ["综艺"]),
        ({"genres": ["Reality"], "origin_country": ["KR"]}, "tv", ["综艺"]),
        ({"genres": ["Talk"], "origin_country": ["US"]}, "tv", ["综艺"]),
        ({"show_type": "Reality", "origin_country": ["JP"]}, "tv", ["综艺"]),
        ({"show_type": "Talk Show", "origin_country": ["GB"]}, "tv", ["综艺"]),
        # 剧集：纪录片，一级分类，优先于综艺
        ({"genres": ["纪录"], "origin_country": ["CN"]}, "tv", ["纪录片"]),
        ({"genres": ["纪录"], "origin_country": ["GB"]}, "tv", ["纪录片"]),
        ({"genres": ["纪录"], "origin_country": ["HK"]}, "tv", ["纪录片"]),
        ({"show_type": "Documentary", "origin_country": ["US"]}, "tv", ["纪录片"]),
        (
            {"genres": ["真人秀", "纪录"], "show_type": "Reality",
             "origin_country": ["CN"]},
            "tv", ["纪录片"],
        ),
        # 动画优先于纪录片
        ({"genres": ["动画", "纪录"], "origin_country": ["JP"]}, "tv", ["纪录片"]),
        # 剧集：合拍片 origin 为主
        (
            {"origin_country": ["CN"], "production_countries": ["HK"],
             "original_language": "cn"},
            "tv", ["电视剧", "港台剧"],
        ),
        (
            {"origin_country": ["CN"], "production_countries": ["CN", "HK"],
             "original_language": "zh"},
            "tv", ["电视剧", "国产剧"],
        ),
        (
            {"origin_country": ["US"], "production_countries": ["HK", "US"],
             "original_language": "en"},
            "tv", ["电视剧", "欧美剧"],
        ),
        # 剧集：origin 缺失时才使用 production
        ({"production_countries": ["HK"]}, "tv", ["电视剧", "港台剧"]),
        (
            {"production_countries": ["CN", "HK"], "original_language": "cn"},
            "tv", ["电视剧", "港台剧"],
        ),
        # 剧集：国家缺失时按 original_language 兜底
        ({"original_language": "zh"}, "tv", ["电视剧", "国产剧"]),
        ({"original_language": "cn"}, "tv", ["电视剧", "港台剧"]),
        ({"original_language": "en"}, "tv", ["电视剧", "欧美剧"]),
        ({"original_language": "ko"}, "tv", ["电视剧", "韩剧"]),
        ({"original_language": "ja"}, "tv", ["电视剧", "日剧"]),
        ({"original_language": "th"}, "tv", ["电视剧", "其他剧"]),
        ({}, "tv", ["电视剧", "其他剧"]),
        # 语言无关：TMDB genre id 优先于本地化 genre 名称
        ({"genre_ids": [16], "origin_country": ["CN"]}, "tv", ["动漫", "国漫"]),
        ({"genre_ids": [16], "origin_country": ["JP"]}, "movie", ["动漫", "日漫"]),
        ({"genre_ids": [16, 99], "origin_country": ["CN"]}, "tv", ["纪录片"]),
        ({"genre_ids": [99], "origin_country": ["US"]}, "movie", ["纪录片"]),
        ({"genre_ids": [99], "origin_country": ["JP"]}, "tv", ["纪录片"]),
        ({"genre_ids": [10764], "origin_country": ["KR"]}, "tv", ["综艺"]),
        ({"genre_ids": [10767], "origin_country": ["US"]}, "tv", ["综艺"]),
        ({"genre_ids": [10764, 99], "origin_country": ["CN"]}, "tv", ["纪录片"]),
        # 非中/英语言下 genre 名称是本地化的，靠 id 仍能命中
        (
            {"genres": ["アニメ"], "genre_ids": [16], "origin_country": ["JP"]},
            "tv", ["动漫", "日漫"],
        ),
        (
            {"genres": ["ドキュメンタリー"], "genre_ids": [99], "origin_country": ["JP"]},
            "tv", ["纪录片"],
        ),
        (
            {"genres": ["リアリティ"], "genre_ids": [10764], "origin_country": ["JP"]},
            "tv", ["综艺"],
        ),
        # 后端字段可能是字符串，也要能解析
        ({"genre_ids": ["16"], "origin_country": ["CN"]}, "tv", ["动漫", "国漫"]),
    ],
)
def test_category_matrix(context, media_type, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, media_type) == expected


def test_proposed_folder_uses_tmdb_media_type(tmp_path: Path):
    """A filename parsed as a movie must still use TV rules when TMDB says TV."""
    from app.models import ParsedRelease, TMDBMatch
    from app.scanner import _proposed_folder

    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    parsed = ParsedRelease(raw_name="奖门人.2013.mkv", media_type="movie")
    match = TMDBMatch(
        tmdb_id=56048,
        media_type="tv",
        title="奖门人",
        year=2013,
        genres=["真人秀"],
        genre_ids=[10764],
        origin_country=["HK"],
        show_type="Reality",
    )
    folder = _proposed_folder(
        settings, parsed, None, match, str(root / "奖门人.2013.mkv"), str(root),
    )
    assert folder.endswith("综艺/奖门人 (2013)")


@pytest.mark.parametrize(
    ("context", "expected"),
    [
        ({"show_type": "News", "origin_country": ["CN"]}, ["电视剧", "其他剧"]),
        ({"show_type": "News", "genres": ["新闻"], "origin_country": ["US"]}, ["电视剧", "其他剧"]),
        # 纪录片优先于新闻
        ({"show_type": "News", "genres": ["纪录"], "origin_country": ["CN"]}, ["纪录片"]),
        # 综艺优先于新闻
        ({"show_type": "News", "genres": ["脱口秀"], "origin_country": ["US"]}, ["综艺"]),
    ],
)
def test_news_falls_back_to_other_drama(context, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, "tv") == expected


@pytest.mark.parametrize(
    ("context", "media_type", "expected"),
    [
        ({"origin_country": "US"}, "movie", ["电影", "欧美电影"]),
        ({"origin_country": "HK,CN"}, "tv", ["电视剧", "港台剧"]),
        ({"genres": "动画", "origin_country": ["CN"]}, "tv", ["动漫", "国漫"]),
        ({"genre_ids": "16,99", "origin_country": ["CN"]}, "tv", ["纪录片"]),
        ({"original_language": "zh-CN"}, "movie", ["电影", "国产电影"]),
        ({"original_language": "en-US"}, "tv", ["电视剧", "欧美剧"]),
        ({"original_language": "cn-HK"}, "tv", ["电视剧", "港台剧"]),
        ({"original_language": "yue"}, "tv", ["电视剧", "港台剧"]),
    ],
)
def test_category_input_normalization(context, media_type, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, media_type) == expected


@pytest.mark.parametrize(
    ("context", "expected"),
    [
        # SNL 这类 Scripted + 喜剧 + 新闻 的讽刺/小品节目归综艺
        ({"show_type": "Scripted", "genre_ids": [35, 10763], "origin_country": ["US"]}, ["综艺"]),
        # 普通喜剧剧集、剧情剧集不受影响
        ({"show_type": "Scripted", "genre_ids": [35], "origin_country": ["US"]}, ["电视剧", "欧美剧"]),
        ({"show_type": "Scripted", "genre_ids": [18], "origin_country": ["US"]}, ["电视剧", "欧美剧"]),
        # 纯新闻仍是其他剧
        ({"show_type": "News", "genre_ids": [10763], "origin_country": ["US"]}, ["电视剧", "其他剧"]),
    ],
)
def test_scripted_comedy_news_is_variety(context, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, "tv") == expected


def test_scripted_comedy_news_without_ids():
    from app.renamer import _category_parts
    context = {
        "show_type": "Scripted",
        "genres": ["喜剧", "新闻"],
        "origin_country": ["US"],
    }
    assert _category_parts(context, "tv") == ["综艺"]


def test_match_from_request_tries_both_types_without_media_type():
    from app.models import TMDBMatch
    from app.renamer import _match_from_request
    from app.tmdb import TMDBError

    class FakeTMDB:
        enabled = True

        def __init__(self):
            self.calls = []

        def lookup(self, tmdb_id, media_type):
            self.calls.append(media_type)
            if media_type == "tv":
                return TMDBMatch(
                    tmdb_id=tmdb_id, media_type="tv", title="奖门人", year=1997
                )
            raise TMDBError("TMDB 资源不存在（404）")

    fake = FakeTMDB()
    match, error = _match_from_request({"tmdb_id": 130507}, fake)
    assert error == ""
    assert match is not None and match.media_type == "tv"
    assert fake.calls == ["movie", "tv"]


@pytest.mark.parametrize(
    ("context", "media_type", "expected"),
    [
        # 澳门 MO 并入港台
        ({"origin_country": ["MO"]}, "movie", ["电影", "港台电影"]),
        ({"origin_country": ["MO"]}, "tv", ["电视剧", "港台剧"]),
        ({"origin_country": ["MO"], "genres": ["动画"]}, "tv", ["动漫", "国漫"]),
        ({"origin_country": ["MO"], "genres": ["动画"]}, "movie", ["动漫", "国漫"]),
        ({"production_countries": ["MO"]}, "movie", ["电影", "港台电影"]),
        (
            {"origin_country": ["CN"], "production_countries": ["MO"],
             "original_language": "cn"},
            "tv", ["电视剧", "港台剧"],
        ),
        # 电影里的真人秀 / 脱口秀进综艺
        ({"genres": ["真人秀"], "origin_country": ["CN"]}, "movie", ["综艺"]),
        ({"genres": ["脱口秀"], "origin_country": ["US"]}, "movie", ["综艺"]),
        ({"genre_ids": [10764], "origin_country": ["KR"]}, "movie", ["综艺"]),
        # 纪录片 / 动画仍然优先
        ({"genres": ["真人秀", "纪录"], "origin_country": ["CN"]}, "movie", ["纪录片"]),
        ({"genres": ["动画", "真人秀"], "origin_country": ["JP"]}, "movie", ["动漫", "日漫"]),
        # 普通电影不受影响
        ({"genres": ["喜剧"], "origin_country": ["US"]}, "movie", ["电影", "欧美电影"]),
    ],
)
def test_macau_and_movie_variety(context, media_type, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, media_type) == expected


@pytest.mark.parametrize(
    ("context", "media_type", "expected"),
    [
        # 脱口秀电影：Comedy + TMDB keyword "stand-up comedy" → 综艺
        ({"keywords": ["stand-up comedy"], "genres": ["喜剧"], "origin_country": ["US"]}, "movie", ["综艺"]),
        ({"keywords": ["stand-up comedy"], "genres": ["喜剧"], "origin_country": ["CN"]}, "movie", ["综艺"]),
        # 剧情片/纪录片不因为 keyword 被误判
        ({"keywords": ["stand-up comedy"], "genres": ["剧情"], "origin_country": ["US"]}, "movie", ["电影", "欧美电影"]),
        ({"keywords": ["stand-up comedy"], "genres": ["纪录"], "origin_country": ["US"]}, "movie", ["纪录片"]),
        # TV 脱口秀专场同样适用
        ({"keywords": ["stand-up comedy"], "genres": ["喜剧"], "show_type": "Scripted", "origin_country": ["US"]}, "tv", ["综艺"]),
        # 普通喜剧电影不触发
        ({"genres": ["喜剧"], "origin_country": ["US"]}, "movie", ["电影", "欧美电影"]),
    ],
)
def test_standup_movie_variety(context, media_type, expected):
    from app.renamer import _category_parts
    assert _category_parts(context, media_type) == expected


def test_incremental_season_organize_keeps_existing_season(tmp_path: Path):
    """Season 1 already in the target; a new scan should only move Season 2."""
    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    done = tmp_path / "done"
    show_done = done / "电视剧" / "其他剧" / "最后生还者 (2023)"
    season1 = show_done / "Season 1"
    season1.mkdir(parents=True)
    old_file = season1 / "最后生还者.2023.S01E01.1080p.AAC2.0.mkv"
    old_file.write_bytes(b"old-season")

    source = (
        root / "电视剧" / "最后生还者 (2023)" / "Season 2"
        / "The.Last.of.Us.S02E01.1080p.mkv"
    )
    source.parent.mkdir(parents=True)
    source.write_bytes(b"new-season")

    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    plan = build_plan(
        [{
            "path": str(source), "title": "最后生还者", "year": 2023,
            "media_type": "tv", "season": 2, "episode": 1,
        }],
        settings, db, FakeProbe(), None, target_root=str(done),
    )
    assert plan["summary"]["ok"] == 1
    file_op = next(op for op in plan["ops"] if op["kind"] == "file")
    target = Path(file_op["target"])
    assert target.parent.name == "Season 2"
    assert target.parent.parent.name == "最后生还者 (2023)"
    assert str(show_done) not in file_op["create_dirs"]
    assert all("Season 1" not in op["target"] for op in plan["ops"])

    result = apply_plan(plan, db, dry_run=False, confirm=True)
    assert result["summary"]["error"] == 0
    assert target.exists()
    assert old_file.exists()

    undone = undo_batch(result["batch_id"], db)
    assert undone["summary"]["restored"] == 1
    assert source.exists()
    assert not target.parent.exists()
    assert old_file.exists()


def test_cleanup_remote_dirs_removes_empty_chain(monkeypatch, tmp_path: Path):
    from app import renamer

    settings = Settings(str(tmp_path / "c.json"), {
        "settings_version": 5,
        "roots": [{"name": "library", "path": "/115open/Videos Old"}],
    })
    removed: list[str] = []

    def fake_list(url, path, **kwargs):
        if path in (
            "/115open/Videos Old/电视剧/Show/Season 2",
            "/115open/Videos Old/电视剧/Show",
        ):
            return []
        return [{"name": "keep.mkv"}]

    def fake_delete(url, path, **kwargs):
        removed.append(path)
        return {"success": True}

    monkeypatch.setattr(renamer, "list_subfiles", fake_list)
    monkeypatch.setattr(renamer, "delete_file", fake_delete)
    cleaned = renamer._cleanup_remote_dirs(
        ["/115open/Videos Old/电视剧/Show/Season 2"], settings, {},
    )
    assert cleaned == [
        "/115open/Videos Old/电视剧/Show/Season 2",
        "/115open/Videos Old/电视剧/Show",
    ]
    assert removed == cleaned


def test_group_requests_keeps_unmatched_files(tmp_path: Path):
    """一集未匹配，整部剧都不允许自动整理（回归：未匹配文件曾被剔除）。"""
    from app.jobs import collect_group_requests
    from app.models import ParsedRelease, ScanItem, TMDBMatch

    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()

    items = []
    for episode in (1, 2, 3):
        path = root / f"Show.S01E{episode:02d}.mkv"
        path.write_bytes(b"test")
        release = ParsedRelease(title="Show", year=2024, media_type="tv",
                                season=1, episode=episode)
        match = TMDBMatch(tmdb_id=100, media_type="tv", title="Show", year=2024,
                          score=1.0) if episode < 3 else None
        items.append(ScanItem(path=str(path), name=path.name,
                              release=release, match=match))

    requests = collect_group_requests(items, None, "organize")
    # 未匹配的那一集必须留在请求里，不能被悄悄剔除
    assert len(requests) == 3
    unmatched = [r for r in requests if not r.get("tmdb_id")]
    assert len(unmatched) == 1

    plan = build_plan(requests, settings, db, FakeProbe(), None)
    files = plan["summary"]["files"]
    assert files < len(requests), "有未匹配文件时整组必须判定为 incomplete"


def test_undo_local_mode_with_settings_restores_file(tmp_path: Path):
    """回归：本地模式撤销曾因「源文件不存在」被误判为 remote 而失败。"""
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
    result = apply_plan(plan, db, dry_run=False, confirm=True)
    file_op = next(op for op in plan["ops"] if op["kind"] == "file")
    target = Path(file_op["target"])
    assert target.exists() and not source.exists()

    undone = undo_batch(result["batch_id"], db, settings)
    assert undone["summary"]["restored"] == 1, undone["summary"]
    assert source.exists() and not target.exists()


def test_multi_version_season_splits_into_per_version_folders(tmp_path: Path):
    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    a = root / "Show.S01E01.2160p.HEVC.DV.10bit.25fps.AAC.mkv"
    b = root / "Show.S01E01.2160p.WEB-DL.HDR10.10bit.50fps.AAC.mkv"
    a.write_bytes(b"test")
    b.write_bytes(b"test")
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    req = lambda p, ep: {"path": str(p), "title": "Show", "year": 2024,
                         "media_type": "tv", "season": 1, "episode": ep}
    plan = build_plan([req(a, 1), req(b, 1)], settings, db, FakeProbe(), None)
    dirs = {Path(op["source"]).name: Path(op["target"]).parent.name
            for op in plan["ops"] if op["kind"] == "file"}
    assert dirs[a.name] == "Season 1 (DV.25fps)"
    assert dirs[b.name] == "Season 1 (WEB-DL.HDR10.50fps)"
    assert dirs[a.name] != dirs[b.name]


def test_single_version_season_keeps_plain_folder(tmp_path: Path):
    settings = _settings(tmp_path, "organize")
    root = Path(settings.data["roots"][0]["path"])
    a = root / "Show.S01E01.2160p.WEB-DL.HDR10.10bit.50fps.AAC.mkv"
    a.write_bytes(b"test")
    db = Database(str(tmp_path / "db.sqlite"))
    db.init()
    plan = build_plan(
        [{"path": str(a), "title": "Show", "year": 2024, "media_type": "tv",
          "season": 1, "episode": 1}],
        settings, db, FakeProbe(), None,
    )
    op = next(op for op in plan["ops"] if op["kind"] == "file")
    assert Path(op["target"]).parent.name == "Season 1"
