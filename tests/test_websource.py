from __future__ import annotations

from pathlib import Path

from app.naming import build_context, parse_release_name, render_template
from app.websource import (
    best_web_source,
    detect_web_source,
    extract_metadata_texts,
    read_nfo,
    resolve_web_source,
)


def test_websource_does_not_become_release_group():
    parsed = parse_release_name("Movie.2023.2160p.WEB-DL.NF.mkv")
    assert parsed.group == ""
    assert parsed.web_source is not None
    assert parsed.web_source.token == "NF"


def test_netflix_filename_token():
    result = detect_web_source("Movie.2023.2160p.WEB-DL.NF.DV.HDR.mkv")
    assert result is not None
    assert result.token == "NF"
    assert result.name == "NF"
    assert result.method == "filename"
    assert result.confidence >= 0.9


def test_full_platform_names():
    cases = {
        "Movie.2023.1080p.WEB-DL.Netflix.mkv": "NF",
        "Movie.2023.1080p.WEB-DL.Disney+.mkv": "DSNP",
        "Movie.2023.1080p.WEB-DL.Apple.TV+.mkv": "ATVP",
        "Movie.2023.1080p.WEB-DL.HBO.Max.mkv": "HMAX",
        "Movie.2023.1080p.WEB-DL.Amazon.Prime.Video.mkv": "AMZN",
    }
    for name, token in cases.items():
        result = detect_web_source(name)
        assert result is not None, name
        assert result.token == token, name
        assert result.name.isascii(), result.name


def test_chinese_platforms():
    cases = {
        "剧集.2024.2160p.WEB-DL.优酷.mkv": "YOUKU",
        "剧集.2024.2160p.WEB-DL.腾讯视频.mkv": "TENCENT",
        "剧集.2024.2160p.WEB-DL.爱奇艺.mkv": "IQIYI",
        "剧集.2024.2160p.WEB-DL.芒果TV.mkv": "MGTV",
        "剧集.2024.2160p.WEB-DL.哔哩哔哩.mkv": "BILIBILI",
    }
    for name, token in cases.items():
        result = detect_web_source(name)
        assert result is not None, name
        assert result.token == token, name
        assert result.name.isascii(), result.name


def test_nfo_domain_beats_filename_token():
    result = detect_web_source(
        "Movie.2023.2160p.WEB-DL.NF.mkv",
        nfo_text="<source>https://www.youku.com/v_show/id_x</source>",
    )
    assert result is not None
    assert result.token == "YOUKU"
    assert result.confidence >= 0.95
    assert "youku.com" in " ".join(result.evidence)


def test_metadata_detection():
    result = detect_web_source(
        "Movie.2023.1080p.WEB-DL.mkv", metadata_texts=["WEB-DL", "Netflix"]
    )
    assert result is not None
    assert result.token == "NF"
    assert result.method == "metadata"
    assert result.confidence >= 0.75


def test_non_web_source_is_not_labelled():
    assert detect_web_source("It.2017.1080p.BluRay.x264.mkv") is None
    assert detect_web_source("Max.2015.1080p.BluRay.x264.mkv") is None
    assert detect_web_source("Netflix.Movie.2023.1080p.BluRay.mkv") is None


def test_weak_names_need_web_context():
    assert detect_web_source("Stan.2024.1080p.mkv") is None
    assert detect_web_source("Movie.2024.1080p.WEB-DL.STAN.mkv") is not None
    assert detect_web_source("Sky.2024.1080p.mkv") is None
    assert detect_web_source("Movie.2024.1080p.WEB-DL.SKY.mkv") is not None


def test_youku_and_wetv_variants():
    assert detect_web_source("Movie.2024.1080p.WEB-DL.YOUKU.mkv").token == "YOUKU"
    assert detect_web_source("Movie.2024.1080p.WEB-DL.youku.mkv").token == "YOUKU"
    assert detect_web_source("Movie.2024.1080p.WEB-DL.youku.mkv").name == "youku"
    assert detect_web_source("Movie.2024.1080p.WEB-DL.YOUKU.mkv").name == "YOUKU"
    assert detect_web_source("Movie.2024.1080p.WEB-DL.优酷.mkv").name == "Youku"
    assert detect_web_source("Movie.2024.1080p.WEB-DL.WETV.mkv").token == "WETV"
    assert detect_web_source("Movie.2024.1080p.WEB-DL.We.TV.mkv").token == "WETV"


def test_resolve_manual_override():
    netflix = resolve_web_source("netflix")
    assert netflix is not None
    assert netflix.token == "NF"
    assert netflix.method == "manual"
    youku = resolve_web_source("优酷")
    assert youku is not None
    assert youku.name == "Youku"
    upper = resolve_web_source("YOUKU")
    assert upper is not None
    assert upper.name == "YOUKU"
    custom = resolve_web_source("MYSTREAM")
    assert custom is not None
    assert custom.token == "MYSTREAM"
    assert resolve_web_source("") is None


def test_best_web_source_merges_same_platform():
    a = resolve_web_source("NF")
    b = detect_web_source("Movie.2023.1080p.WEB-DL.Netflix.mkv")
    merged = best_web_source(a, b)
    assert merged is not None
    assert merged.token == "NF"
    assert merged.confidence >= 0.9
    assert "filename" in merged.method


def test_metadata_extraction_skips_codec_fields():
    ffprobe = {
        "format": {"tags": {"encoder": "Lavf60.16.100", "copyright": "Netflix"}},
        "streams": [{"tags": {"language": "eng"}, "codec_name": "hevc"}],
    }
    mediainfo = {
        "media": {
            "track": [
                {"@type": "General", "Encoded_Application": "Lavf60.16.100", "Copyright": "Netflix"},
                {"@type": "Video", "Format": "HEVC"},
            ]
        }
    }
    texts = extract_metadata_texts(ffprobe, mediainfo)
    assert "Netflix" in texts
    assert "HEVC" not in texts
    assert "Lavf60.16.100" in texts


def test_read_nfo(tmp_path: Path):
    media = tmp_path / "Movie.2023.1080p.WEB-DL.mkv"
    media.write_bytes(b"x")
    (tmp_path / "Movie.2023.1080p.WEB-DL.nfo").write_text(
        "<movie><studio>Youku</studio></movie>", encoding="utf-8"
    )
    assert "Youku" in read_nfo(str(media))


def test_websource_comes_from_tmdb_not_filename():
    from app.websource import resolve_web_source
    parsed = parse_release_name("Movie.2023.2160p.WEB-DL.NF.HDR.mkv")
    assert parsed.web_source is not None
    context = build_context(parsed)
    assert context["websource"] == ""
    tmdb = build_context(
        parsed, {},
        {"title": "Movie", "year": 2023, "platforms": ["iQiyi"]},
    )
    assert tmdb["webSource"] == "iQiyi"
    assert tmdb["websource"] == ""
