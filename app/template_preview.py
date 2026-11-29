"""Render template samples for the settings UI without touching media files."""

from __future__ import annotations

from typing import Any

from .naming import build_context, render_template, sanitize_component
from .renamer import _category_parts

SAMPLE_MEDIA: dict[str, Any] = {
    "container": "MKV",
    "duration": 7200,
    "best_audio_index": 0,
    "video": {
        "resolution": "2160p",
        "width": 3840,
        "height": 2160,
        "codec": "HEVC",
        "codec_short": "H.265",
        "profile": "Main 10",
        "bit_depth": 10,
        "fps": 24,
        "fps_text": "24",
        "fps_mode": "CFR",
        "hdr": {
            "label": "DV P8.HDR10",
            "display": "Dolby Vision P8 · HDR10",
            "dolby_vision": {"profile": 8, "compatibility": "HDR10"},
        },
    },
    "audios": [
        {
            "codec": "TrueHD",
            "codec_display": "TrueHD",
            "label": "TrueHD7.1.Atmos",
            "channel_layout": "7.1",
            "language": "en",
            "is_default": True,
        }
    ],
}

MOVIE_MATCH: dict[str, Any] = {
    "title": "流浪地球2",
    "original_title": "The Wandering Earth II",
    "year": 2023,
    "tmdb_id": 842675,
    "imdb_id": "tt1234567",
    "media_type": "movie",
    "genres": ["科幻", "冒险"],
    "genre_ids": [878, 12],
    "origin_country": ["CN"],
    "original_language": "zh",
}

TV_MATCH: dict[str, Any] = {
    "title": "最后生还者",
    "original_title": "The Last of Us",
    "year": 2023,
    "tmdb_id": 100088,
    "imdb_id": "tt1234567",
    "media_type": "tv",
    "episode_title": "Long, Long Time",
    "genres": ["剧情", "科幻"],
    "genre_ids": [18, 10765],
    "origin_country": ["US"],
    "original_language": "en",
}

VARIETY_MATCH: dict[str, Any] = {
    "title": "奖门人",
    "original_title": "Super Trio Series",
    "year": 1997,
    "tmdb_id": 130507,
    "media_type": "tv",
    "genres": ["真人秀", "喜剧"],
    "genre_ids": [10764, 35],
    "origin_country": ["HK"],
    "original_language": "cn",
    "show_type": "Reality",
}

ANIME_MATCH: dict[str, Any] = {
    "title": "秦时明月",
    "original_title": "The Legend of Qin",
    "year": 2007,
    "tmdb_id": 45279,
    "media_type": "tv",
    "genres": ["动画"],
    "genre_ids": [16],
    "origin_country": ["CN"],
    "original_language": "zh",
    "show_type": "Scripted",
}

DOCUMENTARY_MATCH: dict[str, Any] = {
    "title": "舌尖上的中国",
    "original_title": "A Bite of China",
    "year": 2012,
    "tmdb_id": 60781,
    "media_type": "tv",
    "genres": ["纪录"],
    "genre_ids": [99],
    "origin_country": ["CN"],
    "original_language": "zh",
    "show_type": "Documentary",
}


def _clean(value: str) -> str:
    return sanitize_component(value.strip(), 220).strip(" .")


def _render(template: str, context: dict[str, Any]) -> str:
    try:
        return _clean(render_template(template or "", context))
    except Exception as exc:
        return f"模板错误：{exc}"


def _folder(template: str, context: dict[str, Any]) -> str:
    rendered = render_template(template or "", context)
    parts = [
        _clean(part)
        for part in rendered.replace("\\", "/").split("/")
        if part.strip()
    ]
    return "/".join(parts)


