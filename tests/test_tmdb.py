from __future__ import annotations

from app.naming import parse_release_name
from app.tmdb import TMDBClient, title_similarity


def test_title_similarity():
    assert title_similarity("流浪地球2", "流浪地球2") == 1.0
    assert title_similarity("The Last of Us", "the last of us") == 1.0
    assert title_similarity("Dune Part Two", "Dune: Part Two") > 0.9
    assert title_similarity("", "Dune") == 0.0


def test_candidates_and_auto_match(monkeypatch):
    client = TMDBClient("fake-token")

    def fake_search(query, media_type, year=None, language=None):
        if media_type == "tv":
            return [{
                "id": 100,
                "name": "最后生还者",
                "original_name": "The Last of Us",
                "first_air_date": "2023-01-15",
                "popularity": 500,
                "vote_average": 8.7,
                "poster_path": "/poster.jpg",
                "overview": "overview",
            }]
        return [{
            "id": 603,
            "title": "黑客帝国",
            "original_title": "The Matrix",
            "release_date": "1999-03-31",
            "popularity": 400,
            "vote_average": 8.2,
            "poster_path": "/matrix.jpg",
            "overview": "",
        }]

    monkeypatch.setattr(client, "search", fake_search)
    parsed = parse_release_name("The.Last.of.Us.S01E03.1080p.WEB-DL.mkv")
    candidates = client.candidates(parsed)
    assert candidates[0].tmdb_id == 100
    assert candidates[0].media_type == "tv"
    assert candidates[0].year == 2023
    match, all_candidates = client.match(parsed, threshold=0.55)
    assert match is not None
    assert match.tmdb_id == 100
    assert match.auto is True
    assert all_candidates


def test_candidate_type_bonus(monkeypatch):
    client = TMDBClient("fake-token")

    def fake_search(query, media_type, year=None, language=None):
        if media_type == "movie":
            return [{
                "id": 1, "title": "沙丘2", "original_title": "Dune: Part Two",
                "release_date": "2024-03-01", "popularity": 100,
            }]
        return [{
            "id": 2, "name": "沙丘2", "original_name": "Dune: Part Two",
            "first_air_date": "2024-01-01", "popularity": 1,
        }]

    monkeypatch.setattr(client, "search", fake_search)
    parsed = parse_release_name("沙丘2.Dune.Part.Two.2024.2160p.WEB-DL.mkv")
    candidates = client.candidates(parsed)
    assert candidates[0].media_type == "movie"
    assert candidates[0].tmdb_id == 1


def test_no_candidates():
    client = TMDBClient("fake-token")
    client.search = lambda *args, **kwargs: []
    parsed = parse_release_name("Something.2024.1080p.mkv")
    match, candidates = client.match(parsed)
    assert match is None
    assert candidates == []


def test_secondary_language_falls_back_to_chinese_title():
    from app.models import TMDBMatch
    from app.tmdb import TMDBClient

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            title = {"zh-CN": "English title", "zh-SG": "中文标题"}.get(language, "English title")
            return {
                "id": tmdb_id, "title": title, "original_title": "Original",
                "release_date": "2024-01-01", "overview": "",
                "external_ids": {},
            }

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=1, media_type="movie", title="English title"))
    assert match.title == "中文标题"


def test_secondary_language_keeps_primary_when_not_chinese():
    from app.models import TMDBMatch
    from app.tmdb import TMDBClient

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            return {
                "id": tmdb_id, "title": "English title", "original_title": "Original",
                "release_date": "2024-01-01", "overview": "", "external_ids": {},
            }

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=1, media_type="movie", title="English title"))
    assert match.title == "English title"


def test_scan_item_serializes_poster_url():
    from app.models import ScanItem, TMDBMatch
    match = TMDBMatch(tmdb_id=1, media_type="movie", title="X", poster_path="/x.jpg")
    item = ScanItem(path="/x.mkv", match=match, candidates=[match])
    data = item.to_dict()
    assert data["match"]["poster_url"].endswith("/w200/x.jpg")
    assert data["candidates"][0]["poster_url"].endswith("/w200/x.jpg")


def test_to_match_captures_tv_show_type():
    client = TMDBClient("fake-token")
    show = client._to_match(
        {
            "id": 130507,
            "name": "超级无敌奖门人之再战江湖",
            "type": "Reality",
            "origin_country": ["HK"],
        },
        "tv",
    )
    assert show.show_type == "Reality"
    # Movies never carry a TV show type.
    movie = client._to_match({"id": 1, "title": "X", "type": "Reality"}, "movie")
    assert movie.show_type == ""


def test_to_match_captures_genre_ids():
    client = TMDBClient("fake-token")
    show = client._to_match({"id": 1, "name": "X", "genre_ids": [16, 35]}, "tv")
    assert show.genre_ids == [16, 35]
    movie = client._to_match(
        {"id": 2, "title": "Y", "genre_ids": ["99", "bad", 99]}, "movie"
    )
    assert movie.genre_ids == [99]


