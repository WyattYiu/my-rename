from __future__ import annotations

from app.naming import (
    build_context,
    clean_rendered,
    parse_release_name,
    render_template,
    sanitize_component,
    title_variants,
)


def test_optional_groups_disappear_when_empty():
    context = {
        "title": "沙丘2",
        "year": 2024,
        "tmdb_tag": "",
        "resolution": "2160p",
        "hdr": "",
        "audio": "DDP5.1.Atmos",
        "group": "",
        "episode_title": "",
    }
    rendered = render_template(
        "{title} ({year}) [{tmdb_tag}] {resolution} {hdr} {audio}-{group}", context
    )
    assert rendered == "沙丘2 (2024) 2160p DDP5.1.Atmos"

    tv = render_template(
        "{title} - S{season:02d}E{episode:02d}[ - {episode_title}]", {"title": "Show", "season": 2, "episode": 5, "episode_title": ""}
    )
    assert tv == "Show - S02E05"


def test_optional_group_keeps_episode_title():
    rendered = render_template(
        "{title} - S{season:02d}E{episode:02d}[ - {episode_title}]",
        {"title": "Show", "season": 1, "episode": 2, "episode_title": "Pilot"},
    )
    assert rendered == "Show - S01E02 - Pilot"


def test_clean_rendered_removes_empty_separators():
    assert clean_rendered("A  ..  B -  - C () []") == "A.B - C"


def test_sanitize_forbidden_characters_and_trailing_dots():
    assert sanitize_component('A/B\\C:D*E?F"G<H>I|J') == "A B C D E F G H I J"
    assert sanitize_component("Title .") == "Title"
    assert sanitize_component("") == "Untitled"


def test_sanitize_max_utf8_bytes():
    value = "长" * 200
    result = sanitize_component(value, max_bytes=60)
    assert len(result.encode("utf-8")) <= 60
    assert result.endswith("…")


def test_build_context_uses_probe_labels():
    media = {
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
                "dolby_vision": {"profile": 8, "compatibility": "HDR10"},
            },
        },
        "audios": [
            {"label": "TrueHD7.1.Atmos", "codec": "TrueHD", "channel_layout": "7.1", "language": "en"},
        ],
        "best_audio_index": 0,
        "container": "MKV",
        "duration": 7200,
    }
    parsed = parse_release_name("Movie.2023.1080p.WEB-DL.mkv")
    context = build_context(parsed, media, None)
    assert context["resolution"] == "2160p"
    assert context["hdr"] == "DV P8.HDR10"
    assert context["audio"] == "TrueHD7.1.Atmos"
    assert context["dv_profile"] == 8
    assert context["video_codec"] == "HEVC"
    assert context["video_codec_short"] == "H.265"


def test_filename_codec_hint_is_not_used_for_naming():
    parsed = parse_release_name("Movie.2023.1080p.WEB-DL.H.265.mkv")
    assert parsed.video_codec_hint == "H.265"
    context = build_context(parsed, None, None)
    assert context["video_codec"] == ""
    assert context["video_codec_short"] == ""


def test_build_context_season_episode():
    parsed = parse_release_name("Show.S02E05.1080p.mkv")
    context = build_context(parsed, None, None)
    assert context["season"] == 2
    assert context["episode"] == 5
    assert context["season_episode"] == "S02E05"


def test_build_context_multi_episode():
    parsed = parse_release_name("Show.S02E05E06.1080p.mkv")
    context = build_context(parsed, None, None)
    assert context["episode"] == 5
    assert context["episode_last"] == 6
    assert context["season_episode"] == "S02E05E06"


def test_title_variants():
    assert "流浪地球2" in title_variants("流浪地球2 The Wandering Earth II")
    assert "The Wandering Earth II" in title_variants("流浪地球2 The Wandering Earth II")
    assert title_variants("Oppenheimer") == ["Oppenheimer"]


def test_release_tags_are_opt_in():
    from app.websource import resolve_web_source
    release = {
        "source": "WEB-DL",
        "group": "NTb",
        "web_source": resolve_web_source("Netflix"),
    }
    strict = build_context(release, {}, {"title": "测试", "year": 2024})
    assert strict["source"] == "WEB-DL"
    assert strict["group"] == ""
    assert strict["websource"] == ""

    permissive = build_context(
        release, {}, {"title": "测试", "year": 2024}, allow_release_tags=True
    )
    assert permissive["source"] == "WEB-DL"
    assert permissive["group"] == "NTb"
    assert permissive["webSource"] == ""
    assert permissive["websource"] == ""


def test_common_fps_tags_round_to_integer():
    from app.naming import _fps_tag
    assert _fps_tag(23.976) == "24fps"
    assert _fps_tag(29.97) == "30fps"
    assert _fps_tag(59.94) == "60fps"
    assert _fps_tag(25) == "25fps"
    assert _fps_tag(23.0) == "23fps"


def test_build_context_exposes_show_type():
    context = build_context(
        {"media_type": "tv", "season": 1, "episode": 1},
        {},
        {"title": "奖门人", "media_type": "tv", "show_type": "Reality"},
    )
    assert context["show_type"] == "Reality"

def test_normalize_audio_label_short_tags():
    from app.naming import normalize_audio_label

    assert normalize_audio_label("MP2 (MPEG audio layer 2).2.0") == "MP2.2.0"
    assert normalize_audio_label("MPEG Audio Layer 3") == "MP3"
    assert normalize_audio_label("TrueHD7.1.Atmos") == "TrueHD7.1.Atmos"
    assert normalize_audio_label("FLAC2.0") == "FLAC2.0"
    assert normalize_audio_label("") == ""
