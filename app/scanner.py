"""Directory scanning: collect video files, probe them and match TMDB."""

from __future__ import annotations

import json
import logging
import os
import posixpath
import queue
import threading
import re
import time
from collections import Counter, deque
from contextlib import contextmanager
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from .config import Settings
from .jobs import JobCancelled
from .models import ParsedRelease, ScanItem
from .naming import (
    build_context,
    parse_release_name,
    render_template,
    sanitize_component,
    version_label,
    version_signature,
)
from .probe import ProbeError, ProbeRunner
from .tmdb import TMDBClient, TMDBError
from .websource import best_web_source
from .cd2_grpc import download_url, force_expire_dir_cache, list_subfiles

log = logging.getLogger(__name__)

# 绝对保护上限：扫描是全量流式处理（发现贯穿全程，组完成即回调），
# 不再在默认单段大小（max_scan_files）处截断；只有达到这个规模才
# 停止并明确提示，防止失控库拖垮内存。
HARD_SCAN_MAX_FILES = 100_000


@dataclass
class FileEntry:
    path: str
    name: str
    size: int
    mtime: float


def _skip_dir(name: str, settings: Settings) -> bool:
    key = name.casefold()
    skip = {str(item).casefold() for item in settings.data.get("skip_dirs", [])}
    if key in skip:
        return True
    if name.startswith(".") and key not in (".", ".."):
        return True
    if key in ("$recycle.bin", "system volume information"):
        return True
    return False


def _skip_file(name: str, size: int, settings: Settings) -> bool:
    if size < int(settings.data["min_size_mb"]) * 1024 * 1024:
        return True
    for pattern in settings.data.get("skip_patterns", []):
        try:
            if re.search(pattern, name):
                return True
        except re.error:
            continue
    return False


