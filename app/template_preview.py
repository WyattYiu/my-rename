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
    "genres": ["动画"],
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
    "origin_country": ["US"],
    "original_language": "en",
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

    movie_file = _render(templates.get("movie_template", ""), movie_context)
    tv_file = _render(templates.get("tv_template", ""), tv_context)
    org_movie_file = _render(templates.get("organize_movie_template", ""), movie_context)
    org_tv_file = _render(templates.get("organize_tv_template", ""), tv_context)
    movie_folder = _folder(templates.get("movie_folder_template", ""), movie_context)
    tv_folder = _folder(templates.get("tv_folder_template", ""), tv_context)
    org_movie_folder = _folder(templates.get("organize_movie_folder_template", ""), movie_context)
    org_tv_folder = _folder(templates.get("organize_tv_folder_template", ""), tv_context)
    season_folder = _folder(templates.get("organize_season_folder_template", ""), tv_context)

    def with_ext(name: str) -> str:
        return name if not name or name.startswith("模板错误：") else f"{name}.mkv"

    movie_file = with_ext(movie_file)
    tv_file = with_ext(tv_file)
    org_movie_file = with_ext(org_movie_file)
    org_tv_file = with_ext(org_tv_file)
    movie_category = "/".join(_category_parts(movie_context, "movie")) if organize_categories else ""
    tv_category = "/".join(_category_parts(tv_context, "tv")) if organize_categories else ""
    org_movie_path = "/".join(part for part in (movie_category, org_movie_folder, org_movie_file) if part)
    org_tv_path = "/".join(part for part in (tv_category, org_tv_folder, season_folder, org_tv_file) if part)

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
        },
    }