def test_tmdb_keywords_parser():
    from app.tmdb import _keywords

    assert _keywords({"keywords": {"keywords": [{"name": "stand-up comedy"}]}}) == [
        "stand-up comedy"
    ]
    assert _keywords({"keywords": {"results": [{"name": "talk show"}]}}) == ["talk show"]
    assert _keywords({}) == []


def test_japanese_title_falls_back_to_chinese_alias():
    """TMDB 无 zh-CN 翻译时（如日剧），应从地区别名里取中文标题。

    回归：ドクターX 含汉字曾被误判为"已是中文"，别名兜底从未触发。
    """
    from app.models import TMDBMatch

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            return {
                "id": tmdb_id,
                "title": "ドクターX ～外科医・大門未知子～",  # zh-CN/zh-SG 均无翻译
                "original_title": "ドクターX ～外科医・大門未知子～",
                "first_air_date": "2012-10-18", "release_date": "",
                "overview": "", "external_ids": {}, "networks": [],
                "genres": [], "origin_country": ["JP"], "type": "Scripted",
            }

        def alternative_titles(self, tmdb_id, media_type):
            return {"results": [
                {"iso_3166_1": "JP", "title": "ドクターX"},
                {"iso_3166_1": "CN", "title": "Doctor X：外科医生·大门未知子"},
                {"iso_3166_1": "HK", "title": "女醫神 Doctor X"},
            ]}

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=46052, media_type="tv",
                                    title="ドクターX ～外科医・大門未知子～"))
    assert match.title == "Doctor X：外科医生·大门未知子"


def test_alias_fallback_without_secondary_language():
    """未配置次要语言时，别名兜底同样生效。"""
    from app.models import TMDBMatch

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            return {"id": tmdb_id, "title": "リーガル・ハイ",
                    "original_title": "リーガル・ハイ",
                    "first_air_date": "2012-04-01", "overview": "",
                    "external_ids": {}, "networks": [], "genres": [],
                    "origin_country": ["JP"], "type": "Scripted"}

        def alternative_titles(self, tmdb_id, media_type):
            return {"results": [{"iso_3166_1": "CN", "title": "胜者即是正义"}]}

    client = Fake("token", language="zh-CN", fallback_language="")
    match = client.enrich(TMDBMatch(tmdb_id=46234, media_type="tv",
                                    title="リーガル・ハイ"))
    assert match.title == "胜者即是正义"


def test_alias_fallback_keeps_english_when_no_chinese_alias():
    from app.models import TMDBMatch

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            return {"id": tmdb_id, "title": "English title",
                    "original_title": "Original", "release_date": "2024-01-01",
                    "overview": "", "external_ids": {}}

        def alternative_titles(self, tmdb_id, media_type):
            return {"titles": [{"iso_3166_1": "US", "title": "US Alias"}]}

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=1, media_type="movie",
                                    title="English title"))
    assert match.title == "English title"


def test_ascii_translation_falls_back_to_chinese_alias():
    """zh-CN 翻译存在但不含汉字（如 "Doctor X"）时，应继续走别名兜底。

    回归：TMDB 翻译与别名是两套体系；翻译条目可能只有拉丁字符，
    更完整的中文标题只存在于地区别名里。
    """
    from app.models import TMDBMatch

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            # zh-CN 翻译条目存在，但名称是纯 "Doctor X"
            return {
                "id": tmdb_id, "title": "Doctor X", "original_title": "ドクターX",
                "first_air_date": "2012-10-18", "overview": "",
                "external_ids": {}, "networks": [], "genres": [],
                "origin_country": ["JP"], "type": "Scripted",
            }

        def alternative_titles(self, tmdb_id, media_type):
            return {"results": [
                {"iso_3166_1": "CN", "title": "Doctor X：外科医生·大门未知子"},
                {"iso_3166_1": "HK", "title": "女醫神 Doctor X"},
            ]}

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=46052, media_type="tv", title="Doctor X"))
    assert match.title == "Doctor X：外科医生·大门未知子"


def test_alias_empty_keeps_zh_cn_translation_not_original():
    """别名无中文时，最后兜底保留 zh-CN 翻译标题（而非日文原名）。

    优先级：中文主标题 > 次要语言中文 > 地区别名 > zh-CN 翻译 > 原始标题。
    """
    from app.models import TMDBMatch

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            return {
                "id": tmdb_id,
                "title": "Doctor X",              # zh-CN 翻译（纯 ASCII）
                "original_title": "ドクターX",      # 日文原名
                "first_air_date": "2012-10-18", "overview": "",
                "external_ids": {}, "networks": [], "genres": [],
                "origin_country": ["JP"], "type": "Scripted",
            }

        def alternative_titles(self, tmdb_id, media_type):
            return {"results": [{"iso_3166_1": "US", "title": "Doctor X US"}]}

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=46052, media_type="tv", title="Doctor X"))
    assert match.title == "Doctor X"
    assert match.title != "ドクターX"


