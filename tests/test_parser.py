from __future__ import annotations

import pytest

from app.naming import parse_release_name


@pytest.mark.parametrize(
    "name,title,year,media_type,season,episode,source,group",
    [
        (
            "流浪地球2.The.Wandering.Earth.II.2023.2160p.WEB-DL.H265.10bit.HDR.DDP5.1.Atmos-OurTV.mkv",
            "流浪地球2 The Wandering Earth II",
            2023,
            "movie",
            None,
            None,
            "WEB-DL",
            "OurTV",
        ),
        (
            "The.Last.of.Us.S01E03.1080p.WEB-DL.DDP5.1.H.264-NTb.mkv",
            "The Last of Us",
            None,
            "tv",
            1,
            3,
            "WEB-DL",
            "NTb",
        ),
        (
            "Oppenheimer.2023.2160p.UHD.BluRay.REMUX.DV.P7.HDR.HEVC.TrueHD.7.1.Atmos-FraMeSToR.mkv",
            "Oppenheimer",
            2023,
            "movie",
            None,
            None,
            "BluRay",
            "FraMeSToR",
        ),
        (
            "[Lilith-Raws] 葬送的芙莉莲 - 01 [Baha][WEB-DL][1080p][AVC AAC][CHT][MP4].mp4",
            "葬送的芙莉莲",
            None,
            "tv",
            None,
            1,
            "WEB-DL",
            "Lilith-Raws",
        ),
        (
            "[SweetSub&LoliHouse] 别当欧尼酱了！ - 01 [WebRip 1080p HEVC-10bit AAC ASSx2].mkv",
            "别当欧尼酱了！",
            None,
            "tv",
            None,
            1,
            "WEBRip",
            "SweetSub&LoliHouse",
        ),
        (
            "2012.2009.1080p.BluRay.x264.DTS-HD.MA.5.1.mkv",
            "2012",
            2009,
            "movie",
            None,
            None,
            "BluRay",
            "",
        ),
        (
            "1917.2019.2160p.UHD.BluRay.REMUX.HDR.HEVC.TrueHD.7.1.Atmos.mkv",
            "1917",
            2019,
            "movie",
            None,
            None,
            "BluRay",
            "",
        ),
        (
            "2.Broke.Girls.S01E01.720p.HDTV.x264.mkv",
            "2 Broke Girls",
            None,
            "tv",
            1,
            1,
            "HDTV",
            "",
        ),
    ],
)
def test_parse_common_releases(name, title, year, media_type, season, episode, source, group):
    parsed = parse_release_name(name)
    assert parsed.title == title
    assert parsed.year == year
    assert parsed.media_type == media_type
    assert parsed.season == season
    assert parsed.episode == episode
    assert parsed.source == source
    assert parsed.group == group


def test_title_variants_split_chinese_and_english():
    parsed = parse_release_name(
        "沙丘2.Dune.Part.Two.2024.2160p.WEB-DL.H265.DV.HDR.DDP5.1.Atmos.mkv"
    )
    assert parsed.title_variants[0] == "沙丘2 Dune Part Two"
    assert "沙丘2" in parsed.title_variants
    assert "Dune Part Two" in parsed.title_variants
    assert parsed.hdr_hints[:2] == ["DV", "HDR"]
    assert "Atmos" in parsed.audio_hints


def test_multi_episode_and_season_pack():
    parsed = parse_release_name("Some.Show.S02E03E04.1080p.WEB-DL.AAC.mkv")
    assert parsed.season == 2
    assert parsed.episodes == [3, 4]
    assert parsed.episode == 3

    pack = parse_release_name("Some.Show.S02.1080p.WEB-DL.AAC.mkv")
    assert pack.season == 2
    assert pack.is_season_pack is True
    assert pack.media_type == "tv"


def test_chinese_episode_and_season():
    parsed = parse_release_name("某剧.第二季.第08集.2160p.WEB-DL.mkv")
    assert parsed.season == 2
    assert parsed.episode == 8
    assert parsed.media_type == "tv"


def test_year_is_not_stolen_from_technical_tokens():
    parsed = parse_release_name("Blade.Runner.2049.2017.2160p.UHD.BluRay.REMUX.mkv")
    assert parsed.title == "Blade Runner 2049"
    assert parsed.year == 2017
    assert parsed.remux is True


def test_future_number_is_part_of_title():
    parsed = parse_release_name("Blade.Runner.2049.2160p.UHD.BluRay.REMUX.mkv")
    assert parsed.title == "Blade Runner 2049"
    assert parsed.year is None


def test_bracketed_title_is_not_a_group():
    parsed = parse_release_name("[流浪地球2] 2023 2160p.mkv")
    assert parsed.title == "流浪地球2"
    assert parsed.year == 2023
    assert parsed.group == ""


def test_year_in_brackets():
    parsed = parse_release_name("Movie.[2023].[2160p].[WEB-DL].mkv")
    assert parsed.title == "Movie"
    assert parsed.year == 2023
    assert parsed.resolution_hint == "2160p"


def test_video_codec_hint():
    assert parse_release_name("Movie.2023.1080p.WEB-DL.H.265.mkv").video_codec_hint == "H.265"
    assert parse_release_name("Movie.2023.1080p.WEB-DL.x264.mkv").video_codec_hint == "H.264"
    assert parse_release_name("Movie.2023.1080p.WEB-DL.HEVC.mkv").video_codec_hint == "H.265"
    assert parse_release_name("Movie.2023.1080p.WEB-DL.AV1.mkv").video_codec_hint == "AV1"


def test_edition_and_fps_hint():
    parsed = parse_release_name("Dune.2021.IMAX.2160p.60fps.WEB-DL.mkv")
    assert parsed.edition == "IMAX"
    assert parsed.fps_hint == "60"


def test_no_technical_group_from_audio():
    parsed = parse_release_name("Movie.2023.1080p.BluRay.DTS-HD.MA.5.1.mkv")
    assert parsed.group == ""
    assert parsed.audio_hints[:1] == ["DTS-HD.MA"]


def test_ultra_hd_is_not_part_of_title():
    parsed = parse_release_name(
        "群体.2026.Ultra HD BluRay Remux.2160p.H.265.SDR.10bit.24fps.TrueHD Atmos 7.1 8Audios-LGNB@oSpecialCN.mkv"
    )
    assert parsed.title == "群体"
    assert parsed.year == 2026


@pytest.mark.parametrize(
    "name,title,resolution",
    [
        # 960p 等非标准分辨率也必须截断标题，否则 TMDB 搜索词混入分辨率。
        ("齐天大圣孙悟空.2002.S01E02.960p.H.264.8bit.30fps.AAC-TVB Jade.mp4", "齐天大圣孙悟空", "960p"),
        ("Some.Show.S01E01.540p.WEB-DL.H.264.AAC.mkv", "Some Show", "540p"),
        ("Some.Show.S01E01.1440p.WEB-DL.H.265.AAC.mkv", "Some Show", "1440p"),
    ],
)
def test_non_standard_resolution_not_part_of_title(name, title, resolution):
    parsed = parse_release_name(name)
    assert parsed.title == title
    assert parsed.resolution_hint == resolution


def test_non_standard_resolution_keeps_year_and_episode():
    parsed = parse_release_name(
        "齐天大圣孙悟空.2002.S01E02.960p.H.264.8bit.30fps.AAC-TVB Jade.mp4"
    )
    assert parsed.year == 2002
    assert parsed.season == 1
    assert parsed.episode == 2
