"""Build and execute safe, in-place rename plans."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import uuid
import posixpath
from collections import OrderedDict
from collections.abc import Callable

from .config import Settings
from .db import Database
from .models import TMDBMatch
from .naming import (
    missing_required_fields,
    build_context,
    parse_release_name,
    render_template,
    sanitize_component,
    version_label,
    version_signature,
)
from .probe import ProbeError, ProbeRunner
from .tmdb import TMDBClient, TMDBError
from .cd2_grpc import create_folder, delete_file, download_url, find_file, list_subfiles, move_file, rename_file
from .websource import best_web_source

log = logging.getLogger(__name__)

# Subtitles are intentionally not renamed; the project focuses on video/audio
# metadata and avoiding unnecessary writes to 115.
SIDECAR_EXTENSIONS = {
    ".nfo", ".jpg", ".jpeg", ".png", ".webp",
}

# Recognition may run with many workers, but rename / move writes are
# serialized across every library and job.  Organizing stays single-threaded.
_APPLY_LOCK = threading.Lock()


class PlanError(ValueError):
    pass


class PlanStore:
    def __init__(self, max_plans: int = 20, ttl: float = 7200) -> None:
        self._plans: OrderedDict[str, dict] = OrderedDict()
        self._lock = threading.RLock()
        self.max_plans = max_plans
        self.ttl = ttl

    def put(self, plan: dict) -> None:
        with self._lock:
            self._plans[plan["id"]] = plan
            self._plans.move_to_end(plan["id"])
            while len(self._plans) > self.max_plans:
                self._plans.popitem(last=False)

    def get(self, plan_id: str) -> dict | None:
        with self._lock:
            plan = self._plans.get(plan_id)
            if plan is None:
                return None
            if time.time() - plan.get("created_at", 0) > self.ttl:
                self._plans.pop(plan_id, None)
                return None
            return plan


# ---------------------------------------------------------------------------
# path helpers
# ---------------------------------------------------------------------------


def _parent(path: str) -> str:
    return os.path.dirname(os.path.abspath(path))


def _sibling_conflict(source: str, target: str) -> bool:
    """True if target exists and is not just a case-only rename of source."""
    source_abs = os.path.abspath(source)
    target_abs = os.path.abspath(target)
    if source_abs == target_abs:
        return False
    if os.path.lexists(target_abs):
        if os.path.normcase(source_abs) == os.path.normcase(target_abs):
            return False
        return True
    parent = _parent(target_abs)
    try:
        entries = {entry.name.casefold(): entry.name for entry in os.scandir(parent)}
    except OSError:
        return True
    target_name = os.path.basename(target_abs)
    existing = entries.get(target_name.casefold())
    if existing is not None and existing != os.path.basename(source_abs):
        return True
    return False


def _classify(
    source: str, target: str, kind: str, *, allow_missing_parent: bool = False
) -> tuple[str, str]:
    if not os.path.lexists(source):
        return "missing", "源文件不存在"
    if os.path.islink(source):
        return "unsafe", "源文件是符号链接，已跳过"
    if os.path.abspath(source) == os.path.abspath(target):
        return "same", "名称已经符合模板"
    parent = _parent(target)
    if not os.path.isdir(parent):
        if not allow_missing_parent:
            return "unsafe", "目标目录不存在"
        ancestor = parent
        while ancestor and not os.path.exists(ancestor):
            ancestor = _parent(ancestor)
        if not ancestor or not os.path.isdir(ancestor) or not os.access(ancestor, os.W_OK):
            return "unsafe", "目标目录不可创建"
    elif _sibling_conflict(source, target):
        return "conflict", "目标名称已存在"
    if len(os.path.basename(target).encode("utf-8")) > 240:
        return "unsafe", "目标文件名过长"
    if len(target.encode("utf-8")) > 4000:
        return "unsafe", "目标完整路径过长"
    return "ok", ""


def _video_exts(settings: Settings) -> set[str]:
    return {str(ext).lower() for ext in settings.data["extensions"]}


def _count_videos(folder: str, settings: Settings) -> int:
    extensions = _video_exts(settings)
    count = 0
    try:
        for entry in os.scandir(folder):
            if entry.is_file(follow_symlinks=False) and os.path.splitext(entry.name)[1].lower() in extensions:
                count += 1
    except OSError:
        return 0
    return count


def _sidecar_ops(
    source: str, target: str, settings: Settings, owner: str,
    *, allow_missing_parent: bool = False,
) -> list[dict]:
    if not settings.data["rename_sidecars"]:
        return []
    folder = _parent(source)
    target_folder = _parent(target)
    old_stem = os.path.splitext(os.path.basename(source))[0]
    new_stem = os.path.splitext(os.path.basename(target))[0]
    ops: list[dict] = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_file(follow_symlinks=False):
            continue
        name = entry.name
        if name == os.path.basename(source):
            continue
        _, ext = os.path.splitext(name)
        if ext.lower() not in SIDECAR_EXTENSIONS:
            continue
        if name == old_stem + ext:
            suffix = ext
        elif name.startswith(old_stem + "."):
            suffix = name[len(old_stem):]
        else:
            continue
        new_name = new_stem + suffix
        if new_name == name:
            continue
        target_sidecar = os.path.join(target_folder, new_name)
        status, reason = _classify(
            entry.path, target_sidecar, "sidecar",
            allow_missing_parent=allow_missing_parent,
        )
        ops.append(
            {
                "kind": "sidecar",
                "source": entry.path,
                "target": target_sidecar,
                "status": status,
                "reason": reason,
                "size": entry.stat(follow_symlinks=False).st_size,
                "owner": owner,
            }
        )
    return ops


def _folder_op(
    source: str,
    settings: Settings,
    context: dict,
    media_type: str,
    owner: str,
    root_path: str,
) -> dict | None:
    if not settings.data["rename_folders"] or media_type != "movie":
        return None
    parent = _parent(source)
    if os.path.realpath(parent) == os.path.realpath(root_path):
        return None
    base = os.path.basename(parent)
    if re.match(r"(?i)^(season|s)\s*\d", base):
        return None
    if _count_videos(parent, settings) != 1:
        return None
    template = settings.template_for(media_type, "folder")
    rendered = render_template(template, context)
    new_name = sanitize_component(rendered, 200)
    target = os.path.join(_parent(parent), new_name)
    status, reason = _classify(parent, target, "folder")
    if status == "same":
        return None
    return {
        "kind": "folder",
        "source": parent,
        "target": target,
        "status": status,
        "reason": reason,
        "size": 0,
        "owner": owner,
    }


def _render_path_parts(template: str, context: dict) -> list[str]:
    rendered = render_template(template, context).strip()
    if not rendered:
        return []
    parts = []
    for piece in rendered.replace("\\", "/").split("/"):
        piece = piece.strip()
        if not piece:
            continue
        piece = sanitize_component(piece, 200)
        if piece in ("", ".", ".."):
            continue
        parts.append(piece)
    return parts


_EUROPE_COUNTRIES = {
    "AD", "AL", "AT", "BA", "BE", "BG", "BY", "CH", "CY", "CZ", "DE", "DK",
    "EE", "ES", "FI", "FR", "GB", "GR", "HR", "HU", "IE", "IS", "IT", "LI",
    "LT", "LU", "LV", "MC", "MD", "ME", "MK", "MT", "NL", "NO", "PL", "PT",
    "RO", "RS", "RU", "SE", "SI", "SK", "SM", "UA", "VA",
}
_WESTERN_COUNTRIES = {"US", "CA", "AU", "NZ"} | _EUROPE_COUNTRIES
# 港台 grouping also covers Macau (MO).
_HK_TW_MO = {"HK", "TW", "MO"}
_LANGUAGE_COUNTRY = {
    "zh": "CN", "cn": "HK", "ko": "KR", "ja": "JP", "en": "US", "th": "TH",
    "fr": "FR", "de": "DE", "es": "ES", "it": "IT", "pt": "PT", "ru": "RU",
    "nl": "NL", "sv": "SE", "da": "DK", "no": "NO", "fi": "FI", "pl": "PL",
    "cs": "CZ", "el": "GR", "yue": "HK",
}
# TMDB marks variety shows with the Reality / Talk genres, or a Reality /
# Talk Show / Variety TV type.  Award shows and game shows usually get
# "真人秀", so genre is the primary signal.
_VARIETY_GENRE_TOKENS = ("真人秀", "脱口秀", "综艺", "reality", "talk show", "talk", "variety")
_VARIETY_SHOW_TYPES = {"reality", "talk show", "variety"}
# TMDB's zh-CN/zh-SG/zh-TW genre name for Documentary is the short "纪录".
_DOCUMENTARY_GENRE_TOKENS = ("纪录", "documentary")
_DOCUMENTARY_SHOW_TYPES = {"documentary"}


def _country_list(values) -> list[str]:
    if isinstance(values, str):
        values = [part for part in re.split(r"[,;/\s]+", values) if part.strip()]
    result: list[str] = []
    for item in values or []:
        code = str(item).strip().upper()
        if code and code not in result:
            result.append(code)
    return result


def _is_variety(genre_text: str, show_type: str) -> bool:
    """True for TV variety / reality / talk shows."""
    if any(token in genre_text for token in _VARIETY_GENRE_TOKENS):
        return True
    return str(show_type or "").strip().casefold() in _VARIETY_SHOW_TYPES


def _is_documentary(genre_text: str, show_type: str) -> bool:
    """True for documentary movies or TV shows."""
    if any(token in genre_text for token in _DOCUMENTARY_GENRE_TOKENS):
        return True
    return str(show_type or "").strip().casefold() in _DOCUMENTARY_SHOW_TYPES


def _category_parts(context: dict, media_type: str) -> list[str]:
    """Return the organize category path parts.

    内容先按类型分到五个一级分类：电影 / 电视剧 / 动漫 / 综艺 / 纪录片。
    ``origin_country`` 的顺序视为 TMDB 的主次顺序（第一个为主产国），因此
    按顺序取第一个可识别的国家，而不是把 origin 与 production 合并后按固定
    优先级判断。production_countries 只在 origin_country 缺失时兜底。
    港台分类包含 `HK / TW / MO`（澳门）。

    - 纪录片：纪录 / Documentary（电影、剧集、动画纪录片都适用）
    - 动漫：CN/HK/TW/MO → 国漫，JP → 日漫，欧美 → 欧美动漫，其余 → 其他动漫
    - 综艺：电影或剧集的真人秀 / 脱口秀
    - 电视剧 / 电影：再按国家分类，无法识别归到其他剧 / 其他电影
    """
    raw_keywords = context.get("keywords") or []
    if isinstance(raw_keywords, str):
        keyword_text = raw_keywords.casefold()
    else:
        keyword_text = " ".join(str(item) for item in raw_keywords).casefold()
    raw_genres = context.get("genres") or []
    if isinstance(raw_genres, str):
        genre_text = raw_genres.casefold()
    else:
        genre_text = " ".join(str(item) for item in raw_genres).casefold()
    # Genre names are localized by TMDB; IDs are language-independent.  Prefer
    # the IDs so a zh-TW / ja-JP / ko-KR rule still classifies correctly.
    genre_ids: set[int] = set()
    raw_ids = context.get("genre_ids") or []
    if isinstance(raw_ids, str):
        raw_ids = [part for part in re.split(r"[,;\s]+", raw_ids) if part.strip()]
    for value in raw_ids:
        try:
            genre_ids.add(int(value))
        except (TypeError, ValueError):
            continue
    show_type = str(context.get("show_type") or "")
    # Content first: an animated documentary is still a documentary.
    documentary = 99 in genre_ids or _is_documentary(genre_text, show_type)
    animation = not documentary and (
        16 in genre_ids
        or "动画" in genre_text
        or "animation" in genre_text
        or "anime" in genre_text
    )
    show_type_key = show_type.strip().casefold()
    variety = (
        not animation
        and not documentary
        and (
            10764 in genre_ids
            or 10767 in genre_ids
            or _is_variety(genre_text, show_type)
            # SNL-style sketch/satire shows are typed Scripted but carry both
            # Comedy and News; TMDB has no Reality/Talk genre for them.
            or (
                show_type_key == "scripted"
                and (35 in genre_ids or "喜剧" in genre_text or "comedy" in genre_text)
                and (10763 in genre_ids or "新闻" in genre_text or "news" in genre_text)
            )
            # Stand-up specials are movies/TV specials tagged Comedy; TMDB does
            # not use the TV Talk genre for them, but does add this keyword.
            or (
                "stand-up comedy" in keyword_text
                and (35 in genre_ids or "喜剧" in genre_text or "comedy" in genre_text)
            )
        )
    )
    # Pure news programmes are neither dramas nor variety; keep them out of
    # 国产剧/欧美剧 and let the catch-all bucket hold them.
    news = (
        media_type == "tv"
        and not animation
        and not documentary
        and not variety
        and show_type_key == "news"
    )
    origin = _country_list(context.get("origin_country"))
    production = _country_list(context.get("production_countries"))
    # TMDB normally returns a base code ("zh", "cn"), but accept region-tagged
    # values such as "zh-CN" / "en_US" from manual matches too.
    language = str(context.get("original_language") or "").strip().lower()
    language = re.split(r"[-_]", language, maxsplit=1)[0]

    all_countries = origin + [code for code in production if code not in origin]
    if not all_countries:
        fallback = _LANGUAGE_COUNTRY.get(language, "")
        if fallback:
            all_countries = [fallback]

    source = origin or production or all_countries
    # 粤语（TMDB 的 cn）港产片即使 origin 写成 CN/US，也应归到港台；
    # 普通话（zh）的合拍片仍按主 origin 判断，避免把《让子弹飞》这类
    # 内地电影因为 production 含 HK 而误判成港台。
    cantonese_hk_tw = (
        language == "cn"
        and any(code in all_countries for code in _HK_TW_MO)
        and not any(code in origin for code in ("KR", "JP", "HK", "TW", "MO"))
    )

    if animation:
        sub = "其他动漫"
        for code in source:
            if code in ("CN", "HK", "TW", "MO"):
                sub = "国漫"
                break
            if code == "JP":
                sub = "日漫"
                break
            if code in _WESTERN_COUNTRIES:
                sub = "欧美动漫"
                break
        return ["动漫", sub]

    if documentary:
        return ["纪录片"]

    if variety:
        return ["综艺"]

    if news:
        return ["电视剧", "其他剧"]

    if media_type == "tv":
        sub = "其他剧"
        if cantonese_hk_tw:
            sub = "港台剧"
        else:
            for code in source:
                if code in _HK_TW_MO:
                    sub = "港台剧"
                    break
                if code == "CN":
                    sub = "国产剧"
                    break
                if code == "KR":
                    sub = "韩剧"
                    break
                if code == "JP":
                    sub = "日剧"
                    break
                if code in _WESTERN_COUNTRIES:
                    sub = "欧美剧"
                    break
        return ["电视剧", sub]

    sub = "其他电影"
    if cantonese_hk_tw:
        sub = "港台电影"
    else:
        labels = {
            "KR": "韩国电影", "JP": "日本电影", "HK": "港台电影", "TW": "港台电影",
            "MO": "港台电影", "CN": "国产电影", "IN": "印度电影", "TH": "泰国电影",
        }
        for code in source:
            if code in labels:
                sub = labels[code]
                break
            if code in _WESTERN_COUNTRIES:
                sub = "欧美电影"
                break
    return ["电影", sub]

def _season_version_labels(requests: list[dict]) -> dict:
    """(show, season) -> {version_signature: label} for multi-version seasons.

    When one season carries several releases (e.g. DV 25fps + WEB-DL HDR10
    50fps), each version gets its own season folder; single-version seasons
    keep the plain template output.
    """
    groups: dict = {}
    for request in requests:
        path = str(request.get("path") or "")
        if not path:
            continue
        parsed = parse_release_name(os.path.basename(path))
        media_type = request.get("media_type") or parsed.media_type
        if media_type != "tv":
            continue
        season = request.get("season")
        if season is None:
            season = parsed.season
        if season is None:
            continue
        show = request.get("tmdb_id") or parsed.title or os.path.dirname(path)
        groups.setdefault((show, season), {})[version_signature(parsed)] = version_label(parsed)
    result: dict = {}
    for key, sigs in groups.items():
        if len(sigs) <= 1:
            continue
        seen: dict = {}
        labelled: dict = {}
        for sig, label in sigs.items():
            base = label or "版本"
            count = seen.get(base, 0)
            seen[base] = count + 1
            labelled[sig] = base if count == 0 else f"{base}-{count + 1}"
        result[key] = labelled
    return result


def _organize_target_dir(
    root_path: str,
    settings: Settings,
    context: dict,
    media_type: str,
    target_root: str | None = None,
) -> tuple[str, list[str], str]:
    root_path = os.path.realpath(target_root or root_path)
    parts: list[str] = []
    if bool(settings.data.get("organize_categories", True)):
        parts.extend(_category_parts(context, media_type))
    parts.extend(_render_path_parts(
        settings.template_for(media_type, "folder", mode="organize"), context
    ))
    if media_type == "tv" and str(context.get("season") or "").strip():
        # No parsed season/episode (e.g. a variety special): do not create a
        # bare "Season" directory.
        season_parts = _render_path_parts(
            settings.template_for(media_type, "season", mode="organize"), context
        )
        # 多版本季：把版本判别符追加到季文件夹名，拆成多个季目录。
        season_version = str(context.get("season_version") or "").strip()
        if season_version and season_parts:
            season_parts[-1] = sanitize_component(f"{season_parts[-1]} ({season_version})", 220)
        parts.extend(season_parts)
    target_dir = os.path.realpath(os.path.join(root_path, *parts)) if parts else root_path
    try:
        if os.path.commonpath([root_path, target_dir]) != root_path:
            return "", [], "目标目录越出媒体根目录"
    except ValueError:
        return "", [], "目标目录越出媒体根目录"
    if os.path.exists(target_dir) and not os.path.isdir(target_dir):
        return "", [], "目标目录已存在同名文件"
    missing: list[str] = []
    cursor = target_dir
    while cursor != root_path and not os.path.exists(cursor):
        missing.append(cursor)
        parent = _parent(cursor)
        if parent == cursor:
            break
        cursor = parent
    missing.reverse()
    return target_dir, missing, ""


# ---------------------------------------------------------------------------
# plan building
# ---------------------------------------------------------------------------


def _match_from_request(
    request: dict, tmdb: TMDBClient
) -> tuple[TMDBMatch | None, str]:
    tmdb_id = request.get("tmdb_id")
    requested_type = str(request.get("media_type") or "")
    if tmdb is None:
        return None, ""
    if tmdb_id:
        if not tmdb.enabled:
            return None, "未配置 TMDB Token"
        # TMDB movie/tv ids are separate namespaces.  When the caller did not
        # say which one it is, try both instead of assuming "movie".
        types = [requested_type] if requested_type else ["movie", "tv"]
        last_error = ""
        for media_type in types:
            try:
                match = tmdb.lookup(int(tmdb_id), media_type)
            except (TMDBError, ValueError, TypeError) as exc:
                last_error = str(exc)
                continue
            if match is None:
                continue
            season = request.get("season")
            episode = request.get("episode")
            if media_type == "tv" and season and episode:
                try:
                    ep = tmdb.episode(int(tmdb_id), int(season), int(episode))
                    match.episode_title = ep.get("name") or ""
                except TMDBError:
                    pass
            return match, ""
        return None, f"TMDB: {last_error}" if last_error else "TMDB ID 不存在"
    # Manual title without a TMDB id.
    title = request.get("title") or ""
    if title:
        return (
            TMDBMatch(
                media_type=requested_type or "movie",
                title=title,
                year=request.get("year"),
                episode_title=request.get("episode_title") or "",
            ),
            "",
        )
    return None, ""

def build_plan(
    requests: list[dict],
    settings: Settings,
    db: Database,
    probe_runner: ProbeRunner,
    tmdb: TMDBClient,
    *,
    target_root: str | None = None,
) -> dict:
    plan_id = uuid.uuid4().hex
    created = time.time()
    ops: list[dict] = []
    warnings: list[str] = []
    folder_seen: set[str] = set()
    version_labels = _season_version_labels(requests)

    for request in requests:
        mode = str(request.get("mode") or settings.data.get("rename_mode") or "inplace")
        if mode not in ("inplace", "organize"):
            mode = "inplace"
        organize = mode == "organize"
        source = str(request.get("path") or "").strip()
        if not source:
            continue
        source = os.path.abspath(source)
        root = settings.find_root(source)
        if root is None:
            warnings.append(f"跳过不在媒体库列表内的路径：{source}")
            continue
        if not os.path.isfile(source) or os.path.islink(source):
            warnings.append(f"跳过不存在或为符号链接的文件：{source}")
            continue
        try:
            stat = os.stat(source)
        except OSError as exc:
            warnings.append(f"无法读取 {source}：{exc}")
            continue
        try:
            media = probe_runner.probe(source)
        except ProbeError as exc:
            media = None
            warnings.append(f"媒体探测失败 {os.path.basename(source)}：{exc}")

        parsed = parse_release_name(os.path.basename(source))
        parsed.web_source = best_web_source(
            parsed.web_source, (media or {}).get("web_source")
        )
        match, match_error = _match_from_request(request, tmdb)
        media_type = (
            request.get("media_type")
            or (match.media_type if match else "")
            or parsed.media_type
        )
        if match_error:
            warnings.append(f"{os.path.basename(source)}：{match_error}")

        overrides = {
            "title": request.get("title") or "",
            "year": request.get("year"),
            "season": request.get("season"),
            "episode": request.get("episode"),
            "episode_title": request.get("episode_title") or "",
            "tmdb_id": request.get("tmdb_id"),
            "media_type": media_type,
            "websource": request.get("websource"),
        }
        overrides = {k: v for k, v in overrides.items() if v not in (None, "")}
        overrides.update({k: v for k, v in (request.get("manual") or {}).items() if v not in (None, "")})
        context = build_context(
            parsed,
            media,
            match,
            include_tmdb_tag=bool(settings.data["include_tmdb_tag"]),
            overrides=overrides,
            media_type=media_type,
            allow_release_tags=bool(settings.data.get("allow_release_tags")),
        )
        context["season_version"] = version_labels.get(
            (request.get("tmdb_id") or parsed.title or os.path.dirname(source), context.get("season")),
            {},
        ).get(version_signature(parsed), "")
        if not context.get("title"):
            warnings.append(
                f"{os.path.basename(source)}：没有 TMDB 匹配，已跳过"
                "（命名字段只使用 TMDB + ffprobe/MediaInfo）"
            )
            continue
        missing = missing_required_fields(context, media_type) if settings.data.get("strict_validation", True) else []
        if missing:
            warnings.append(f"{os.path.basename(source)}：缺少必要字段：{'、'.join(missing)}，请补全或重新识别")
            continue
        template = settings.template_for(media_type, "file", mode=mode)
        for token in ("title", "year", "source", "resolution", "video_codec_short", "hdr", "bit_depth_tag", "fps_tag", "audio"):
            if "{" + token + "}" not in template:
                warnings.append(f"{os.path.basename(source)}：模板未包含 {{{token}}}，新名称不会显示该字段")
        try:
            rendered = render_template(template, context)
        except Exception as exc:
            warnings.append(f"模板渲染失败 {os.path.basename(source)}：{exc}")
            continue
        stem = sanitize_component(rendered, 220)
        extension = os.path.splitext(os.path.basename(source))[1]
        create_dirs: list[str] = []
        if organize:
            target_dir, create_dirs, dir_error = _organize_target_dir(
                root["path"], settings, context, media_type, target_root=target_root
            )
            if dir_error:
                warnings.append(f"{os.path.basename(source)}：{dir_error}")
                continue
            target = os.path.join(target_dir, stem + extension)
        else:
            target = os.path.join(_parent(source), stem + extension)
        status, reason = _classify(
            source, target, "file", allow_missing_parent=organize
        )
        ops.append(
            {
                "kind": "file",
                "source": source,
                "target": target,
                "status": status,
                "reason": reason,
                "size": stat.st_size,
                "owner": source,
                "mode": mode,
                "create_dirs": create_dirs,
            }
        )
        if status == "ok":
            ops.extend(_sidecar_ops(
                source, target, settings, source,
                allow_missing_parent=organize,
            ))
            if not organize:
                folder = _folder_op(source, settings, context, media_type, source, root["path"])
                if folder and folder["source"] not in folder_seen:
                    folder_seen.add(folder["source"])
                    ops.append(folder)

    summary = {
        "total": len(ops),
        "ok": sum(1 for op in ops if op["status"] == "ok"),
        "same": sum(1 for op in ops if op["status"] == "same"),
        "conflict": sum(1 for op in ops if op["status"] == "conflict"),
        "missing": sum(1 for op in ops if op["status"] == "missing"),
        "unsafe": sum(1 for op in ops if op["status"] == "unsafe"),
        "files": sum(1 for op in ops if op["kind"] == "file"),
        "sidecars": sum(1 for op in ops if op["kind"] == "sidecar"),
        "folders": sum(1 for op in ops if op["kind"] == "folder"),
    }
    return {
        "id": plan_id,
        "created_at": created,
        "ops": ops,
        "warnings": warnings,
        "summary": summary,
        "settings": {
            "dry_run_default": bool(settings.data["dry_run_default"]),
            "rename_sidecars": bool(settings.data["rename_sidecars"]),
            "rename_folders": bool(settings.data["rename_folders"]),
            "rename_mode": (
                "mixed" if len({op.get("mode") for op in ops if op.get("mode")}) > 1
                else next(iter({op.get("mode") for op in ops if op.get("mode")}), "inplace")
            ),
        },
    }


def build_plan_cd2(
    requests: list[dict],
    settings: Settings,
    db: Database,
    probe_runner: ProbeRunner,
    tmdb: TMDBClient,
    *,
    target_root: str | None = None,
) -> dict:
    """Build a plan for CD2 virtual paths; no local filesystem required."""
    plan_id = uuid.uuid4().hex
    created = time.time()
    ops: list[dict] = []
    warnings: list[str] = []
    url = settings.data.get("cd2_url") or ""
    auth = {
        "username": settings.data.get("cd2_username", ""),
        "password": settings.data.get("cd2_password", ""),
        "token": settings.data.get("cd2_token", ""),
    }

    # Per-plan directory listing cache.  A season of episodes shares one parent
    # directory; one GetSubFiles call replaces a find_file RPC per file, which
    # matters a lot for cloud-provider rate limits.
    dir_cache: dict[str, list[dict] | None] = {}

    def _list_dir(dirpath: str) -> list[dict] | None:
        """List one directory once per plan; None means listing failed."""
        key = "/" + str(dirpath).strip("/")
        if key in dir_cache:
            return dir_cache[key]
        try:
            entries = list_subfiles(url, key, timeout=20.0, **auth)
            dir_cache[key] = entries
        except Exception:
            # Network hiccup or nonexistent directory: fall back to find_file.
            dir_cache[key] = None
        return dir_cache[key]

    def _lookup(dirpath: str, name: str) -> dict | None:
        entries = _list_dir(dirpath)
        if entries is not None:
            for entry in entries:
                if entry.get("name") == name:
                    return entry
            return None
        return find_file(url, posixpath.join(dirpath, name), **auth)

    version_labels = _season_version_labels(requests)

    for request in requests:
        mode = str(request.get("mode") or settings.data.get("rename_mode") or "inplace")
        if mode not in ("inplace", "organize"):
            mode = "inplace"
        organize = mode == "organize"
        source = "/" + str(request.get("path") or "").strip("/")
        if source == "/":
            continue
        root = settings.find_root(source)
        if root is None:
            warnings.append(f"跳过不在媒体库列表内的路径：{source}")
            continue
        info = _lookup(posixpath.dirname(source), posixpath.basename(source))
        if not info or info.get("is_dir"):
            warnings.append(f"CD2 文件不存在：{source}")
            continue
        media = None
        try:
            # Cached probe result means the stream is never read: skip
            # download_url (and its RPC, and the provider bandwidth).
            media = probe_runner.peek_cached(
                source, int(info.get("size") or 0), float(info.get("mtime") or 0)
            )
            if media is None:
                link = download_url(url, source, **auth)
                media = probe_runner.probe_remote(
                    source, link, size=info.get("size", 0), mtime=info.get("mtime", 0),
                    refetch_url=lambda: download_url(url, source, **auth),
                )
        except Exception as exc:
            warnings.append(f"CD2 探测失败 {posixpath.basename(source)}：{exc}")

        parsed = parse_release_name(posixpath.basename(source))
        match, match_error = _match_from_request(request, tmdb)
        media_type = (
            request.get("media_type")
            or (match.media_type if match else "")
            or parsed.media_type
        )
        if match_error:
            warnings.append(f"{posixpath.basename(source)}：{match_error}")
        overrides = {
            "title": request.get("title") or "",
            "year": request.get("year"),
            "season": request.get("season"),
            "episode": request.get("episode"),
            "episode_title": request.get("episode_title") or "",
            "tmdb_id": request.get("tmdb_id"),
            "media_type": media_type,
            "websource": request.get("websource"),
        }
        overrides = {k: v for k, v in overrides.items() if v not in (None, "")}
        overrides.update({k: v for k, v in (request.get("manual") or {}).items() if v not in (None, "")})
        context = build_context(
            parsed, media, match,
            include_tmdb_tag=bool(settings.data["include_tmdb_tag"]),
            overrides=overrides, media_type=media_type,
            allow_release_tags=bool(settings.data.get("allow_release_tags")),
        )
        context["season_version"] = version_labels.get(
            (request.get("tmdb_id") or parsed.title or posixpath.dirname(source), context.get("season")),
            {},
        ).get(version_signature(parsed), "")
        if not context.get("title"):
            warnings.append(f"{posixpath.basename(source)}：没有 TMDB 匹配，已跳过")
            continue
        missing = missing_required_fields(context, media_type) if settings.data.get("strict_validation", True) else []
        if missing:
            warnings.append(f"{posixpath.basename(source)}：缺少必要字段：{'、'.join(missing)}，请补全或重新识别")
            continue
        template = settings.template_for(media_type, "file", mode=mode)
        for token in ("title", "year", "source", "resolution", "video_codec_short", "hdr", "bit_depth_tag", "fps_tag", "audio"):
            if "{" + token + "}" not in template:
                warnings.append(f"{posixpath.basename(source)}：模板未包含 {{{token}}}，新名称不会显示该字段")
        try:
            rendered = render_template(template, context)
        except Exception as exc:
            warnings.append(f"模板渲染失败 {posixpath.basename(source)}：{exc}")
            continue
        stem = sanitize_component(rendered, 220)
        extension = posixpath.splitext(source)[1]
        create_dirs: list[str] = []
        if organize:
            parts: list[str] = []
            if bool(settings.data.get("organize_categories", True)):
                parts.extend(_category_parts(context, media_type))
            parts.extend(_render_path_parts(
                settings.template_for(media_type, "folder", mode="organize"), context
            ))
            if media_type == "tv" and str(context.get("season") or "").strip():
                season_parts = _render_path_parts(
                    settings.template_for(media_type, "season", mode="organize"), context
                )
                season_version = str(context.get("season_version") or "").strip()
                if season_version and season_parts:
                    season_parts[-1] = sanitize_component(f"{season_parts[-1]} ({season_version})", 220)
                parts.extend(season_parts)
            base_root = target_root or root["path"]
            target_dir = posixpath.join(base_root, *parts) if parts else base_root
            cursor = base_root
            for part in parts:
                cursor = posixpath.join(cursor, part)
                create_dirs.append(cursor)
            target = posixpath.join(target_dir, stem + extension)
        else:
            target = posixpath.join(posixpath.dirname(source), stem + extension)
        if source == target:
            status, reason = "same", "名称未变化"
        elif _lookup(posixpath.dirname(target), posixpath.basename(target)):
            status, reason = "conflict", "目标已存在"
        else:
            status, reason = "ok", ""
        ops.append({
            "kind": "file", "source": source, "target": target,
            "status": status, "reason": reason, "size": int(info.get("size") or 0),
            "owner": source, "mode": mode, "create_dirs": create_dirs,
            "backend": "cd2",
        })

    summary = {
        "total": len(ops),
        "ok": sum(1 for op in ops if op["status"] == "ok"),
        "same": sum(1 for op in ops if op["status"] == "same"),
        "conflict": sum(1 for op in ops if op["status"] == "conflict"),
        "missing": sum(1 for op in ops if op["status"] == "missing"),
        "unsafe": 0,
        "files": sum(1 for op in ops if op["kind"] == "file"),
        "sidecars": 0, "folders": 0,
    }
    modes = {op.get("mode") for op in ops if op.get("mode")}
    return {
        "id": plan_id, "created_at": created, "ops": ops,
        "warnings": warnings, "summary": summary,
        "settings": {
            "dry_run_default": bool(settings.data["dry_run_default"]),
            "rename_sidecars": bool(settings.data["rename_sidecars"]),
            "rename_folders": bool(settings.data["rename_folders"]),
            "rename_mode": "mixed" if len(modes) > 1 else next(iter(modes), "inplace"),
        },
    }


# ---------------------------------------------------------------------------
# execute / undo
# ---------------------------------------------------------------------------


def _rename(source: str, target: str) -> None:
    if source != target and source.casefold() == target.casefold():
        temp = source + f".my-rename-case-tmp-{uuid.uuid4().hex[:6]}"
        os.rename(source, temp)
        try:
            os.rename(temp, target)
        except OSError:
            try:
                os.rename(temp, source)
            except OSError:
                log.exception("failed to restore %s after case-only rename", source)
            raise
        return
    os.rename(source, target)


def _selected_ops(plan: dict, sources: list[str] | None) -> list[dict]:
    if not sources:
        return list(plan["ops"])
    selected = {os.path.abspath(s) for s in sources}
    return [op for op in plan["ops"] if op.get("owner") in selected]


def _alt_target(target: str) -> str:
    """Next non-existing sibling name: "name (1).ext", "name (2).ext", ..."""
    base, ext = os.path.splitext(target)
    index = 1
    while True:
        candidate = f"{base} ({index}){ext}"
        if not os.path.lexists(candidate):
            return candidate
        index += 1


def _resolve_local_conflict(source: str, target: str, policy: str) -> tuple[str, str]:
    """Apply a user-chosen conflict policy; return (final_target, note)."""
    if policy == "overwrite":
        if os.path.isdir(target):
            raise OSError(f"目标路径是目录，无法覆盖：{target}")
        os.replace(source, target)
        return target, "已覆盖已有目标文件（旧文件未备份，无法撤销恢复）"
    if policy == "rename":
        final = _alt_target(target)
        _rename(source, final)
        return final, "两者都保留，已自动加序号"
    raise PlanError(f"未知冲突处理方式：{policy}")


def _cleanup_local_dirs(source_dirs: list[str], settings: Settings) -> list[str]:
    removed: list[str] = []
    seen: set[str] = set()
    for source_dir in source_dirs:
        current = os.path.realpath(source_dir)
        root = settings.find_root(current)
        if not root:
            continue
        stop = os.path.realpath(root["path"])
        while current != stop and current.startswith(stop + os.sep):
            if current in seen:
                break
            seen.add(current)
            try:
                os.rmdir(current)
            except OSError:
                break
            removed.append(current)
            current = os.path.dirname(current)
    return removed


def _cleanup_remote_dirs(source_dirs: list[str], settings: Settings, auth: dict) -> list[str]:
    removed: list[str] = []
    seen: set[str] = set()
    url = settings.data.get("cd2_url") or ""
    for source_dir in source_dirs:
        current = posixpath.normpath(source_dir)
        root = None
        for candidate in settings.data.get("roots") or []:
            base = posixpath.normpath(candidate.get("path") or "")
            if base and (current == base or current.startswith(base.rstrip("/") + "/")):
                if root is None or len(base) > len(root):
                    root = base
        while root and current != root and current.startswith(root.rstrip("/") + "/"):
            if current in seen:
                break
            seen.add(current)
            try:
                if list_subfiles(url, current, **auth):
                    break
                delete_file(url, current, **auth)
            except Exception:
                log.debug("CD2 empty-dir cleanup stopped at %s", current, exc_info=True)
                break
            removed.append(current)
            current = posixpath.dirname(current)
    return removed


class _JournalResults(list):
    def __init__(self, journal: "_BatchJournal") -> None:
        super().__init__()
        self.journal = journal

    def append(self, entry: dict) -> None:
        seq = entry.pop("_journal_seq", None)
        super().append(entry)
        if seq is not None:
            self.journal.record(seq, entry)


class _BatchJournal:
    def __init__(self, db: Database, batch_id: str, ops: list[dict], dry_run: bool) -> None:
        self.db = db
        self.batch_id = batch_id
        self.enabled = not dry_run and bool(ops)
        self.results = _JournalResults(self)
        if not self.enabled:
            return
        db.create_batch(
            batch_id, dry_run=False, status="running", summary={"total": len(ops)}
        )
        db.add_operations(batch_id, [
            {**op, "seq": index, "status": "queued", "reason": ""}
            for index, op in enumerate(ops)
        ])

    def pending(self, seq: int, op: dict) -> None:
        if self.enabled:
            self.db.add_operations(self.batch_id, [
                {**op, "seq": seq, "status": "pending", "reason": ""}
            ])

    def record(self, seq: int, entry: dict) -> None:
        if self.enabled:
            self.db.add_operations(self.batch_id, [{**entry, "seq": seq}])

    def finish(self, summary: dict) -> None:
        if self.enabled:
            self.db.finish_batch(self.batch_id, status="done", summary=summary)


def apply_plan(
    plan: dict,
    db: Database,
    *,
    sources: list[str] | None = None,
    dry_run: bool = True,
    confirm: bool = False,
    settings: Settings | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    conflict_policies: dict[str, str] | None = None,
) -> dict:
    if not dry_run and not confirm:
        raise PlanError("实际执行需要 confirm=true")
    ops = _selected_ops(plan, sources)
    if any(op.get("backend") == "cd2" for op in ops):
        if settings is None:
            raise PlanError("CD2 原生计划缺少连接配置")
        return _apply_plan_cd2(
            plan, db, ops, settings,
            dry_run=dry_run, confirm=confirm, progress=progress,
            conflict_policies=conflict_policies,
        )
    # File and sidecar operations first, folder operations last.
    order = {"file": 0, "sidecar": 1, "folder": 2}
    ops = sorted(ops, key=lambda op: (order.get(op.get("kind"), 9), op.get("source", "")))
    total_ops = len(ops)
    policies = conflict_policies or {}

    def _policy_for(op: dict) -> str:
        return str(policies.get(op.get("source", "")) or "").lower()

    batch_id = uuid.uuid4().hex
    journal = _BatchJournal(db, batch_id, ops, dry_run)
    results = journal.results
    with _APPLY_LOCK:
        for index, op in enumerate(ops):
            journal.pending(index, op)
            if progress is not None:
                progress(index + 1, total_ops, op.get("source", ""))
            entry = {**op, "_journal_seq": index}
            policy = _policy_for(op)
            conflict_action = policy in ("overwrite", "rename") and op.get("kind") == "file"
            if op.get("status") != "ok" and not (
                op.get("status") == "conflict" and conflict_action
            ):
                entry["result"] = "skipped"
                entry["error"] = op.get("reason") or op.get("status")
                results.append(entry)
                continue
            source, target = op["source"], op["target"]
            organize = op.get("mode") == "organize"
            created_dirs: list[str] = []
            if not dry_run and op.get("create_dirs"):
                try:
                    for directory in op["create_dirs"]:
                        if os.path.isdir(directory):
                            continue
                        os.makedirs(directory, exist_ok=False)
                        created_dirs.append(directory)
                except OSError as exc:
                    entry["result"] = "error"
                    entry["error"] = f"创建目标目录失败：{exc}"
                    for directory in reversed(created_dirs):
                        try:
                            os.rmdir(directory)
                        except OSError:
                            pass
                    results.append(entry)
                    continue
            status, reason = _classify(
                source, target, op.get("kind", "file"),
                allow_missing_parent=organize and dry_run,
            )
            if status == "conflict" and conflict_action and not dry_run:
                try:
                    final, note = _resolve_local_conflict(source, target, policy)
                    entry["result"] = "renamed"
                    entry["target"] = final
                    entry["error"] = note
                    entry["created_dirs"] = created_dirs
                except OSError as exc:
                    entry["result"] = "error"
                    entry["error"] = str(exc)
                    for directory in reversed(created_dirs):
                        try:
                            os.rmdir(directory)
                        except OSError:
                            pass
                    log.exception("conflict %s policy failed: %s -> %s", policy, source, target)
                results.append(entry)
                continue
            if status != "ok" and status != "same":
                if status == "conflict" and conflict_action and dry_run:
                    # Show what the chosen policy would do without touching disk.
                    entry["result"] = "would_rename"
                    if policy == "rename":
                        entry["target"] = _alt_target(target)
                    entry["error"] = "覆盖目标" if policy == "overwrite" else "两者都保留（自动加序号）"
                    results.append(entry)
                    continue
                entry["result"] = "error" if status not in ("conflict", "missing") else status
                entry["error"] = reason
                for directory in reversed(created_dirs):
                    try:
                        os.rmdir(directory)
                    except OSError:
                        pass
                results.append(entry)
                continue
            if status == "same":
                entry["result"] = "same"
                entry["created_dirs"] = created_dirs
                results.append(entry)
                continue
            if dry_run:
                entry["result"] = "would_rename"
                results.append(entry)
                continue
            try:
                _rename(source, target)
                entry["result"] = "renamed"
                entry["error"] = ""
                entry["created_dirs"] = created_dirs
            except OSError as exc:
                entry["result"] = "error"
                entry["error"] = str(exc)
                for directory in reversed(created_dirs):
                    try:
                        os.rmdir(directory)
                    except OSError:
                        pass
                log.exception("rename failed: %s -> %s", source, target)
            results.append(entry)

    actual = [r for r in results if r.get("result") == "renamed"]
    cleaned_dirs: list[str] = []
    if not dry_run and settings is not None and settings.data.get("delete_empty_dirs", True):
        source_dirs = [
            os.path.dirname(r.get("source", ""))
            for r in actual
            if r.get("mode") == "organize" and r.get("source")
        ]
        cleaned_dirs = _cleanup_local_dirs(source_dirs, settings)
    summary = {
        "total": len(results),
        "renamed": len(actual),
        "would_rename": sum(1 for r in results if r.get("result") == "would_rename"),
        "same": sum(1 for r in results if r.get("result") == "same"),
        "skipped": sum(1 for r in results if r.get("result") == "skipped"),
        "error": sum(1 for r in results if r.get("result") == "error"),
        "conflict": sum(1 for r in results if r.get("result") == "conflict"),
        "missing": sum(1 for r in results if r.get("result") == "missing"),
    }

    journal.finish(summary)
    return {
        "plan_id": plan["id"],
        "batch_id": batch_id if journal.enabled else "",
        "dry_run": dry_run,
        "results": results,
        "summary": summary,
        "cleaned_dirs": cleaned_dirs,
    }


def _apply_plan_cd2(
    plan: dict, db: Database, ops: list[dict], settings: Settings,
    *, dry_run: bool, confirm: bool,
    progress: Callable[[int, int, str], None] | None = None,
    conflict_policies: dict[str, str] | None = None,
) -> dict:
    url = settings.data.get("cd2_url") or ""
    auth = {
        "username": settings.data.get("cd2_username", ""),
        "password": settings.data.get("cd2_password", ""),
        "token": settings.data.get("cd2_token", ""),
    }
    policies = conflict_policies or {}
    batch_id = uuid.uuid4().hex
    journal = _BatchJournal(db, batch_id, ops, dry_run)
    results = journal.results
    total_ops = len(ops)
    # Directories already confirmed to exist (or just created) within this
    # batch: skips one find_file RPC per file for shared season folders.
    known_dirs: set[str] = set()
    with _APPLY_LOCK:
        for index, op in enumerate(ops):
            journal.pending(index, op)
            if progress is not None:
                progress(index + 1, total_ops, op.get("source", ""))
            entry = {**op, "_journal_seq": index}
            policy = str(policies.get(op.get("source", "")) or "").lower()
            conflict_action = (
                op.get("status") == "conflict" and op.get("kind") == "file"
                and policy in ("overwrite", "rename")
            )
            if op.get("status") != "ok" and not conflict_action:
                entry["result"] = "skipped"
                entry["error"] = op.get("reason") or op.get("status")
                results.append(entry)
                continue
            source, target = op["source"], op["target"]
            if source == target:
                entry["result"] = "same"
                results.append(entry)
                continue
            if dry_run:
                entry["result"] = "would_rename"
                results.append(entry)
                continue
            created: list[str] = []
            try:
                for directory in op.get("create_dirs") or []:
                    if directory in known_dirs:
                        continue
                    if find_file(url, directory, **auth):
                        known_dirs.add(directory)
                        continue
                    parent = posixpath.dirname(directory)
                    name = posixpath.basename(directory)
                    create_folder(url, parent, name, **auth)
                    known_dirs.add(directory)
                    created.append(directory)
                target_dir = posixpath.dirname(target)
                target_name = posixpath.basename(target)
                # Conflict ops run with the user-chosen CD2 conflict policy:
                # overwrite replaces the existing target (no backup), rename
                # keeps both files (CD2 picks the alternate name).
                if conflict_action:
                    moved = move_file(url, [source], target_dir, **auth, conflict_policy=policy)
                    moved_path = (moved.get("paths") or [posixpath.join(target_dir, posixpath.basename(source))])[0]
                    if policy == "overwrite" and posixpath.basename(moved_path) != target_name:
                        rename_file(url, moved_path, target_name, **auth)
                        entry["target"] = target
                        entry["error"] = "已覆盖已有目标文件（旧文件未备份，无法撤销恢复）"
                    else:
                        entry["target"] = moved_path
                        entry["error"] = "两者都保留，已自动加序号" if policy == "rename" else ""
                elif posixpath.dirname(source) == target_dir:
                    rename_file(url, source, target_name, **auth)
                else:
                    moved = move_file(url, [source], target_dir, **auth)
                    moved_path = (moved.get("paths") or [posixpath.join(target_dir, posixpath.basename(source))])[0]
                    if posixpath.basename(moved_path) != target_name:
                        rename_file(url, moved_path, target_name, **auth)
                entry["result"] = "renamed"
                entry["created_dirs"] = created
                if not conflict_action:
                    entry["error"] = ""
            except Exception as exc:
                entry["result"] = "error"
                entry["error"] = str(exc)
                entry["created_dirs"] = created
                log.exception("CD2 rename failed: %s -> %s", source, target)
            results.append(entry)
    actual = [r for r in results if r.get("result") == "renamed"]
    cleaned_dirs: list[str] = []
    if not dry_run and settings.data.get("delete_empty_dirs", True):
        source_dirs = [
            posixpath.dirname(r.get("source", ""))
            for r in actual
            if r.get("mode") == "organize" and r.get("source")
        ]
        try:
            cleaned_dirs = _cleanup_remote_dirs(source_dirs, settings, auth)
        except Exception:
            log.exception("CD2 empty-dir cleanup failed")
    summary = {
        "total": len(results), "renamed": len(actual),
        "would_rename": sum(1 for r in results if r.get("result") == "would_rename"),
        "same": sum(1 for r in results if r.get("result") == "same"),
        "skipped": sum(1 for r in results if r.get("result") == "skipped"),
        "error": sum(1 for r in results if r.get("result") == "error"),
        "conflict": sum(1 for r in results if r.get("result") == "conflict"),
        "missing": sum(1 for r in results if r.get("result") == "missing"),
    }
    journal.finish(summary)
    return {
        "plan_id": plan["id"], "batch_id": batch_id if journal.enabled else "",
        "dry_run": dry_run, "results": results, "summary": summary,
        "cleaned_dirs": cleaned_dirs,
    }


def recover_interrupted_batches(db: Database, settings: Settings | None = None) -> dict:
    stats = {"batches": 0, "renamed": 0, "interrupted": 0}
    auth = {
        "username": settings.data.get("cd2_username", "") if settings else "",
        "password": settings.data.get("cd2_password", "") if settings else "",
        "token": settings.data.get("cd2_token", "") if settings else "",
    }
    url = settings.data.get("cd2_url") or "" if settings else ""
    for batch_id in db.running_batches():
        batch = db.get_batch(batch_id)
        if not batch:
            continue
        stats["batches"] += 1
        changed = False
        for op in batch.get("operations") or []:
            status = op.get("status")
            if status == "queued":
                db.update_operation_status(op["id"], "interrupted", "服务中断时尚未执行")
                op["status"] = "interrupted"
                changed = True
                continue
            if status != "pending":
                continue
            source, target = op.get("source", ""), op.get("target", "")
            try:
                if op.get("backend") == "cd2":
                    if settings is None:
                        continue
                    source_exists = bool(find_file(url, source, **auth))
                    target_exists = bool(find_file(url, target, **auth))
                else:
                    source_exists = os.path.lexists(source)
                    target_exists = os.path.lexists(target)
            except Exception:
                log.warning("cannot reconcile interrupted operation %s", op.get("id"), exc_info=True)
                continue
            if target_exists and not source_exists:
                db.update_operation_status(op["id"], "renamed", "重启对账确认已执行")
                op["status"] = "renamed"
                stats["renamed"] += 1
            else:
                if source_exists and target_exists:
                    reason = "源和目标同时存在，请人工核对"
                elif source_exists:
                    reason = "源文件仍在，操作未确认执行"
                else:
                    reason = "源和目标均不存在，请人工核对"
                db.update_operation_status(op["id"], "interrupted", reason)
                op["status"] = "interrupted"
            changed = True
        operations = batch.get("operations") or []
        interrupted = sum(
            1 for op in operations
            if op.get("status") in ("pending", "queued", "interrupted")
        )
        summary = {
            "total": len(operations),
            "renamed": sum(1 for op in operations if op.get("status") == "renamed"),
            "error": sum(1 for op in operations if op.get("status") == "error"),
            "skipped": sum(1 for op in operations if op.get("status") == "skipped"),
            "interrupted": interrupted,
        }
        db.finish_batch(
            batch_id, status="interrupted" if interrupted else "done", summary=summary
        )
        stats["interrupted"] += interrupted
        if changed:
            log.info(
                "recovered batch %s: renamed=%d interrupted=%d",
                batch_id, summary["renamed"], interrupted,
            )
    return stats


def undo_batch(batch_id: str, db: Database, settings: Settings | None = None) -> dict:
    batch = db.get_batch(batch_id)
    if not batch:
        raise PlanError("批次不存在")
    if batch.get("status") == "undone":
        raise PlanError("该批次已经撤销过")
    if batch.get("dry_run"):
        raise PlanError("预览批次不能撤销")

    results: list[dict] = []
    with _APPLY_LOCK:
        for op in reversed(batch.get("operations", [])):
            if op.get("status") != "renamed":
                continue
            target, source = op["target"], op["source"]
            # 判定依据：目标文件在本地是否可见。本地盘或 FUSE 挂载可见时
            # 直接 rename 还原（FUSE 上的 rename 等价于一次 CD2 操作）；
            # 不可见（如容器内未挂载 /115open 的原生 CD2 模式）才走 gRPC。
            # 旧逻辑用「源文件不存在」推断 remote——本地整理后源文件必然
            # 不存在，会把本地撤销误送进 CD2 分支而永远 missing。
            remote = (
                settings is not None
                and target.startswith("/")
                and not os.path.lexists(target)
            )
            if remote:
                url = settings.data.get("cd2_url") or ""
                auth = {
                    "username": settings.data.get("cd2_username", ""),
                    "password": settings.data.get("cd2_password", ""),
                    "token": settings.data.get("cd2_token", ""),
                }
                if not find_file(url, target, **auth):
                    results.append({**op, "result": "missing", "error": "目标已不存在"})
                    continue
                if find_file(url, source, **auth):
                    results.append({**op, "result": "conflict", "error": "原名称已被占用"})
                    continue
                try:
                    if posixpath.dirname(target) == posixpath.dirname(source):
                        rename_file(url, target, posixpath.basename(source), **auth)
                    else:
                        moved = move_file(url, [target], posixpath.dirname(source), **auth)
                        moved_path = (moved.get("paths") or [posixpath.join(posixpath.dirname(source), posixpath.basename(target))])[0]
                        if posixpath.basename(moved_path) != posixpath.basename(source):
                            rename_file(url, moved_path, posixpath.basename(source), **auth)
                    for directory in reversed(op.get("created_dirs") or []):
                        try:
                            if not list_subfiles(url, directory, **auth):
                                delete_file(url, directory, **auth)
                        except Exception:
                            pass
                    results.append({**op, "result": "restored"})
                except Exception as exc:
                    results.append({**op, "result": "error", "error": str(exc)})
                continue
            if not os.path.lexists(target):
                results.append({**op, "result": "missing", "error": "目标已不存在"})
                continue
            if os.path.lexists(source):
                results.append({**op, "result": "conflict", "error": "原名称已被占用"})
                continue
            try:
                _rename(target, source)
                for directory in reversed(op.get("created_dirs") or []):
                    try:
                        os.rmdir(directory)
                    except OSError:
                        pass
                entry = {**op, "result": "restored"}
                if "未备份" in str(op.get("reason") or ""):
                    # P2#10: 该行当初以覆盖方式整理，被替换的旧目标文件
                    # 没有备份——撤销只能还原新文件，旧内容无法恢复。
                    entry["warning"] = "此行曾覆盖已有目标文件，被替换的旧文件未备份，无法恢复"
                results.append(entry)
                db.update_operation_status(op["id"], "undone", "")
            except OSError as exc:
                results.append({**op, "result": "error", "error": str(exc)})
    all_ok = all(r.get("result") == "restored" for r in results)
    db.mark_batch_undone(batch_id, "undone" if all_ok else "undo_partial")
    return {
        "batch_id": batch_id,
        "status": "undone" if all_ok else "undo_partial",
        "results": results,
        "summary": {
            "restored": sum(1 for r in results if r.get("result") == "restored"),
            "conflict": sum(1 for r in results if r.get("result") == "conflict"),
            "missing": sum(1 for r in results if r.get("result") == "missing"),
            "error": sum(1 for r in results if r.get("result") == "error"),
            "unrecoverable": sum(1 for r in results if r.get("warning")),
        },
    }
