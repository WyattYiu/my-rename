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