def collect_files(
    root: str, settings: Settings,
    on_discovered: Callable[[int], None] | None = None,
    pause_event=None, cancel_event=None,
    live_settings: Settings | None = None,
) -> tuple[list[FileEntry], bool]:
    """Walk *root* without following symlinks. Returns (files, truncated).

    ``live_settings`` 让 min_size 等过滤条件即时生效（逐文件读取）。
    """
    live = live_settings or settings
    extensions = {str(ext).lower() for ext in settings.data["extensions"]}
    files: list[FileEntry] = []
    truncated = False
    stack = [root]
    # 扫描不再在单段大小（max_scan_files）处截断：全量枚举，组完成即时交付；
    # 仅在绝对上限处停止并标记 truncated。
    max_files = HARD_SCAN_MAX_FILES
    while stack:
        _wait_if_paused(pause_event, cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise JobCancelled()
        current = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            _wait_if_paused(pause_event, cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled()
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not _skip_dir(entry.name, settings):
                        stack.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                _, ext = os.path.splitext(entry.name)
                if ext.lower() not in extensions:
                    continue
                stat = entry.stat(follow_symlinks=False)
                if _skip_file(entry.name, stat.st_size, live):
                    continue
                files.append(
                    FileEntry(
                        path=entry.path,
                        name=entry.name,
                        size=stat.st_size,
                        mtime=stat.st_mtime,
                    )
                )
                if on_discovered is not None and len(files) % 10 == 1:
                    on_discovered(len(files))
                if len(files) >= max_files:
                    truncated = True
                    return files, truncated
            except OSError:
                continue
    files.sort(key=lambda f: f.path.casefold())
    return files, truncated


def _proposed_folder(
    settings: Settings, parsed: ParsedRelease, media: dict | None, match,
    source_path: str, target_root: str | None, version_label: str = "",
) -> str:
    if match is None or not target_root:
        return ""
    try:
        from .renamer import _organize_target_dir
        # TMDB is authoritative for movie vs TV.  A filename without SxxEyy can
        # parse as a movie, but the match (e.g. a variety show) is still TV and
        # must use the TV category rules.
        media_type = _get(match, "media_type") or parsed.media_type
        context = build_context(
            parsed, media, match,
            include_tmdb_tag=bool(settings.data["include_tmdb_tag"]),
            allow_release_tags=bool(settings.data.get("allow_release_tags")),
            media_type=media_type,
        )
        context["season_version"] = version_label
        target_dir, _, error = _organize_target_dir(
            source_path, settings, context, media_type, target_root,
        )
        return "" if error else target_dir
    except Exception:
        log.exception("failed to render organize target for %s", parsed.raw_name)
        return ""


def _apply_version_folders(items: list, settings: Settings, target_root: str | None) -> None:
    """Preview pass: split multi-version seasons into per-version folders so
    the shown 新目录 matches what build_plan will actually create."""
    if not target_root:
        return
    groups: dict = {}
    for item in items:
        match = item.match
        release = item.release
        if match is None or release is None:
            continue
        if (_get(match, "media_type") or release.media_type) != "tv":
            continue
        if release.season is None:
            continue
        show = _get(match, "tmdb_id") or release.title or posixpath.dirname(item.path)
        groups.setdefault((show, release.season), {}).setdefault(
            version_signature(release), []).append(item)
    for sigs in groups.values():
        if len(sigs) <= 1:
            continue
        seen: dict = {}
        for members in sigs.values():
            base = version_label(members[0].release) or "版本"
            count = seen.get(base, 0)
            seen[base] = count + 1
            label = base if count == 0 else f"{base}-{count + 1}"
            for item in members:
                item.proposed_folder = _proposed_folder(
                    settings, item.release, item.media, item.match,
                    item.path, target_root, version_label=label,
                )


def _scan_log_line(parsed, media, match, error: str = "") -> str:
    tmdb = {"status": "matched" if match else "not_matched"}
    if match:
        tmdb.update({
            "id": _get(match, "tmdb_id"), "title": _get(match, "title"),
            "original_title": _get(match, "original_title"),
            "year": _get(match, "year"), "score": _get(match, "score"),
            "type": _get(match, "media_type"),
            "genres": _get(match, "genres") or [],
            "platforms": _get(match, "platforms") or [],
        })
    probe = {"ok": bool(media)}
    if media:
        video = _get(media, "video") or {}
        hdr = _get(video, "hdr") or {}
        audios = _get(media, "audios") or []
        best_idx = _get(media, "best_audio_index", default=-1)
        best = audios[best_idx] if isinstance(best_idx, int) and 0 <= best_idx < len(audios) else (audios[0] if audios else {})
        probe.update({
            "container": _get(media, "container"),
            "duration": _get(media, "duration"),
            "size": _get(media, "size"),
            "video": {
                "codec": _get(video, "codec"), "codec_short": _get(video, "codec_short"),
                "resolution": _get(video, "resolution"),
                "width": _get(video, "width"), "height": _get(video, "height"),
                "fps": _get(video, "fps_text") or _get(video, "fps"),
                "bit_depth": _get(video, "bit_depth"),
                "hdr": _get(hdr, "display") or _get(hdr, "label"),
                "dv": _get(_get(hdr, "dolby_vision"), "profile"),
            },
            "audio": {
                "codec": _get(best, "codec_display") or _get(best, "codec"),
                "channels": _get(best, "channel_layout"),
                "language": _get(best, "language"),
                "label": _get(best, "label"),
                "atmos": _get(best, "atmos"),
            },
        })
    data = {
        "source": _get(parsed, "source"), "remux": _get(parsed, "remux"),
        "tmdb": tmdb, "media": probe,
    }
    if error:
        data["error"] = error
    return json.dumps(data, ensure_ascii=False)


def _get(value, key, default=None):
    if value is None:
        return default
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _proposed_name(
    settings: Settings, parsed: ParsedRelease, media: dict | None, match,
    mode: str = "inplace",
) -> str:
    # Without a TMDB match there is no trustworthy title/year to rename to.
    # Do not fall back to the filename; show "needs match" instead.
    if match is None:
        return ""
    media_type = _get(match, "media_type") or parsed.media_type
    template = settings.template_for(media_type, "file", mode=mode)
    try:
        context = build_context(
            parsed,
            media,
            match,
            include_tmdb_tag=bool(settings.data["include_tmdb_tag"]),
            allow_release_tags=bool(settings.data.get("allow_release_tags")),
            media_type=media_type,
        )
        if not context.get("title"):
            return ""
        rendered = render_template(template, context)
    except Exception:
        log.exception("failed to render template for %s", parsed.raw_name)
        return ""
    stem = sanitize_component(rendered, 220)
    extension = os.path.splitext(parsed.raw_name)[1]
    return stem + extension


def _group_dir(path: str) -> str:
    parent = posixpath.dirname(path)
    name = posixpath.basename(parent).lower()
    if re.match(r"^(season|s)\s*0?\d+", name):
        return posixpath.dirname(parent)
    return parent


def group_key_for_path(path: str) -> str:
    return _group_dir(path)


def _wait_if_paused(pause_event, cancel_event) -> None:
    while pause_event is not None and not pause_event.is_set():
        if cancel_event is not None and cancel_event.is_set():
            raise JobCancelled()
        time.sleep(0.25)


def _paced_sleep(seconds: float, pause_event=None, cancel_event=None) -> None:
    end = time.time() + max(0.0, seconds)
    while time.time() < end:
        if cancel_event is not None and cancel_event.is_set():
            raise JobCancelled()
        _wait_if_paused(pause_event, cancel_event)
        time.sleep(min(0.25, max(0.0, end - time.time())))


def _live_interval(live: Settings | None, fallback: Settings) -> float:
    source = live or fallback
    try:
        return max(0.0, min(60.0, float(source.data.get("scan_interval", 3.0) or 0)))
    except (TypeError, ValueError):
        return 0.0


try:
    _GLOBAL_PROBE_LIMIT = max(1, int(os.environ.get("MYRENAME_GLOBAL_PROBE_LIMIT", "8")))
except ValueError:
    _GLOBAL_PROBE_LIMIT = 8
_GLOBAL_PROBE_PERMITS = threading.BoundedSemaphore(_GLOBAL_PROBE_LIMIT)


@contextmanager
def _probe_slot():
    _GLOBAL_PROBE_PERMITS.acquire()
    try:
        yield
    finally:
        _GLOBAL_PROBE_PERMITS.release()


def _probe_error_kind(error: Exception | str) -> str:
    text = str(error).lower()
    if any(token in text for token in ("403", "429", "forbidden", "rate limit", "限流", "风控")):
        return "throttled"
    if any(token in text for token in (
        "timeout", "timed out", "超时", "connection", "网络", "reset", "unavailable",
        "deadline", "eof", "502", "503", "504",
    )):
        return "transient"
    return "permanent"


def _probe_workers(settings: Settings) -> int:
    """How many files one library may probe at the same time.

    Only the probe/read phase is parallel. TMDB matching stays in the consumer
    thread for ordering, and rename / move stays serial in
    ``renamer._APPLY_LOCK`` regardless of this value.
    """
    try:
        return max(1, min(8, int(settings.data.get("concurrency", 1) or 1)))
    except (TypeError, ValueError):
        return 1


def _refresh_probe_runner(runner, live: Settings | None) -> None:
    if live is None:
        return
    data = live.data
    try:
        runner.timeout = float(data.get("probe_timeout", runner.timeout))
        runner.ffprobe_timeout = float(data.get("ffprobe_timeout", runner.ffprobe_timeout))
        runner.read_mb = int(data.get("probe_read_mb", runner.read_mb))
        runner.read_mb_remote = int(
            data.get("probe_read_mb_remote", runner.read_mb_remote)
        )
        runner.deep_hdr = str(data.get("deep_hdr", runner.deep_hdr))
        runner.prefer_lang = str(data.get("audio_prefer_lang", runner.prefer_lang))
    except (TypeError, ValueError):
        pass


def scan_root(
    root_path: str,
    settings: Settings,
    probe_runner: ProbeRunner,
    tmdb: TMDBClient,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    cancel_event=None,
    fast: bool = False,
    refresh: bool = False,
    mode: str = "inplace",
    on_item: Callable[[ScanItem], None] | None = None,
    on_group_done: Callable[[list[ScanItem]], None] | None = None,
    target_root: str | None = None,
    on_discovered: Callable[[int], None] | None = None,
    on_stage: Callable[[str, str], None] | None = None,
    live_settings: Settings | None = None,
    pause_event=None,
    on_probe_backoff: Callable[[int, float], None] | None = None,
    on_probe_halt: Callable[[int], None] | None = None,
    on_probe_recovered: Callable[[], None] | None = None,
) -> dict:
    started = time.time()
    progress = progress or (lambda done, total, message: None)
    files, truncated = collect_files(root_path, settings, on_discovered, pause_event, cancel_event, live_settings)
    total = len(files)
    progress(0, total, f"发现 {total} 个视频文件")

    items: list[ScanItem] = []
    stats = {
        "total": total,
        "probed": 0,
        "probe_failed": 0,
        "matched": 0,
        "needs_review": 0,
        "errors": 0,
        "truncated": truncated,
    }

    media_by_index: dict[int, dict | None] = {}
    errors_by_index: dict[int, str] = {}

    use_probe = bool(settings.data["probe_on_scan"]) and not fast
    interval = max(0.0, float(settings.data.get("scan_interval", 1.0) or 0))
    workers = _probe_workers(settings)
    # >1 recognition workers uses the concurrent probe pool; otherwise keep the
    # historical one-file-at-a-time pacing.
    sequential = use_probe and interval > 0 and workers <= 1
    total_steps = total * (2 if use_probe else 1)
    probe_kwargs = {"refresh": True} if refresh else {}

    def local_probe(entry):
        if on_stage is not None:
            on_stage(entry.path, "probing")
        with _probe_slot():
            return probe_runner.probe(entry.path, **probe_kwargs)

    if use_probe and total and not sequential:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="probe") as pool:
            futures = {}
            next_index = 0
            max_inflight = max(1, workers * 2)

            def submit_next() -> None:
                nonlocal next_index
                if next_index < total:
                    future = pool.submit(local_probe, files[next_index])
                    futures[future] = next_index
                    next_index += 1

            for _ in range(min(max_inflight, total)):
                submit_next()
            done = 0
            while futures:
                if cancel_event is not None and cancel_event.is_set():
                    for pending in futures:
                        pending.cancel()
                    raise JobCancelled()
                completed, _ = wait(tuple(futures), return_when=FIRST_COMPLETED)
                for future in completed:
                    index = futures.pop(future)
                    done += 1
                    try:
                        media_by_index[index] = future.result()
                        stats["probed"] += 1
                    except ProbeError as exc:
                        media_by_index[index] = None
                        errors_by_index[index] = str(exc)
                        stats["probe_failed"] += 1
                    except Exception as exc:  # a single broken file must not stop a scan
                        media_by_index[index] = None
                        errors_by_index[index] = f"{type(exc).__name__}: {exc}"
                        stats["probe_failed"] += 1
                    progress(done, total_steps, f"解析媒体信息 {done}/{total}")
                    submit_next()
    else:
        for index in range(total):
            media_by_index[index] = None
        progress(0, total_steps, "按间隔逐个探测" if sequential else "已跳过媒体探测")

    group_keys = [_group_dir(entry.path) for entry in files]
    group_totals = Counter(group_keys)
    group_done: dict[str, int] = {}
    pending_group: list[ScanItem] = []
    for index, entry in enumerate(files):
        if cancel_event is not None and cancel_event.is_set():
            raise JobCancelled()
        _wait_if_paused(pause_event, cancel_event)
        current_interval = _live_interval(live_settings, settings)
        # Concurrent probing already paced the reads; don't throttle the
        # matching pass again.  Files whose probe result is already cached
        # (and fast mode, which reads nothing per file) skip the idle wait —
        # no stream is read for them, so pacing would only burn time without
        # reducing load on the cloud provider.
        cache_hit = False
        if use_probe and not refresh:
            cache_hit = probe_runner.peek_cached(entry.path) is not None
        if current_interval > 0 and index > 0 and (sequential or not use_probe) and not cache_hit:
            time.sleep(current_interval)
        if sequential:
            _refresh_probe_runner(probe_runner, live_settings)
            if on_stage is not None:
                on_stage(entry.path, "probing")
            try:
                with _probe_slot():
                    media_by_index[index] = probe_runner.probe(entry.path, **probe_kwargs)
                stats["probed"] += 1
            except ProbeError as exc:
                media_by_index[index] = None
                errors_by_index[index] = str(exc)
                stats["probe_failed"] += 1
            except Exception as exc:
                media_by_index[index] = None
                errors_by_index[index] = f"{type(exc).__name__}: {exc}"
                stats["probe_failed"] += 1
            progress(index * 2 + 1, total_steps, f"解析媒体信息 {index + 1}/{total}")
        if on_stage is not None:
            on_stage(entry.path, "recognizing")
        parsed = parse_release_name(entry.name)
        media = media_by_index.get(index)
        parsed.web_source = best_web_source(
            parsed.web_source, (media or {}).get("web_source")
        )
        error = errors_by_index.get(index, "")
        group_key = group_keys[index]
        group_done[group_key] = group_done.get(group_key, 0) + 1
        item = ScanItem(
            path=entry.path,
            name=entry.name,
            size=entry.size,
            mtime=entry.mtime,
            release=parsed,
            media=media,
            group_index=group_done[group_key],
            group_total=group_totals.get(group_key, 0),
            error=error,
            error_kind=_probe_error_kind(error) if error else "",
        )

        if tmdb.enabled and parsed.title:
            try:
                match, candidates = tmdb.match(parsed, threshold=float((live_settings or settings).data["tmdb_threshold"]))
                if match is not None:
                    match = tmdb.enrich(match, season=parsed.season, episode=parsed.episode)
                    stats["matched"] += 1
                else:
                    stats["needs_review"] += 1
                    item.match_error = (
                        "TMDB 有候选但置信度不足"
                        if candidates else "TMDB 没有找到匹配"
                    )
                item.match = match
                item.candidates = candidates[:6]
            except TMDBError as exc:
                item.error = (item.error + "；" if item.error else "") + f"TMDB: {exc}"
                item.match_error = f"TMDB 请求失败：{exc}"
                stats["needs_review"] += 1
        elif not tmdb.enabled:
            item.match_error = "未配置 TMDB Token"
            stats["needs_review"] += 1
        else:
            item.match_error = "文件名无法解析出可搜索标题"
            stats["needs_review"] += 1

        item.proposed = _proposed_name(settings, parsed, media, item.match, mode)
        if mode == "organize":
            item.proposed_folder = _proposed_folder(settings, parsed, media, item.match, entry.path, target_root)
        items.append(item)
        if on_item is not None:
            on_item(item)
        progress(
            (index * 2 + 2) if sequential else ((total if use_probe else 0) + index + 1),
            total_steps,
            f"{entry.name} :: {_scan_log_line(parsed, media, item.match, item.error)}",
        )
        pending_group.append(item)
        if on_group_done is not None and (index + 1 == total or group_keys[index + 1] != group_keys[index]):
            try:
                on_group_done(pending_group)
            except Exception:
                log.exception("scan group callback failed")
            pending_group = []

    if mode == "organize":
        _apply_version_folders(items, settings, target_root)
    stats["needs_review"] = sum(
        1 for item in items if item.match is None or item.error
    )
    stats["errors"] = sum(1 for item in items if item.error)
    stats["match_failed"] = sum(1 for item in items if item.match is None)
    stats["elapsed"] = round(time.time() - started, 2)

    return {
        "root": root_path,
        "mode": mode,
        "items": [item.to_dict() for item in items],
        "stats": stats,
        "started_at": started,
        "finished_at": time.time(),
    }


def scan_cd2(
    root_path: str,
    settings: Settings,
    probe_runner: ProbeRunner,
    tmdb: TMDBClient,
    *,
    progress: Callable[[int, int, str], None] | None = None,
    cancel_event=None,
    fast: bool = False,
    refresh: bool = False,
    mode: str = "inplace",
    on_item: Callable[[ScanItem], None] | None = None,
    on_group_done: Callable[[list[ScanItem]], None] | None = None,
    on_stage: Callable[[str, str], None] | None = None,
    target_root: str | None = None,
    on_discovered: Callable[[int], None] | None = None,
    live_settings: Settings | None = None,
    pause_event=None,
    on_probe_backoff: Callable[..., None] | None = None,
    on_probe_halt: Callable[[int], None] | None = None,
    on_probe_recovered: Callable[[], None] | None = None,
) -> dict:
    """Discover CD2 files and probe them concurrently.

    A discovery thread walks the remote tree and feeds a queue; this thread
    consumes each file as soon as it appears, so recognition starts before the
    whole directory has been enumerated.
    """
    started = time.time()
    progress = progress or (lambda done, total, message: None)
    extensions = {str(ext).lower() for ext in settings.data["extensions"]}
    # 发现不再在单段大小处截断（全量流式枚举，组完成即时交付）；
    # 仅在绝对上限处停止并标记 truncated。
    max_files = HARD_SCAN_MAX_FILES
    base = "/" + str(root_path or "/").strip("/")

    file_queue: queue.Queue = queue.Queue()
    stop_marker = object()
    discovery = {"count": 0, "truncated": False, "error": None}
    # 每个组键当前仍在枚举中的目录数：跨季组（Show 根 + Season x）的
    # 根文件先入队时不能触发组完成，否则后续每消费一个 Season 文件
    # 都会重触发一次组回调（批次拆碎、版本标签丢失、done 组被翻回错误态）。
    open_dirs: dict[str, int] = {}
    group_totals: dict[str, int] = {}
    # 尚未触发组完成的组键：_fire_ready_groups 只扫描这个集合。
    # 必须在 discover 线程启动前绑定（线程会立即写入）。
    not_fired: set = set()

    def discover():
        stack = [base]
        open_dirs[_group_dir(base)] = open_dirs.get(_group_dir(base), 0) + 1
        dir_count = 0
        try:
            while stack:
                if cancel_event is not None and cancel_event.is_set():
                    break
                _wait_if_paused(pause_event, cancel_event)
                current = stack.pop()
                if refresh:
                    force_expire_dir_cache(
                        settings.data.get("cd2_url") or "",
                        current,
                        username=settings.data.get("cd2_username", ""),
                        password=settings.data.get("cd2_password", ""),
                        token=settings.data.get("cd2_token", ""),
                    )
                entries = None
                for attempt in range(3):
                    try:
                        entries = list_subfiles(
                            settings.data.get("cd2_url") or "",
                            current,
                            username=settings.data.get("cd2_username", ""),
                            password=settings.data.get("cd2_password", ""),
                            token=settings.data.get("cd2_token", ""),
                        )
                        break
                    except ValueError:
                        entries = []
                        break
                    except Exception as exc:
                        if attempt >= 2:
                            discovery["error"] = exc
                        else:
                            _paced_sleep(2 * (attempt + 1), pause_event, cancel_event)
                if discovery["error"] is not None:
                    break
                if entries is None:
                    break
                dir_count += 1
                if dir_count % 25 == 0:
                    _paced_sleep(1.0, pause_event, cancel_event)
                for entry in sorted(entries, key=lambda item: item["name"].casefold()):
                    _wait_if_paused(pause_event, cancel_event)
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    if entry["is_dir"]:
                        if not _skip_dir(entry["name"], settings):
                            stack.append(entry["path"])
                            open_dirs[_group_dir(entry["path"])] = open_dirs.get(_group_dir(entry["path"]), 0) + 1
                        continue
                    _, ext = os.path.splitext(entry["name"])
                    if ext.lower() not in extensions:
                        continue
                    if _skip_file(entry["name"], int(entry.get("size") or 0), live_settings or settings):
                        continue
                    gkey = _group_dir(entry["path"])
                    if gkey not in group_totals:
                        not_fired.add(gkey)
                    group_totals[gkey] = group_totals.get(gkey, 0) + 1
                    file_queue.put(FileEntry(
                        path=entry["path"], name=entry["name"],
                        size=int(entry.get("size") or 0), mtime=float(entry.get("mtime") or 0),
                    ))
                    discovery["count"] += 1
                    if on_discovered is not None and discovery["count"] % 10 == 1:
                        on_discovered(discovery["count"])
                    live = live_settings or settings
                    try:
                        batch_size = max(1, int(live.data.get("discover_batch_size", 100) or 100))
                        batch_pause = max(0.0, float(live.data.get("discover_batch_pause", 3.0) or 0))
                    except (TypeError, ValueError):
                        batch_size, batch_pause = 100, 3.0
                    if batch_pause > 0 and discovery["count"] % batch_size == 0:
                        _paced_sleep(batch_pause, pause_event, cancel_event)
                    if discovery["count"] >= max_files:
                        discovery["truncated"] = True
                        stack.clear()
                        break
                if discovery["truncated"]:
                    break
                gk = _group_dir(current)
                open_dirs[gk] = max(0, open_dirs.get(gk, 0) - 1)
        finally:
            file_queue.put(stop_marker)

    discovery_thread = threading.Thread(target=discover, name=f"discover-{base}", daemon=True)
    discovery_thread.start()

    items: list[ScanItem] = []
    groups: dict[str, list[ScanItem]] = {}
    group_order: list[str] = []
    # 已触发 on_group_done 的组及触发时的计数：每组探测数达到预计数就立即
    # 回调，不再攒到整个扫描结束（否则数千文件的 CD2 扫描中，早完成的组
    # 会一直卡在「扫描识别中」，不进待处理也不触发整理）。
    group_fired: dict[str, int] = {}
    def _fire_ready_groups():
        """触发所有已满足「文件齐 + 目录闭合」的组。跨季组必须等其全部
        子目录枚举完毕（open_dirs 归零），否则根文件先齐时会提前触发，
        之后每消费一个 Season 文件都重触发一次：批次拆碎、版本标签丢失、
        已 done 的组被翻回错误态。只遍历未触发的组（not_fired），
        避免每消费一个文件全量扫描 group_totals 的 O(N×G) 开销。"""
        if on_group_done is None or not not_fired:
            return
        for key in list(not_fired):
            expected = group_totals.get(key, 0)
            done_count = group_done.get(key, 0)
            if (not expected or done_count < expected
                    or group_fired.get(key) == done_count
                    or open_dirs.get(key, 0) > 0):
                continue
            group = groups.get(key) or []
            if not group:
                continue
            not_fired.discard(key)
            group_fired[key] = done_count
            try:
                on_group_done(group)
            except Exception:
                log.exception("scan group callback failed")

    stats = {
        "total": 0, "probed": 0, "probe_failed": 0, "matched": 0,
        "needs_review": 0, "errors": 0, "match_failed": 0,
        "truncated": False, "elapsed": 0.0,
    }

    def probe_one(entry: FileEntry) -> tuple[dict | None, str, str]:
        """Probe one remote file while matching stays ordered in the consumer."""
        if fast:
            return None, "", ""
        probe_kwargs = {"refresh": True} if refresh else {}
        if not refresh:
            cached = probe_runner.peek_cached(entry.path, entry.size, entry.mtime)
            if cached:
                return cached, "", ""
        try:
            with _probe_slot():
                url = download_url(
                    settings.data.get("cd2_url") or "", entry.path,
                    username=settings.data.get("cd2_username", ""),
                    password=settings.data.get("cd2_password", ""),
                    token=settings.data.get("cd2_token", ""),
                )
                media = probe_runner.probe_remote(
                    entry.path, url, size=entry.size, mtime=entry.mtime, **probe_kwargs,
                    refetch_url=lambda: download_url(
                        settings.data.get("cd2_url") or "", entry.path,
                        username=settings.data.get("cd2_username", ""),
                        password=settings.data.get("cd2_password", ""),
                        token=settings.data.get("cd2_token", ""),
                    ),
                )
            return media, "", ""
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}", _probe_error_kind(exc)

    group_done: dict[str, int] = {}
    # 每库并发探测数即时生效：提交闸门逐次读取 live 设置；线程池按
    # 配置上限（8）创建，实际并发始终由 live 值约束。
    def current_workers() -> int:
        return _probe_workers(live_settings or settings)
    pending: deque = deque()
    submitted = 0
    processed = 0
    stop = False
    probe_streak = 0
    probe_waits = [60.0, 120.0, 300.0, 600.0, 1200.0]

    def next_entry(wait: bool):
        """Get the next discovered file without stalling the consumer."""
        if not wait:
            try:
                return file_queue.get_nowait()
            except queue.Empty:
                return None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled()
            try:
                return file_queue.get(timeout=0.5)
            except queue.Empty:
                continue

    def submit_one(wait: bool = True) -> str:
        nonlocal submitted, stop
        entry = next_entry(wait)
        if entry is None:
            return "empty"
        if entry is stop_marker:
            stop = True
            return "stop"
        _wait_if_paused(pause_event, cancel_event)
        current_interval = _live_interval(live_settings, settings)
        workers = current_workers()
        # Cache hits (and fast mode) never read from the stream, so pacing is
        # pure idle time for them; keep the full interval for real reads to
        # stay gentle on cloud-provider rate limits.
        cache_hit = False
        if not refresh and not fast:
            cache_hit = probe_runner.peek_cached(entry.path, entry.size, entry.mtime) is not None
        submit_interval = current_interval / workers if workers > 1 else current_interval
        if submit_interval > 0 and submitted > 0 and not cache_hit:
            _paced_sleep(submit_interval, pause_event, cancel_event)
        _refresh_probe_runner(probe_runner, live_settings)
        if on_stage is not None:
            on_stage(entry.path, "probing")
        pending.append((entry, executor.submit(probe_one, entry)))
        submitted += 1
        return "submitted"

    executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="probe-cd2")
    try:
        for _ in range(current_workers()):
            if submit_one(wait=False) != "submitted":
                break
        while pending or not stop:
            while not stop and len(pending) < current_workers():
                if submit_one(wait=not pending) != "submitted":
                    break
            if not pending:
                if stop:
                    break
                # 空闲等待期间也可能有组已完成（最后一批文件消费完时
                # 发现线程尚未闭合目录）：补检一次组完成。
                _fire_ready_groups()
                continue
            entry, future = pending.popleft()
            media, error, error_kind = future.result()
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelled()

            if error:
                stats["probe_failed"] += 1
                stats[f"probe_{error_kind}"] = stats.get(f"probe_{error_kind}", 0) + 1
                if error_kind != "permanent":
                    probe_streak += 1
                    waits = probe_waits if error_kind == "throttled" else [5.0, 15.0, 30.0, 60.0, 120.0]
                    delay = waits[min(probe_streak, len(waits)) - 1]
                    if on_probe_backoff is not None:
                        on_probe_backoff(probe_streak, delay, str(error)[:200])
                    _paced_sleep(delay, pause_event, cancel_event)
                    if probe_streak >= len(waits):
                        if on_probe_halt is not None:
                            on_probe_halt(probe_streak)
                        _wait_if_paused(pause_event, cancel_event)
                        probe_streak = 0
            elif not fast:
                stats["probed"] += 1
                if probe_streak and on_probe_recovered is not None:
                    on_probe_recovered()
                probe_streak = 0

            parsed = parse_release_name(entry.name)
            parsed.web_source = best_web_source(
                parsed.web_source, (media or {}).get("web_source")
            )
            group_key = _group_dir(entry.path)
            group_done[group_key] = group_done.get(group_key, 0) + 1
            item = ScanItem(
                path=entry.path, name=entry.name, size=entry.size,
                mtime=entry.mtime, release=parsed, media=media, error=error,
                error_kind=error_kind,
                group_index=group_done[group_key],
                group_total=group_totals.get(group_key, 0),
            )
            if tmdb.enabled and parsed.title:
                if on_stage is not None:
                    on_stage(entry.path, "recognizing")
                try:
                    match, candidates = tmdb.match(parsed, threshold=float((live_settings or settings).data["tmdb_threshold"]))
                    if match is not None:
                        match = tmdb.enrich(match, season=parsed.season, episode=parsed.episode)
                        stats["matched"] += 1
                    else:
                        stats["needs_review"] += 1
                        item.match_error = "TMDB 有候选但置信度不足" if candidates else "TMDB 没有找到匹配"
                    item.match = match
                    item.candidates = candidates[:6]
                except TMDBError as exc:
                    item.error = (item.error + "；" if item.error else "") + f"TMDB: {exc}"
                    item.match_error = f"TMDB 请求失败：{exc}"
                    stats["needs_review"] += 1
            elif not tmdb.enabled:
                item.match_error = "未配置 TMDB Token"
                stats["needs_review"] += 1
            else:
                item.match_error = "文件名无法解析出可搜索标题"
                stats["needs_review"] += 1
            item.proposed = _proposed_name(settings, parsed, media, item.match, mode)
            if mode == "organize":
                item.proposed_folder = _proposed_folder(settings, parsed, media, item.match, entry.path, target_root)
            items.append(item)
            if on_item is not None:
                on_item(item)
            group_key = _group_dir(entry.path)
            if group_key not in groups:
                group_order.append(group_key)
            groups.setdefault(group_key, []).append(item)
            _fire_ready_groups()
            processed += 1
            progress(
                processed,
                max(discovery["count"], processed),
                f"{entry.name} :: {_scan_log_line(parsed, media, item.match, item.error)}",
            )
    finally:
        cancelled = cancel_event is not None and cancel_event.is_set()
        if cancelled:
            executor.shutdown(wait=False, cancel_futures=True)
        else:
            executor.shutdown(wait=True)
        discovery_thread.join(timeout=5)
        complete = (
            not cancelled
            and discovery["error"] is None
            and not discovery["truncated"]
        )
        # complete=False（截断/发现异常）时同样兜底触发已发现的组：
        # 组会经闸门进入 review/incomplete 等「待处理」终态，而不是永久
        # 卡在「扫描识别中」。cancelled 时任务终止，不触发。
        if not cancelled:
            for group_key in group_order:
                group = groups[group_key]
                for group_index, item in enumerate(group, 1):
                    item.group_index = group_index
                    item.group_total = len(group)
                if (on_group_done is not None and group
                        and group_fired.get(group_key) != len(group)):
                    # 未在扫描中途触发过的组（发现数与实际不符/新文件等）
                    # 在此补发；已触发的跳过，避免重复整理。
                    group_fired[group_key] = len(group)
                    try:
                        on_group_done(group)
                    except Exception:
                        log.exception("scan group callback failed")

    if discovery["error"] is not None and not items:
        raise discovery["error"]
    stats["truncated"] = bool(discovery["truncated"])
    stats["total"] = len(items)
    if mode == "organize":
        _apply_version_folders(items, settings, target_root)
    stats["needs_review"] = sum(1 for item in items if item.match is None or item.error)
    stats["errors"] = sum(1 for item in items if item.error)
    stats["match_failed"] = sum(1 for item in items if item.match is None)
    stats["elapsed"] = round(time.time() - started, 2)
    progress(len(items), len(items), f"扫描完成 {len(items)} 个视频文件")
    return {
        "root": base, "mode": mode, "native": "cd2",
        "items": [item.to_dict() for item in items],
        "stats": stats, "started_at": started, "finished_at": time.time(),
    }