def preview_templates(
    templates: dict[str, str], *, include_tmdb_tag: bool = True,
    organize_categories: bool = True,
) -> dict[str, Any]:
    movie_context = build_context(
        {"media_type": "movie"},
        SAMPLE_MEDIA,
        MOVIE_MATCH,
        include_tmdb_tag=include_tmdb_tag,
    )
    tv_context = build_context(
        {"media_type": "tv", "season": 1, "episode": 3},
        SAMPLE_MEDIA,
        TV_MATCH,
        include_tmdb_tag=include_tmdb_tag,
    )
    variety_context = build_context(
        {"media_type": "tv", "season": 1, "episode": 1},
        SAMPLE_MEDIA,
        VARIETY_MATCH,
        include_tmdb_tag=include_tmdb_tag,
    )
    anime_context = build_context(
        {"media_type": "tv", "season": 1, "episode": 1},
        SAMPLE_MEDIA,
        ANIME_MATCH,
        include_tmdb_tag=include_tmdb_tag,
    )
    documentary_context = build_context(
        {"media_type": "tv", "season": 1, "episode": 1},
        SAMPLE_MEDIA,
        DOCUMENTARY_MATCH,
        include_tmdb_tag=include_tmdb_tag,
    )
    # These are sample-only values so the field library can show what each
    # optional token looks like. Actual naming keeps source/platform/group
    # empty unless the user explicitly overrides them.
    sample_extra = {
        "source": "WEB-DL",
        "resourceType": "WEB-DL",
        "group": "NTb",
        "releaseGroup": "NTb",
        "websource": "NF",
        "web_source": "NF",
        "webSource": "Netflix",
        "websource_name": "Netflix",
    }
    movie_context.update(sample_extra)
    tv_context.update(sample_extra)
    variety_context.update(sample_extra)
    anime_context.update(sample_extra)
    documentary_context.update(sample_extra)

    movie_file = _render(templates.get("movie_template", ""), movie_context)
    tv_file = _render(templates.get("tv_template", ""), tv_context)
    org_movie_file = _render(templates.get("organize_movie_template", ""), movie_context)
    org_tv_file = _render(templates.get("organize_tv_template", ""), tv_context)
    org_variety_file = _render(templates.get("organize_tv_template", ""), variety_context)
    org_documentary_file = _render(templates.get("organize_tv_template", ""), documentary_context)
    org_anime_file = _render(templates.get("organize_tv_template", ""), anime_context)
    movie_folder = _folder(templates.get("movie_folder_template", ""), movie_context)
    tv_folder = _folder(templates.get("tv_folder_template", ""), tv_context)
    org_movie_folder = _folder(templates.get("organize_movie_folder_template", ""), movie_context)
    org_tv_folder = _folder(templates.get("organize_tv_folder_template", ""), tv_context)
    org_variety_folder = _folder(templates.get("organize_tv_folder_template", ""), variety_context)
    org_documentary_folder = _folder(templates.get("organize_tv_folder_template", ""), documentary_context)
    org_anime_folder = _folder(templates.get("organize_tv_folder_template", ""), anime_context)
    season_folder = _folder(templates.get("organize_season_folder_template", ""), tv_context)

    def with_ext(name: str) -> str:
        return name if not name or name.startswith("模板错误：") else f"{name}.mkv"

    movie_file = with_ext(movie_file)
    tv_file = with_ext(tv_file)
    org_movie_file = with_ext(org_movie_file)
    org_tv_file = with_ext(org_tv_file)
    org_variety_file = with_ext(org_variety_file)
    org_documentary_file = with_ext(org_documentary_file)
    org_anime_file = with_ext(org_anime_file)
    movie_category = "/".join(_category_parts(movie_context, "movie")) if organize_categories else ""
    tv_category = "/".join(_category_parts(tv_context, "tv")) if organize_categories else ""
    variety_category = "/".join(_category_parts(variety_context, "tv")) if organize_categories else ""
    documentary_category = "/".join(_category_parts(documentary_context, "tv")) if organize_categories else ""
    anime_category = "/".join(_category_parts(anime_context, "tv")) if organize_categories else ""
    org_movie_path = "/".join(part for part in (movie_category, org_movie_folder, org_movie_file) if part)
    org_tv_path = "/".join(part for part in (tv_category, org_tv_folder, season_folder, org_tv_file) if part)
    org_variety_path = "/".join(
        part for part in (variety_category, org_variety_folder, season_folder, org_variety_file) if part
    )
    org_documentary_path = "/".join(
        part for part in (documentary_category, org_documentary_folder, season_folder, org_documentary_file) if part
    )
    org_anime_path = "/".join(
        part for part in (anime_category, org_anime_folder, season_folder, org_anime_file) if part
    )

    return {
        "movie": {
            "file": movie_file,
            "folder": movie_folder,
        },
        "tv": {
            "file": tv_file,
            "folder": tv_folder,
        },
        "organize": {
            "movie_file": org_movie_file,
            "tv_file": org_tv_file,
            "movie_folder": org_movie_folder,
            "tv_folder": org_tv_folder,
            "season_folder": season_folder,
            "movie_path": org_movie_path,
            "tv_path": org_tv_path,
            "variety_path": org_variety_path,
            "documentary_path": org_documentary_path,
            "anime_path": org_anime_path,
        },
    }