def test_korean_title_falls_back_to_chinese_alias():
    """韩文原题（谚文，无汉字）+ CN 别名 → 中文标题。

    回归案例：暴风圈 (TMDB 223326, 북극성)，别名 CN=暴风圈。
    """
    from app.models import TMDBMatch

    class Fake(TMDBClient):
        def details(self, tmdb_id, media_type, *, language=None):
            return {
                "id": tmdb_id, "title": "북극성", "original_title": "북극성",
                "first_air_date": "2025-06-25", "overview": "",
                "external_ids": {}, "networks": [], "genres": [],
                "origin_country": ["KR"], "type": "Scripted",
            }

        def alternative_titles(self, tmdb_id, media_type):
            return {"results": [
                {"iso_3166_1": "US", "title": "Polaris"},
                {"iso_3166_1": "FR", "title": "Tempest"},
                {"iso_3166_1": "CN", "title": "暴风圈"},
            ]}

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    match = client.enrich(TMDBMatch(tmdb_id=223326, media_type="tv", title="북극성"))
    assert match.title == "暴风圈"
    assert not __import__("app.tmdb", fromlist=["is_chinese_title"]).is_chinese_title("북극성")


def test_auto_match_rescored_by_alias(monkeypatch):
    """别名重打分：文件名中文 vs 韩文原题相似度过不了阈值，
    查一次别名后精确命中（含年份）→ 自动匹配成功（暴风圈案例）。"""
    from app.models import ParsedRelease
    from app.tmdb import TMDBClient

    client = TMDBClient("token")
    alias_calls = []

    def fake_search(query, media_type, year=None, language=None):
        return [{
            "id": 223326, "name": "북극성", "original_name": "북극성",
            "first_air_date": "2025-06-25", "popularity": 500,
            "vote_average": 7.5, "poster_path": "/p.jpg", "overview": "",
        }]

    def fake_alias(tmdb_id, media_type):
        alias_calls.append(tmdb_id)
        return {"results": [{"iso_3166_1": "CN", "title": "暴风圈"}]}

    monkeypatch.setattr(client, "search", fake_search)
    monkeypatch.setattr(client, "alternative_titles", fake_alias)

    parsed = ParsedRelease(title="暴风圈", year=2025, media_type="tv", season=1, episode=1)
    match, candidates = client.match(parsed, threshold=0.55)
    assert match is not None and match.auto, match
    assert match.tmdb_id == 223326
    assert alias_calls == [223326]  # 只查一次（缓存语义）


def test_alias_rescore_skipped_when_score_sufficient(monkeypatch):
    """评分已过阈值的高分命中不触发别名请求（控制 TMDB 成本）。"""
    from app.models import ParsedRelease
    from app.tmdb import TMDBClient

    client = TMDBClient("token")
    alias_calls = []

    def fake_search(query, media_type, year=None, language=None):
        return [{
            "id": 1, "name": "暴风圈", "original_name": "暴风圈",
            "first_air_date": "2025-06-25", "popularity": 500,
            "vote_average": 7.5, "poster_path": "/p.jpg", "overview": "",
        }]

    def fake_alias(tmdb_id, media_type):
        alias_calls.append(tmdb_id)
        return {"results": []}

    monkeypatch.setattr(client, "search", fake_search)
    monkeypatch.setattr(client, "alternative_titles", fake_alias)

    parsed = ParsedRelease(title="暴风圈", year=2025, media_type="tv", season=1, episode=1)
    match, _ = client.match(parsed, threshold=0.55)
    assert match is not None and match.tmdb_id == 1
    assert alias_calls == []


def test_alias_rescore_no_match_keeps_candidates():
    """别名也救不回来时维持原行为：无自动匹配，候选保留供手动选择。"""
    from app.models import ParsedRelease
    from app.tmdb import TMDBClient

    class Fake(TMDBClient):
        def search(self, query, media_type, year=None, language=None):
            return [{
                "id": 9, "name": " totally different", "original_name": "xyz",
                "first_air_date": "1999-01-01", "popularity": 1,
                "vote_average": 5.0, "poster_path": "", "overview": "",
            }]

        def alternative_titles(self, tmdb_id, media_type):
            return {"results": [{"iso_3166_1": "US", "title": "unrelated too"}]}

    client = Fake("token", language="zh-CN", fallback_language="zh-SG")
    parsed = ParsedRelease(title="暴风圈", year=2025, media_type="tv", season=1, episode=1)
    match, candidates = client.match(parsed, threshold=0.55)
    assert match is None
    assert len(candidates) == 1


def test_remembered_alias_is_used_before_search(tmp_path):
    from app.db import Database
    from app.models import ParsedRelease, TMDBMatch

    db = Database(str(tmp_path / "rules.sqlite"))
    db.init()
    db.replace_overrides({"/library/My.Show.S01E01.mkv": {
        "source_title": "My Show", "year": 2020, "media_type": "tv", "tmdb_id": 100,
    }})
    client = TMDBClient("token", db=db)
    client.search = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unexpected search"))
    client.lookup = lambda tmdb_id, media_type: TMDBMatch(
        tmdb_id=tmdb_id, media_type=media_type, title="My Show", year=2020,
    )
    match, candidates = client.match(ParsedRelease(
        title="My.Show", year=2020, media_type="tv", season=1, episode=1,
    ))
    assert match is not None and match.auto and match.score == 1.0
    assert match.tmdb_id == 100 and candidates == [match]
    db.close()
