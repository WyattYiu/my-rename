"""FastAPI application and HTTP API."""

from __future__ import annotations

import base64
import asyncio
import posixpath
import httpx
import copy
import logging
import os
import threading
import time
import secrets
import shutil
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .cd2_monitor import CD2Monitor, test_cd2
from .cd2_grpc import close_all_channels, download_url, find_file, force_expire_dir_cache, list_subfiles
from .config import Settings, SettingsError
from .db import Database
from .jobs import (
    JobManager, VersionedDict, apply_group_override, collect_group_requests,
    group_override,
)
from .naming import parse_release_name
from .websource import best_web_source
from .probe import ProbeError, ProbeRunner
from .probe import ffprobe as ff
from .probe import mediainfo as mi
from .renamer import (
    PlanError, PlanStore, apply_plan, build_plan, build_plan_cd2,
    recover_interrupted_batches, undo_batch,
)
from .jobs import JobCancelled
from .scanner import _wait_if_paused, group_key_for_path, scan_cd2, scan_root
from .template_preview import preview_templates
from .tmdb import TMDBClient, TMDBError

log = logging.getLogger("my-rename")
AUTO_ORGANIZE_MAX_FILES = 200
logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

# Process-wide TMDB poster proxy client (see /api/tmdb/image).  Rebuilt only
# when the proxy setting changes; guarded because the route runs in threads.
_poster_client: httpx.Client | None = None
_poster_client_proxy: str | None = None
_poster_client_lock = threading.Lock()


def _default_data_dir() -> str:
    explicit = os.environ.get("DATA_DIR") or os.environ.get("MYRENAME_DATA") or os.environ.get("NANRENAME_DATA")
    if explicit:
        return explicit
    if os.path.isdir("/data") and os.access("/data", os.W_OK):
        return "/data"
    return os.path.join(os.getcwd(), "data")


def _engine_status() -> dict:
    return {
        "ffprobe": {
            "available": ff.available(),
            "version": ff.ffprobe_version(),
        },
        "mediainfo": {
            "available": mi.available(),
            "version": mi.mediainfo_version(),
        },
    }


def _root_status(root: dict, *, native: bool = False) -> dict:
    path = root["path"]
    local_exists = os.path.isdir(path)
    remote = bool(native) or (not local_exists and str(path).startswith("/"))
    exists = local_exists or remote
    writable = True if remote else (os.access(path, os.W_OK) if local_exists else False)
    free_gb = None
    if local_exists and not remote:
        try:
            free_gb = round(shutil.disk_usage(path).free / (1024 ** 3), 1)
        except OSError:
            free_gb = None
    return {
        "name": root.get("name", ""),
        "path": path,
        "provider": root.get("provider", "cd2"),
        "exists": exists,
        "writable": writable,
        "remote": remote,
        "is_mount": local_exists and os.path.ismount(path),
        "free_gb": free_gb,
    }


def _make_probe(settings: Settings, db: Database) -> ProbeRunner:
    return ProbeRunner(
        timeout=float(settings.data["probe_timeout"]),
        ffprobe_timeout=float(settings.data.get("ffprobe_timeout", 3)),
        deep_hdr=str(settings.data["deep_hdr"]),
        prefer_lang=str(settings.data["audio_prefer_lang"]),
        cache=db,
        read_mb=int(settings.data.get("probe_read_mb", 64)),
        read_mb_remote=int(settings.data.get("probe_read_mb_remote", 24)),
    )


def _make_tmdb(settings: Settings, db: Database) -> TMDBClient:
    return TMDBClient(
        settings.tmdb_token,
        language=settings.data["tmdb_language"],
        fallback_language=settings.data["tmdb_fallback_language"],
        db=db,
        proxy=str(settings.data.get("proxy_url") or ""),
    )


def auto_group_review_reason(group_items: list, overrides: dict[str, dict]) -> str:
    if len(group_items) > AUTO_ORGANIZE_MAX_FILES:
        return f"单组 {len(group_items)} 个文件，超过自动整理上限 {AUTO_ORGANIZE_MAX_FILES}"
    for item in group_items:
        override = overrides.get(item.path) or {}
        if override.get("tmdb_id"):
            continue
        if item.match is None:
            return "存在未匹配文件"
        if not item.match.auto:
            return "存在未经手动确认的低置信度匹配"
    return ""


# ---------------------------------------------------------------------------
# request models
# ---------------------------------------------------------------------------


class ScanRequest(BaseModel):
    root: str
    fast: bool = False
    mode: str = "organize"
    auto_organize: bool = False
    target_root: str | None = None
    refresh: bool = False


class ProbeRequest(BaseModel):
    path: str
    refresh: bool = False


class PlanItemRequest(BaseModel):
    path: str
    mode: str | None = None
    tmdb_id: int | None = None
    media_type: str | None = None
    season: int | None = None
    episode: int | None = None
    title: str | None = None
    year: int | None = None
    episode_title: str | None = None
    websource: str | None = None
    manual: dict | None = None


class ProposeRequest(BaseModel):
    path: str
    media: dict | None = None
    release: dict | None = None
    mode: str = "inplace"
    tmdb_id: int | None = None
    media_type: str = "movie"
    title: str | None = None
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    episode_title: str | None = None
    websource: str | None = None
    manual: dict | None = None


class QueueGroupRequest(BaseModel):
    items: list[PlanItemRequest] = Field(default_factory=list)
    defer: bool = False



class ApplyGroupRequest(BaseModel):
    items: list[PlanItemRequest] = Field(default_factory=list)
    target_root: str | None = None
    progress_id: str | None = None
    # source path -> "skip" | "overwrite" | "rename"（仅对计划中的 conflict 项生效）
    conflict_policies: dict[str, str] | None = None


class PlanRequest(BaseModel):
    items: list[PlanItemRequest] = Field(default_factory=list)
    target_root: str | None = None


class ApplyRequest(BaseModel):
    plan_id: str
    sources: list[str] | None = None
    dry_run: bool = True
    confirm: bool = False
    # source path -> "skip" | "overwrite" | "rename"（仅对计划中的 conflict 项生效）
    conflict_policies: dict[str, str] | None = None


class UndoRequest(BaseModel):
    pass


class RematchRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class TemplatePreviewRequest(BaseModel):
    movie_template: str | None = None
    tv_template: str | None = None
    movie_folder_template: str | None = None
    tv_folder_template: str | None = None
    organize_movie_template: str | None = None
    organize_tv_template: str | None = None
    organize_movie_folder_template: str | None = None
    organize_tv_folder_template: str | None = None
    organize_season_folder_template: str | None = None
    organize_categories: bool | None = None


# ---------------------------------------------------------------------------
# application factory
# ---------------------------------------------------------------------------


def create_app(data_dir: str | None = None) -> FastAPI:
    data_dir = data_dir or _default_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    settings = Settings.load(os.path.join(data_dir, "config.json"))
    db_path = os.path.join(data_dir, "my-rename.db")
    legacy_db = os.path.join(data_dir, "nanrename.db")
    if not os.path.exists(db_path) and os.path.exists(legacy_db):
        shutil.move(legacy_db, db_path)
    db = Database(db_path)
    db.init()
    jobs = JobManager(db, max_workers=10)
    apply_progress: dict[str, dict] = {}
    apply_progress_lock = threading.RLock()
    plans = PlanStore()
    cd2_monitor = CD2Monitor(
        settings.data.get("cd2_watch_dirs", []),
        interval=float(settings.data.get("cd2_watch_seconds", 60)),
    )
    web_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        recovery = await asyncio.to_thread(recover_interrupted_batches, db, settings)
        if recovery["batches"]:
            log.info("interrupted batch recovery: %s", recovery)
        # 先把上次中断的 running 标为 error，再抓取待恢复的 queued 快照，
        # 否则历史遗留的 queued 行会与快照重复恢复、产生幽灵排队行。
        db.mark_stale_jobs()
        queued_requests = [
            (job.get("meta") or {}).get("request")
            for job in db.list_jobs(100)
            if job.get("kind") == "scan" and job.get("status") == "queued"
            and (job.get("meta") or {}).get("waiting")
            and (job.get("meta") or {}).get("request")
        ]
        # 同一媒体库只恢复最新一条快照，避免历史残留行重复启动扫描。
        queued_scans = []
        seen_roots: set[str] = set()
        for request in reversed(queued_requests):
            root = str(request.get("root") or "")
            if root in seen_roots:
                continue
            seen_roots.add(root)
            queued_scans.append(request)
        queued_scans.reverse()
        db.delete_old_data(90)
        db.delete_expired_cache()
        log.info(
            "my-rename %s started: ffprobe=%s mediainfo=%s roots=%s",
            __version__,
            ff.ffprobe_version() or "missing",
            mi.mediainfo_version() or "missing",
            [r["path"] for r in settings.data["roots"]],
        )
        for request in queued_scans:
            try:
                start_scan(ScanRequest(**request))
            except Exception:
                log.exception("failed to restore queued scan: %s", request)
        try:
            yield
        finally:
            await app.state.cd2_monitor.stop()
            await asyncio.to_thread(jobs.shutdown)
            close_all_channels()
            db.close()

    app = FastAPI(title="my-rename", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.jobs = jobs
    app.state.plans = plans
    app.state.cd2_monitor = cd2_monitor

    # ------------------------------------------------------------------
    # UI cache
    # ------------------------------------------------------------------
    @app.middleware("http")
    async def no_cache_ui(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    # ------------------------------------------------------------------
    # auth
    # ------------------------------------------------------------------
    @app.middleware("http")
    async def basic_auth(request: Request, call_next):
        path = request.url.path
        if path in ("/healthz",):
            return await call_next(request)
        password = os.environ.get("WEB_PASSWORD", "")
        if not password:
            return await call_next(request)
        username = os.environ.get("WEB_USERNAME", "admin")
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                decoded = base64.b64decode(header[6:].strip()).decode("utf-8")
                user, _, supplied = decoded.partition(":")
                if secrets.compare_digest(user, username) and secrets.compare_digest(
                    supplied, password
                ):
                    return await call_next(request)
            except (ValueError, UnicodeDecodeError):
                pass
        return JSONResponse(
            {"detail": "需要登录"},
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="my-rename"'},
        )

    # ------------------------------------------------------------------
    # error handlers
    # ------------------------------------------------------------------
    @app.exception_handler(ProbeError)
    async def probe_error_handler(request: Request, exc: ProbeError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(TMDBError)
    async def tmdb_error_handler(request: Request, exc: TMDBError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(PlanError)
    async def plan_error_handler(request: Request, exc: PlanError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(SettingsError)
    async def settings_error_handler(request: Request, exc: SettingsError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    # ------------------------------------------------------------------
    # pages / static
    # ------------------------------------------------------------------
    if os.path.isdir(web_dir):
        app.mount("/assets", StaticFiles(directory=web_dir), name="assets")

    @app.get("/")
    def index():
        file_path = os.path.join(web_dir, "index.html")
        if not os.path.exists(file_path):
            return JSONResponse({"detail": "Web UI 未安装"}, status_code=500)
        return FileResponse(file_path)

    # ------------------------------------------------------------------
    # status / health
    # ------------------------------------------------------------------
    @app.get("/healthz")
    def healthz():
        engines = _engine_status()
        roots = [_root_status(root, native=bool(settings.data.get("cd2_native", True))) for root in settings.data["roots"]]
        ok = engines["ffprobe"]["available"] and engines["mediainfo"]["available"]
        return JSONResponse(
            {
                "ok": ok,
                "version": __version__,
                "engines": engines,
                "roots": roots,
            },
            status_code=200 if ok else 503,
        )

    @app.get("/api/status")
    def api_status():
        engines = _engine_status()
        stats = db.stats()
        return {
            "version": __version__,
            "engines": engines,
            "roots": [_root_status(root, native=bool(settings.data.get("cd2_native", True))) for root in settings.data["roots"]],
            "settings": {
                "tmdb_configured": bool(settings.tmdb_token),
                "cd2_configured": bool(settings.data.get("cd2_url")),
                "tmdb_language": settings.data["tmdb_language"],
                "rename_folders": bool(settings.data["rename_folders"]),
                "rename_sidecars": bool(settings.data["rename_sidecars"]),
                "dry_run_default": bool(settings.data["dry_run_default"]),
                "deep_hdr": settings.data["deep_hdr"],
                "audio_prefer_lang": settings.data["audio_prefer_lang"],
                "scan_prefs": settings.data.get("scan_prefs", {}),
                "max_parallel_scans": int(settings.data.get("max_parallel_scans", 5)),
            },
            "stats": stats,
            "recent_jobs": jobs.list(5),
            "auth_required": bool(os.environ.get("WEB_PASSWORD")),
            "data_dir": data_dir,
        }

    @app.post("/api/templates/preview")
    def templates_preview(payload: TemplatePreviewRequest):
        names = (
            "movie_template", "tv_template",
            "movie_folder_template", "tv_folder_template",
            "organize_movie_template", "organize_tv_template",
            "organize_movie_folder_template", "organize_tv_folder_template",
            "organize_season_folder_template",
        )
        templates = {}
        for name in names:
            value = getattr(payload, name)
            templates[name] = str(value if value is not None else settings.data.get(name, ""))
        return preview_templates(
            templates,
            include_tmdb_tag=bool(settings.data.get("include_tmdb_tag")),
            organize_categories=(
                payload.organize_categories
                if payload.organize_categories is not None
                else bool(settings.data.get("organize_categories", True))
            ),
        )

    # ------------------------------------------------------------------
    # settings
    # ------------------------------------------------------------------
    @app.get("/api/overrides")
    def get_overrides():
        return {"overrides": db.list_overrides()}

    @app.put("/api/overrides")
    def put_overrides(payload: dict):
        values = payload.get("overrides")
        if not isinstance(values, dict) or len(values) > 2000:
            raise HTTPException(status_code=400, detail="匹配规则格式错误或超过 2000 条")
        if any(not isinstance(path, str) or not path.startswith("/") or not isinstance(value, dict)
               for path, value in values.items()):
            raise HTTPException(status_code=400, detail="匹配规则必须包含绝对路径和对象值")
        db.replace_overrides(values)
        return {"ok": True, "count": len(values)}

    @app.get("/api/settings")
    def get_settings():
        return settings.public()

    @app.put("/api/settings")
    def put_settings(payload: dict):
        before_roots = {
            str(root.get("path") or "")
            for root in (settings.data.get("roots") or [])
            if isinstance(root, dict)
        }
        settings.update(payload)
        after_roots = {
            str(root.get("path") or "")
            for root in (settings.data.get("roots") or [])
            if isinstance(root, dict)
        }
        removed = before_roots - after_roots
        if removed:
            prefs = settings.data.get("scan_prefs") or {}
            for root_path in removed:
                if not root_path:
                    continue
                jobs.clear_scan_root(root_path)
                db.delete_probe_cache_prefix(root_path)
                prefs.pop(root_path, None)
            settings.save()
        return {"ok": True, "settings": settings.public()}

    # ------------------------------------------------------------------
    # local CloudDrive2 helper (no bundled CD2)
    # ------------------------------------------------------------------
    @app.get("/api/cd2/status")
    def cd2_status():
        return {
            "url": settings.data.get("cd2_url", ""),
            "token_set": bool(settings.data.get("cd2_token")),
            "username": settings.data.get("cd2_username", ""),
            "password_set": bool(settings.data.get("cd2_password")),
            "root": "/",
            "local_root": settings.data.get("cd2_root", "/cloud"),
            "watch_dirs": settings.data.get("cd2_watch_dirs", []),
            "watch_seconds": settings.data.get("cd2_watch_seconds", 60),
            "monitor": app.state.cd2_monitor.status(),
        }

    @app.post("/api/cd2/test")
    async def cd2_test(payload: dict | None = None):
        payload = payload or {}
        url = str(payload.get("url") or settings.data.get("cd2_url") or "")
        token = str(payload.get("token") or settings.data.get("cd2_token") or "")
        username = str(payload.get("username") or settings.data.get("cd2_username") or "")
        password = str(payload.get("password") or settings.data.get("cd2_password") or "")
        try:
            return await test_cd2(url, token, username, password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def _cd2_local_path(raw: str) -> str:
        raw_root = os.path.abspath(settings.data.get("cd2_root") or "/cloud")
        root = os.path.realpath(raw_root)
        value = (raw or raw_root).strip() or raw_root
        value_abs = os.path.abspath(value)
        inside_raw = value_abs == raw_root or value_abs.startswith(raw_root.rstrip("/") + "/")
        inside_real = value_abs == root or value_abs.startswith(root.rstrip("/") + "/")
        if inside_raw or inside_real:
            candidate = os.path.realpath(value_abs)
        else:
            candidate = os.path.realpath(os.path.join(root, value.lstrip("/")))
        try:
            if os.path.commonpath([root, candidate]) != root:
                raise ValueError("目录不在 CD2 根目录内")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return candidate

    @app.get("/api/cd2/browse")
    async def cd2_browse(path: str = Query("/"), files: bool = Query(False), refresh: bool = Query(False)):
        virtual = "/" + str(path or "/").strip("/")
        if refresh:
            await asyncio.to_thread(
                force_expire_dir_cache,
                settings.data.get("cd2_url") or "",
                virtual,
                username=settings.data.get("cd2_username", ""),
                password=settings.data.get("cd2_password", ""),
                token=settings.data.get("cd2_token", ""),
            )
        try:
            items = await asyncio.to_thread(
                list_subfiles,
                settings.data.get("cd2_url") or "",
                virtual,
                username=settings.data.get("cd2_username", ""),
                password=settings.data.get("cd2_password", ""),
                token=settings.data.get("cd2_token", ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        video_exts = {str(ext).lower() for ext in settings.data.get("extensions", [])}
        result = []
        for item in items:
            if not item["is_dir"]:
                if not files:
                    continue
                if os.path.splitext(item["name"])[1].lower() not in video_exts:
                    continue
            result.append({
                "name": item["name"],
                "path": item["path"],
                "is_dir": item["is_dir"],
                "size": item.get("size", 0),
            })
        result.sort(key=lambda item: (not item["is_dir"], item["name"].casefold()))
        return {
            "root": "/",
            "path": virtual,
            "parent": "" if virtual == "/" else (posixpath.dirname(virtual.rstrip("/")) or "/"),
            "items": result,
        }

    @app.post("/api/cd2/start")
    async def cd2_start():
        # The simplified CD2 assistant always watches from the configured root.
        dirs = [settings.data.get("cd2_root") or "/cloud"]
        missing = [directory for directory in dirs if not os.path.isdir(directory)]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"CD2 本地目录不存在：{missing[0]}；请检查 compose 的 /cloud 挂载",
            )
        await app.state.cd2_monitor.stop()
        monitor = CD2Monitor(
            dirs,
            interval=float(settings.data.get("cd2_watch_seconds", 60)),
        )
        app.state.cd2_monitor = monitor
        await monitor.start()
        return {"ok": True, "monitor": monitor.status()}

    @app.post("/api/cd2/stop")
    async def cd2_stop():
        await app.state.cd2_monitor.stop()
        return {"ok": True, "monitor": app.state.cd2_monitor.status()}

    @app.get("/api/cd2/events")
    def cd2_events(limit: int = Query(100, ge=1, le=500)):
        return {
            "events": app.state.cd2_monitor.recent(limit),
            "monitor": app.state.cd2_monitor.status(),
        }

    @app.post("/api/cache/clear")
    def clear_cache():
        db.clear_all_caches()
        return {"ok": True, "probe_cache": 0}

    @app.get("/api/tmdb/image")
    def tmdb_image(
        path: str = Query(..., min_length=2),
        size: str = Query("w200"),
    ):
        if not path.startswith("/") or ".." in path:
            raise HTTPException(status_code=400, detail="图片路径不合法")
        if size not in ("w45", "w92", "w154", "w185", "w200"):
            raise HTTPException(status_code=400, detail="图片尺寸不合法")
        url = f"https://image.tmdb.org/t/p/{size}{path}"
        global _poster_client, _poster_client_proxy
        try:
            # Reuse a process-wide client: rebuilding TCP+TLS per poster adds
            # seconds of latency through proxies and hammers the thread pool
            # when a page renders dozens of covers at once.
            with _poster_client_lock:
                proxy_url = str(settings.data.get("proxy_url") or "")
                if (
                    _poster_client is None
                    or _poster_client_proxy != proxy_url
                ):
                    old = _poster_client
                    _poster_client = httpx.Client(
                        timeout=20,
                        follow_redirects=True,
                        proxy=proxy_url or None,
                        trust_env=not bool(proxy_url),
                    )
                    _poster_client_proxy = proxy_url
                    if old is not None:
                        try:
                            old.close()
                        except Exception:
                            pass
                client = _poster_client
            response = client.get(url)
            if response.status_code != 200:
                raise HTTPException(status_code=502, detail=f"TMDB 图片返回 {response.status_code}")
            return Response(
                content=response.content,
                media_type=response.headers.get("content-type", "image/jpeg"),
                headers={"Cache-Control": "public, max-age=86400"},
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"TMDB 图片获取失败：{exc}") from exc

    @app.get("/api/tmdb/languages")
    def tmdb_languages():
        fallback = [
            {"code": "zh-CN", "name": "简体中文", "english_name": "Chinese (Simplified)"},
            {"code": "zh-SG", "name": "新加坡中文", "english_name": "Chinese (Singapore)"},
            {"code": "zh-TW", "name": "繁体中文", "english_name": "Chinese (Traditional)"},
            {"code": "en-US", "name": "English", "english_name": "English"},
            {"code": "ja-JP", "name": "日本語", "english_name": "Japanese"},
            {"code": "ko-KR", "name": "한국어", "english_name": "Korean"},
        ]
        if not settings.tmdb_token:
            return fallback
        client = _make_tmdb(settings, db)
        try:
            return client.languages()
        except TMDBError:
            return fallback
        finally:
            client.close()

    @app.post("/api/settings/test-tmdb")
    def test_tmdb(payload: dict | None = None):
        body = payload or {}
        token = body.get("token") or settings.tmdb_token
        if not token:
            raise HTTPException(status_code=400, detail="未配置 TMDB Token")
        proxy = str(body.get("proxy_url", settings.data.get("proxy_url") or "")).strip()
        if proxy and not proxy.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="代理地址必须以 http:// 或 https:// 开头")
        client = TMDBClient(
            token,
            language=settings.data["tmdb_language"],
            fallback_language=settings.data["tmdb_fallback_language"],
            db=db,
            proxy=proxy,
        )
        try:
            return client.test()
        finally:
            client.close()

    # ------------------------------------------------------------------
    # scanning
    # ------------------------------------------------------------------
    def _resolve_root(value: str) -> tuple[str, dict]:
        value = (value or "").strip()
        for root in settings.data["roots"]:
            if value == root.get("name"):
                return root["path"], root
        path = os.path.abspath(value)
        root = settings.find_root(path)
        if root is None:
            raise HTTPException(status_code=400, detail="路径不在媒体库列表内；请先在扫描整理添加目录")
        return path, root

    @app.post("/api/scan")
    def start_scan(payload: ScanRequest):
        limit = int(settings.data.get("max_parallel_scans", 5))
        root_path, _root = _resolve_root(payload.root)
        if payload.auto_organize and payload.mode == "organize" and not (payload.target_root or "").strip():
            raise HTTPException(status_code=400, detail="自动目录整理必须明确选择目标目录")
        # A fresh scan supersedes the previous scan task for this library: drop
        # its stored job/result so an interrupted run cannot linger in history.
        jobs.clear_scan_root(root_path, keep_active=True)
        if payload.refresh:
            # An interrupted run is restarted from scratch: do not retain its
            # probe cache either, so the new pass cannot reuse old results.
            db.delete_probe_cache_prefix(root_path)
        # 原始请求先落快照：后面可能原地修改 payload（fast 强制全量探测），
        # meta.request 必须保留用户原始语义，供重启恢复时还原。
        original_request = payload.model_dump()
        native = bool(settings.data.get("cd2_native", True)) or not os.path.isdir(root_path)
        if payload.auto_organize and payload.fast:
            # 快速模式不做扫描探测，整理闸门/计划会在 build_plan 里对每个
            # 文件串行重新探测（更慢且无并发池/退避保护）。自动整理强制
            # 全量探测，前端提示语音也已说明。
            payload.fast = False
        mode_value = "organize" if payload.mode == "organize" else "inplace"
        scan_prefs = settings.data.setdefault("scan_prefs", {})
        scan_prefs[root_path] = {
            "mode": mode_value,
            "target_root": payload.target_root if mode_value == "organize" else None,
            "auto": bool(payload.auto_organize),
        }
        settings.save()

        # Snapshot the settings so editing templates mid-scan cannot produce a
        # plan with two different naming conventions.
        snapshot = Settings(settings.path, copy.deepcopy(settings.data), apply_env=False)

        partial: list[dict] = []
        partial_by_path: dict[str, dict] = {}
        auto_states = VersionedDict()
        item_states = VersionedDict()
        item_issues = VersionedDict()
        job_holder: dict = {}
        manual_queue: list = []

        def on_discovered(count):
            job = job_holder.get("job")
            if job is not None:
                job.discovered = count

        def on_item(item):
            entry = item.to_dict()
            partial.append(entry)
            partial_by_path[item.path] = entry
            item_states[item.path] = "recognized"
            group_key = group_key_for_path(item.path)
            current = auto_states.get(group_key) or {}
            if current.get("status") not in ("queued", "organizing", "done"):
                auto_states[group_key] = {
                    "status": "probing",
                    "done": item.group_index,
                    "total": item.group_total,
                    "current": item.path,
                }

        def on_stage(path, stage):
            job = job_holder.get("job")
            if job is not None:
                job.scan_stage = stage
                job.current_file = path

        def on_probe_backoff(streak, delay, reason=""):
            job = job_holder.get("job")
            if job is not None:
                suffix = f"：{reason}" if reason else ""
                job.message = f"连续探测异常 {streak} 次，冷却 {int(delay)} 秒{suffix}"
                job.alert = (
                    f"检测到连续探测异常，已冷却 {int(delay)} 秒（第 {streak} 次）{suffix}"
                )

        def on_probe_halt(streak):
            job = job_holder.get("job")
            if job is not None:
                job.paused = True
                job.pause_event.clear()
                job.message = "连续探测异常，任务已自动暂停"
                job.alert = f"连续 {streak} 次探测异常，任务已自动暂停；请检查 115/CD2 后点“继续”"

        def on_probe_recovered():
            job = job_holder.get("job")
            if job is not None:
                job.alert = ""
                job.message = "探测已恢复"

        def run(progress, cancel_event):
            runner = _make_probe(snapshot, db)
            tmdb = _make_tmdb(snapshot, db)
            # 探测环境进任务日志：用户排查"为什么探测失败"时能看到引擎版本
            # 与读取量（例如静态 ffprobe 与 apt 版行为差异）。
            progress(
                0, 0,
                f"探测环境 ffprobe={ff.ffprobe_version()} / mediainfo={mi.mediainfo_version()}"
                f" / 远程单次读取 {int(snapshot.data.get('probe_read_mb_remote', 24))}MB"
                f" / ffprobe超时 {float(snapshot.data.get('ffprobe_timeout', 10)):g}s",
            )
            # 等 endpoint 把 job 挂到 job_holder（毫秒级），把已整理集合
            # 挂到 Job 上，供手动整理路径同步写入。
            job0 = job_holder.get("job")
            for _ in range(200):
                if job0 is not None:
                    break
                time.sleep(0.01)
                job0 = job_holder.get("job")
            processed_paths = job0.processed_paths if job0 is not None else set()
            # 改名成功后按源路径记录新文件名/解析结果，供扫描收尾时刷新
            # result.items——否则已整理条目仍带旧 release/proposed，手动补全
            # 的片源（如 WEB-DL）徽标在刷新/重扫后会丢失。
            renamed_info: dict[str, dict] = {}
            auto_stats = {"groups": 0, "ok": 0, "skipped": 0, "failed": 0, "renamed": 0, "cleaned": 0}
            stats_lock = threading.RLock()
            queue_lock = threading.RLock()
            scan_finished = threading.Event()
            queue_worker = None
            group_lock = threading.RLock()
            # key -> {path: override}。多版本（同季集不同 release）时手动补全
            # 只作用于提交的那批版本文件，不能整目录套用，否则会覆盖另一版本。
            group_overrides: dict[str, dict] = {}
            group_items_store: dict[str, list] = {}
            done_groups: set[str] = set()
            # 正在执行整理计划的组（引用计数）：on_group_done 看到占用时
            # 在同一把锁内完成「检查 + 排回队列」，消灭检查与登记之间的窗口。
            in_flight_groups: dict[str, int] = {}

            def group_requests(group_items, override=None):
                # All files participate (even unmatched ones): a group only
                # organizes when every file is recognized and field-complete.
                return collect_group_requests(group_items, override, mode)

            def record_renamed(source, target):
                # 用新文件名重解析 release（保留平台检测），并同步刷新已下发的
                # partial 条目。path 保持不变，避免 item_states/override 键失配。
                new_name = posixpath.basename(target)
                entry = partial_by_path.get(source)
                old_release = (entry or {}).get("release")
                parsed = parse_release_name(new_name)
                parsed.web_source = best_web_source(
                    parsed.web_source, (old_release or {}).get("web_source")
                )
                rel_dict = parsed.to_dict()
                renamed_info[source] = {
                    "name": new_name, "release": rel_dict, "proposed": new_name,
                }
                if entry is not None:
                    entry["name"] = new_name
                    entry["release"] = rel_dict
                    entry["proposed"] = new_name

            def process_requests(requests, total, group_key, worker_runner, worker_tmdb, stats_lock, *, partial=False):
                """partial=True: 手动队列只提交了组内部分文件——只更新这些
                文件的状态，不覆写整组（整组的判定留给 on_group_done）。"""
                # 登记执行中：on_group_done（扫描线程）据此避开并发整理。
                # group_lock 是 RLock，同线程重入安全。
                with group_lock:
                    in_flight_groups[group_key] = in_flight_groups.get(group_key, 0) + 1
                try:
                    return _process_requests_inner(requests, total, group_key, worker_runner, worker_tmdb, stats_lock, partial=partial)
                finally:
                    with group_lock:
                        in_flight_groups[group_key] = in_flight_groups.get(group_key, 0) - 1
                        if in_flight_groups.get(group_key, 0) <= 0:
                            in_flight_groups.pop(group_key, None)

            def _process_requests_inner(requests, total, group_key, worker_runner, worker_tmdb, stats_lock, *, partial=False):
                job = job_holder.get("job")
                if job is not None and job.status in ("queued", "running"):
                    job.scan_stage = "organizing"
                with stats_lock:
                    if not partial:
                        auto_states[group_key] = {
                            "status": "organizing",
                            "done": 0,
                            "total": total,
                            "current": "",
                        }
                    for request in requests:
                        item_states[request["path"]] = "organizing"
                try:
                    plan_data = (
                        build_plan_cd2(requests, snapshot, db, worker_runner, worker_tmdb, target_root=payload.target_root)
                        if native else
                        build_plan(requests, snapshot, db, worker_runner, worker_tmdb, target_root=payload.target_root)
                    )
                except Exception as exc:
                    # build_plan 不在 apply_plan 的保护内：CD2 网络抖动/
                    # 认证异常若逃逸，会杀死队列 worker，剩余条目永久卡
                    # queued。归组为 error，worker 继续消费后续条目。
                    with stats_lock:
                        auto_stats["failed"] += 1
                        # partial（done 组的迟到文件）不覆写组级状态：
                        # 绝不把已 done 的组翻回 error。
                        if not partial:
                            auto_states[group_key] = {"status": "error", "total": total}
                        for request in requests:
                            item_states[request["path"]] = "error"
                    log.exception("auto group plan failed: %s", group_key)
                    job = job_holder.get("job")
                    if job is not None:
                        job.alert = f"整理计划生成失败（{posixpath.basename(group_key) or group_key}）：{exc}；请稍后重新整理该组"
                    return
                summary = plan_data.get("summary", {})
                if int(summary.get("files", 0)) < total:
                    with stats_lock:
                        # 源文件"缺失"若是因为已被手动整理移走（在 processed_paths
                        # 里），整组应判 done 而非 incomplete——否则并发时序下
                        # 组会永久卡在待补全（源已不在，闸门永远过不了）。
                        op_sources = {op.get("source") for op in plan_data.get("ops", [])}
                        missing = [r["path"] for r in requests if r["path"] not in op_sources]
                        if missing and all(p in processed_paths for p in missing):
                            auto_stats["ok"] += 1
                            auto_states[group_key] = {"status": "done", "total": total}
                            for request in requests:
                                item_states[request["path"]] = "done"
                            return
                        auto_stats["skipped"] += 1
                        # partial（done 组的迟到文件）不覆写组级状态。
                        if not partial:
                            auto_states[group_key] = {"status": "incomplete", "total": total}
                        # P1#6: 标记出具体是哪些文件缺字段/无法定位，
                        # 让 UI 能在待处理页签里逐文件引导补全/重探。
                        warnings = plan_data.get("warnings") or []
                        for request in requests:
                            item_states[request["path"]] = "incomplete"
                            if request["path"] in op_sources:
                                continue
                            basename = posixpath.basename(request["path"])
                            reasons = [w for w in warnings if basename and basename in w]
                            if reasons:
                                item_issues[request["path"]] = "；".join(reasons[:2])
                    return
                ok_ops = [op for op in plan_data.get("ops", []) if op.get("status") == "ok"]
                if not ok_ops:
                    with stats_lock:
                        if int(summary.get("conflict", 0)) > 0:
                            # 专属状态：目标重名冲突不是系统故障，用户可在
                            # 预览弹窗里选择覆盖/保留策略后重新执行。
                            # partial（done 组的迟到文件）不覆写组级状态。
                            if not partial:
                                auto_states[group_key] = {"status": "conflict", "total": total}
                            for request in requests:
                                item_states[request["path"]] = "conflict"
                        elif int(summary.get("same", 0)) >= total:
                            auto_stats["ok"] += 1
                            auto_states[group_key] = {"status": "done", "total": total}
                            for request in requests:
                                item_states[request["path"]] = "done"
                        else:
                            auto_stats["skipped"] += 1
                            auto_states[group_key] = {"status": "skipped", "total": total}
                            for request in requests:
                                item_states[request["path"]] = "skipped"
                    return
                def on_apply_progress(done, total_ops, current):
                    job = job_holder.get("job")
                    # 批次内暂停/取消：apply_plan 在每个文件操作前回调本函数，
                    # 在此等待暂停信号、抛出取消异常，批次中断由操作日志
                    # （崩溃恢复机制）在重启时对账。
                    _wait_if_paused(
                        job.pause_event if job is not None else None,
                        cancel_event,
                    )
                    if job is not None and job.status in ("queued", "running"):
                        if current:
                            job.current_file = current
                    with stats_lock:
                        auto_states[group_key] = {
                            "status": "organizing",
                            "done": min(done, total) if total else done,
                            "total": total,
                            "current": current or "",
                        }
                        if current:
                            item_states[current] = "organizing"

                try:
                    result = apply_plan(
                        plan_data, db, sources=[op["source"] for op in ok_ops],
                        dry_run=False, confirm=True, settings=snapshot,
                        progress=on_apply_progress,
                    )
                except JobCancelled:
                    # 取消：已完成的操作保留（重启时由崩溃恢复对账），
                    # 未执行的回到可重试状态，组不再卡 organizing/error。
                    with stats_lock:
                        for request in requests:
                            if item_states.get(request["path"]) in ("organizing", "queued"):
                                item_states[request["path"]] = "recognized"
                        prior = auto_states.get(group_key) or {}
                        auto_states[group_key] = {
                            "status": "recognized",
                            "total": prior.get("total") or total,
                        }
                    log.warning("auto group apply cancelled: %s", group_key)
                    return
                except Exception:
                    with stats_lock:
                        auto_stats["failed"] += 1
                        # partial（done 组的迟到文件）不覆写组级状态。
                        if not partial:
                            auto_states[group_key] = {"status": "error", "total": total}
                        for request in requests:
                            item_states[request["path"]] = "error"
                    log.exception("auto group apply failed")
                    return
                with stats_lock:
                    renamed_paths = {
                        entry.get("source") for entry in result.get("results") or []
                        if entry.get("result") == "renamed" and entry.get("source")
                    }
                    processed_paths.update(renamed_paths)
                    auto_stats["ok"] += 1
                    auto_stats["renamed"] += int(result.get("summary", {}).get("renamed", 0))
                    auto_stats["cleaned"] += len(result.get("cleaned_dirs") or [])
                    if partial:
                        for request in requests:
                            if request["path"] in renamed_paths:
                                item_states[request["path"]] = "done"
                        # 组级状态按事实回落，绝不删除键：删除会让前端本地
                        # 残留的 organizing/queued 条目在扫描终态后无人对账，
                        # 徽标永久卡在「整理中」。全部已整理→done；否则回到
                        # 非活跃状态，等 on_group_done 做整组判定。
                        stored = group_items_store.get(group_key) or []
                        if stored and all(getattr(i, "path", "") in processed_paths for i in stored):
                            auto_states[group_key] = {"status": "done", "total": len(stored)}
                        else:
                            prior = auto_states.get(group_key) or {}
                            prior_status = prior.get("status")
                            auto_states[group_key] = {
                                "status": prior_status if prior_status not in ("queued", "organizing", "probing", None) else "recognized",
                                "total": prior.get("total") or len(stored) or total,
                            }
                    else:
                        auto_states[group_key] = {"status": "done", "total": total}
                        for request in requests:
                            item_states[request["path"]] = "done"
                for entry in result.get("results") or []:
                    if entry.get("result") == "renamed" and entry.get("source") and entry.get("target"):
                        record_renamed(entry["source"], entry["target"])

            def on_item_inner(item):
                on_item(item)

            def run_queue_worker():
                worker_runner = _make_probe(snapshot, db)
                worker_tmdb = _make_tmdb(snapshot, db)
                try:
                    while True:
                        # 暂停时手动整理队列同样暂停（避免暂停期间继续消耗 CD2）。
                        job = job_holder.get("job")
                        pause_event = job.pause_event if job is not None else None
                        if pause_event is not None:
                            while not pause_event.is_set():
                                if cancel_event.is_set():
                                    break
                                time.sleep(0.5)
                        entry = None
                        with queue_lock:
                            if manual_queue:
                                entry = manual_queue.pop(0)
                        if entry is not None:
                            # 取消后不再执行任何队列条目：恢复条目状态，避免
                            # 取消瞬间仍改名/移动文件，或状态永久卡 queued。
                            if cancel_event.is_set():
                                with stats_lock:
                                    for item in entry["items"]:
                                        path = item.get("path") if isinstance(item, dict) else getattr(item, "path", None)
                                        if path and item_states.get(path) in ("queued", "organizing"):
                                            item_states[path] = "recognized"
                                    prior = auto_states.get(entry["key"]) or {}
                                    if prior.get("status") in ("queued", "organizing"):
                                        auto_states[entry["key"]] = {"status": "recognized", "total": prior.get("total") or len(entry["items"])}
                                continue
                            key = entry["key"]
                            override = group_override(entry["items"])
                            # done 判定与 defer 存放必须在同一把 group_lock 内：
                            # 否则 on_group_done 在两步之间完成（pop overrides +
                            # 合并 manual_queue），手动确认会丢失、组被误判 review。
                            with group_lock:
                                done = key in done_groups
                                stored = group_items_store.get(key)
                                if entry.get("defer") and not done:
                                    # Remember the manual fields per submitted path so
                                    # on_group_done applies them only to that version
                                    # subgroup, not every episode of the directory.
                                    per_path = group_overrides.setdefault(key, {})
                                    for item in entry["items"]:
                                        path = item.get("path") if isinstance(item, dict) else getattr(item, "path", None)
                                        if path:
                                            # 身份字段整批共享，手动技术字段保留
                                            # 每个文件自己的（多版本不互相覆盖）。
                                            own = dict(override)
                                            own["manual"] = (item.get("manual") or {}) if isinstance(item, dict) else {}
                                            per_path[path] = own
                                    # 仅 defer 且组未闭合的条目在此跳过（等待
                                    # on_group_done 合并整组）；其余条目必须
                                    # 落入下方消费分支，否则永久卡「已确认待整理」。
                                    with stats_lock:
                                        auto_states[key] = {"status": "queued", "total": len(entry["items"])}
                                    continue
                            if done:
                                with stats_lock:
                                    status = (auto_states.get(key) or {}).get("status")
                                if status in ("done", "organizing"):
                                    # 组已处理完毕：这批迟到条目不再整理，
                                    # 也不能把 item_states 永久留在 queued。
                                    with stats_lock:
                                        for item in entry["items"]:
                                            path = item.get("path") if isinstance(item, dict) else getattr(item, "path", None)
                                            if path and item_states.get(path) in ("queued", "organizing"):
                                                item_states[path] = "recognized"
                                    continue
                                items = stored or entry["items"]
                            else:
                                items = entry["items"]
                            manual_by_path = {
                                i["path"]: (i.get("manual") or {})
                                for i in entry["items"] if isinstance(i, dict) and i.get("path")
                            }
                            requests = []
                            for item in items:
                                path = item.get("path") if isinstance(item, dict) else getattr(item, "path", None)
                                own = dict(override)
                                own["manual"] = manual_by_path.get(path, override.get("manual") or {})
                                requests.extend(group_requests([item], own))
                            if not requests:
                                continue
                            try:
                                # partial=False：本分支消费的是完整待整理批次
                                # （迟到已 done 的批次在上面已 continue）。组级
                                # 状态必须由这里流转（organizing→done/incomplete/
                                # error），否则徽标永久卡「已确认待整理」。
                                process_requests(
                                    requests, len(requests), key,
                                    worker_runner, worker_tmdb, stats_lock,
                                    partial=False,
                                )
                            except Exception:
                                # 兑底：任何未预料的异常不允许杀死 worker——
                                # 否则剩余条目永久卡「已确认待整理」。归组为
                                # error，循环继续消费后续条目。
                                log.exception("queue entry failed: %s", key)
                                with stats_lock:
                                    auto_states[key] = {"status": "error", "total": len(requests)}
                                    for request in requests:
                                        item_states[request["path"]] = "error"
                            continue
                        if cancel_event.is_set():
                            break
                        if scan_finished.is_set():
                            with queue_lock:
                                if manual_queue:
                                    continue
                            break
                        time.sleep(0.4)
                finally:
                    worker_tmdb.close()

            def on_group_done(group_items):
                group_key = group_key_for_path(group_items[0].path)
                # 检查占用与排回队列必须在同一把 group_lock 内原子完成：
                # 否则检查后、登记前 worker 抢先开始整理，双 apply 竞态回归。
                with group_lock:
                    done_groups.add(group_key)
                    group_items_store[group_key] = group_items
                    override_map = dict(group_overrides.pop(group_key, None) or {})
                    worker_busy = in_flight_groups.get(group_key, 0) > 0
                    if worker_busy:
                        # 组正在被 worker 整理：不并发 process_requests（会双写
                        # apply、状态互相覆盖），把整组排回队列，worker 完成
                        # 当前批次后按 done 分支续处理。队列满时退化为直接
                        # 整理（与旧行为一致），绝不静默丢弃整组闸门。
                        queued = False
                        with queue_lock:
                            if len(manual_queue) < 50:
                                manual_queue.append({
                                    "key": group_key,
                                    "items": [i.to_dict() if hasattr(i, "to_dict") else i for i in group_items],
                                    "defer": False,
                                })
                                queued = True
                    else:
                        queued = False
                if worker_busy and queued:
                    return
                # 合并尚未被 worker 取走的同目录 defer 条目（多版本时可能有多批）。
                with queue_lock:
                    kept = []
                    for entry in manual_queue:
                        if entry.get("defer") and entry.get("key") == group_key:
                            entry_override = group_override(entry["items"])
                            for item in entry["items"]:
                                path = item.get("path") if isinstance(item, dict) else getattr(item, "path", None)
                                if path:
                                    own = dict(entry_override)
                                    own["manual"] = (item.get("manual") or {}) if isinstance(item, dict) else {}
                                    override_map[path] = own
                        else:
                            kept.append(entry)
                    manual_queue[:] = kept
                # P0#2: 已在此前手动整理成功（并移走）的文件不参与本次
                # 整组闸门——否则它们会被记为"源文件缺失"，整组错误地
                # 变成 incomplete，而实际上它们已经整理完成。
                remaining = [
                    item for item in group_items
                    if getattr(item, "path", "") not in processed_paths
                ]
                if not remaining:
                    # 整组所有文件都已在此前手动整理完成
                    with stats_lock:
                        auto_states[group_key] = {"status": "done", "total": len(group_items)}
                        for item in group_items:
                            item_states[item.path] = "done"
                    return
                with stats_lock:
                    prior_status = (auto_states.get(group_key) or {}).get("status")
                if prior_status in ("done", "skipped"):
                    # 组已整理完成，随后又到达同组新文件（跨季目录闭合
                    # 后迟到）：只整理剩余文件（partial），绝不在闸门里
                    # 把已 done 的组翻回 probe_error/review。
                    requests = []
                    for item in remaining:
                        requests.extend(group_requests([item], override_map.get(item.path)))
                    if requests:
                        process_requests(requests, len(remaining), group_key, runner, tmdb, stats_lock, partial=True)
                    return
                if not payload.auto_organize:
                    auto_states[group_key] = {"status": "recognized", "total": len(group_items)}
                    return
                auto_stats["groups"] += 1
                if any(item.error and item.media is None for item in remaining):
                    auto_stats["failed"] += 1
                    auto_states[group_key] = {"status": "probe_error", "total": len(remaining)}
                    for item in remaining:
                        item_states[item.path] = "probe_error"
                    return
                review_reason = auto_group_review_reason(remaining, override_map)
                if review_reason:
                    auto_stats["skipped"] += 1
                    auto_states[group_key] = {"status": "review", "total": len(remaining)}
                    for item in remaining:
                        item_states[item.path] = "review"
                        item_issues[item.path] = review_reason
                    return
                # 逐文件套用各自版本子组的 override，避免跨版本覆盖。
                requests = []
                for item in remaining:
                    requests.extend(group_requests([item], override_map.get(item.path)))
                if not requests:
                    auto_stats["skipped"] += 1
                    auto_states[group_key] = {"status": "review", "total": len(remaining)}
                    for item in remaining:
                        item_states[item.path] = "review"
                    return
                process_requests(requests, len(remaining), group_key, runner, tmdb, stats_lock)

            try:
                mode = "organize" if payload.mode == "organize" else "inplace"
                if payload.auto_organize:
                    queue_worker = threading.Thread(target=run_queue_worker, name=f"queue-{payload.root}", daemon=True)
                    queue_worker.start()
                if native:
                    result = scan_cd2(
                        root_path, snapshot, runner, tmdb,
                        progress=progress, cancel_event=cancel_event,
                        fast=payload.fast, refresh=payload.refresh, mode=mode, on_item=on_item_inner,
                        on_group_done=on_group_done, target_root=payload.target_root,
                        on_discovered=on_discovered,
                        live_settings=settings,
                        pause_event=(job_holder.get("job").pause_event if job_holder.get("job") else None),
                        on_probe_backoff=on_probe_backoff,
                        on_probe_halt=on_probe_halt,
                        on_probe_recovered=on_probe_recovered,
                        on_stage=on_stage,
                    )
                else:
                    result = scan_root(
                        root_path, snapshot, runner, tmdb,
                        progress=progress, cancel_event=cancel_event,
                        fast=payload.fast, refresh=payload.refresh, mode=mode, on_item=on_item_inner,
                        on_group_done=on_group_done, target_root=payload.target_root,
                        on_discovered=on_discovered,
                        on_stage=on_stage,
                        live_settings=settings,
                        pause_event=(job_holder.get("job").pause_event if job_holder.get("job") else None),
                        on_probe_backoff=on_probe_backoff,
                        on_probe_halt=on_probe_halt,
                        on_probe_recovered=on_probe_recovered,
                    )
                if payload.auto_organize:
                    scan_finished.set()
                    job = job_holder.get("job")
                    if job is not None:
                        with jobs.lock:
                            job.queue_closed = True
                    if queue_worker is not None:
                        queue_worker.join()
                    # Keep auto-organized items in the result so the UI can show
                    # them in the 已整理 tab; mark them read-only.
                    for item in result.get("items", []):
                        # 刷新为新文件名/解析结果：手动补全的片源已写进新名，
                        # 据此重解析 release，徽标在刷新/重扫后依然正确展示。
                        info = renamed_info.get(item.get("path"))
                        if info:
                            item["name"] = info["name"]
                            item["release"] = info["release"]
                            item["proposed"] = info["proposed"]
                        if item.get("path") in processed_paths:
                            item["organized"] = True
                    result["auto"] = auto_stats
                    result["auto_states"] = auto_states
                    result["item_states"] = item_states
                    result["item_issues"] = item_issues
                return result
            finally:
                scan_finished.set()
                job = job_holder.get("job")
                if job is not None:
                    with jobs.lock:
                        job.queue_closed = True
                if queue_worker is not None:
                    queue_worker.join(timeout=300)
                job = job_holder.get("job")
                if job is not None:
                    job.scan_stage = ""
                tmdb.close()

        job = jobs.submit("scan", run, limit=limit, queue=True)
        if job is None:
            raise HTTPException(
                status_code=409,
                detail=f"同时扫描的媒体库已达上限（{limit} 组），请等待完成或调高「并行扫描库数」",
            )
        job_holder["job"] = job
        job.meta = {
            "root": root_path, "root_name": _root.get("name") or root_path,
            "mode": "organize" if payload.mode == "organize" else "inplace",
            "auto": payload.auto_organize, "target_root": payload.target_root,
            "request": original_request,
            "waiting": job.id in jobs.waiting,
        }
        job.partial = partial
        db.set_job_meta(job.id, job.meta)
        job.auto_states = auto_states
        job.item_states = item_states
        job.item_issues = item_issues
        job.manual_queue = manual_queue
        return {"job_id": job.id, "root": root_path}

    @app.get("/api/jobs")
    def list_jobs(limit: int = Query(20, ge=1, le=100)):
        return jobs.list(limit)

    @app.post("/api/jobs/pause-all")
    def pause_all_jobs():
        return {"ok": True, "changed": jobs.pause_all(True)}

    @app.post("/api/jobs/resume-all")
    def resume_all_jobs():
        return {"ok": True, "changed": jobs.pause_all(False)}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在")
        return job

    @app.get("/api/jobs/{job_id}/partial")
    def get_job_partial(
        job_id: str,
        since: int = Query(0, ge=0),
        auto_since: int = Query(0, ge=0),
        item_since: int = Query(0, ge=0),
        issue_since: int = Query(0, ge=0),
    ):
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在")
        with jobs.lock:
            live = jobs.jobs.get(job_id)
            if live:
                auto_states = live.auto_states.changes_since(auto_since)
                item_states = live.item_states.changes_since(item_since)
                item_issues = live.item_issues.changes_since(issue_since)
                state_versions = {
                    "auto": live.auto_states.revision,
                    "item": live.item_states.revision,
                    "issue": live.item_issues.revision,
                }
            else:
                auto_states, item_states, item_issues = {}, {}, {}
                state_versions = {"auto": 0, "item": 0, "issue": 0}
        page = jobs.partial_page(job_id, since)
        items, total = page if page is not None else ([], 0)
        return {
            "id": job_id, "status": job["status"],
            "items": items,
            "total": total,
            "auto_states": auto_states,
            "item_states": item_states,
            "item_issues": item_issues,
            "state_versions": state_versions,
            # 服务重启后内存态丢失（partial/auto_states/item_states 为空）：
            # 前端据此提示该库需要重新扫描，而不是静默清空。
            "restart_lost": live is None and job["status"] in ("running", "cancelled"),
            "scan_stage": live.scan_stage if live else "",
        }

    @app.post("/api/jobs/{job_id}/queue")
    def queue_group(job_id: str, payload: QueueGroupRequest):
        if not payload.items:
            raise HTTPException(status_code=400, detail="没有可加入队列的文件")
        with jobs.lock:
            live = jobs.jobs.get(job_id)
            if live is None or live.status not in ("queued", "running"):
                raise HTTPException(status_code=409, detail="扫描任务已结束，无法加入整理队列")
            if live.queue_closed:
                raise HTTPException(status_code=409, detail="扫描已结束，无法加入整理队列")
            if not (live.meta or {}).get("auto"):
                raise HTTPException(status_code=409, detail="仅扫描任务不能加入整理队列")
            if len(live.manual_queue) >= 50:
                raise HTTPException(status_code=409, detail="待整理队列已满")
            # 用扫描引擎同一套组键（Season 子目录合并到剧集根目录）：
            # 否则整剧匹配跨季提交的 defer 条目存在季目录键下，
            # on_group_done（剧集根键）合并不到 override，审核闸门会把
            # 已手动确认的整组误判为低置信度，永久卡在「已确认待整理」。
            group_key = group_key_for_path(payload.items[0].path)
            group_status = (live.auto_states.get(group_key) or {}).get("status")
            # 多版本：同目录允许多批（不同路径）分别入队；仅拒绝正在整理/已整理
            # 的组，或本批路径已在队列/整理中（重复提交）。
            duplicated = [
                item.path for item in payload.items
                if live.item_states.get(item.path) in ("queued", "organizing")
            ]
            if group_status in ("organizing", "done") or duplicated:
                raise HTTPException(status_code=409, detail="该分组已在整理队列或已整理")
            live.manual_queue.append({
                "key": group_key,
                "items": [item.model_dump() for item in payload.items],
                "defer": bool(payload.defer),
            })
            prior_total = (live.auto_states.get(group_key) or {}).get("total", 0) if group_status == "queued" else 0
            live.auto_states[group_key] = {"status": "queued", "total": prior_total + len(payload.items)}
            for item in payload.items:
                live.item_states[item.path] = "queued"
        return {"ok": True, "queued": True, "group": group_key}

    @app.post("/api/groups/apply")
    def apply_group(payload: ApplyGroupRequest):
        if not payload.items:
            raise HTTPException(status_code=400, detail="没有可整理的文件")
        progress_id = payload.progress_id or ""

        def publish(**state) -> None:
            if not progress_id:
                return
            with apply_progress_lock:
                apply_progress[progress_id] = dict(state)
                while len(apply_progress) > 200:
                    apply_progress.pop(next(iter(apply_progress)))

        runner = _make_probe(settings, db)
        tmdb = _make_tmdb(settings, db)
        requests = [item.model_dump() for item in payload.items]
        native = any(not os.path.isfile(item["path"]) for item in requests)
        publish(status="planning", done=0, total=len(requests), current="")
        try:
            plan_data = (
                build_plan_cd2(requests, settings, db, runner, tmdb, target_root=payload.target_root)
                if native else
                build_plan(requests, settings, db, runner, tmdb, target_root=payload.target_root)
            )
        finally:
            tmdb.close()
        summary = plan_data.get("summary", {})
        if int(summary.get("files", 0)) < len(requests):
            publish(status="done", done=0, total=len(requests), current="")
            return {"ok": False, "reason": "incomplete", "warnings": plan_data.get("warnings", [])}
        ok_ops = [
            op for op in plan_data.get("ops", [])
            if op.get("status") == "ok"
            or (
                op.get("status") == "conflict"
                and (payload.conflict_policies or {}).get(op.get("source")) in ("overwrite", "rename")
            )
        ]
        if not ok_ops:
            publish(status="done", done=0, total=len(requests), current="")
            return {"ok": False, "reason": "conflict" if summary.get("conflict") else "skipped", "warnings": plan_data.get("warnings", [])}
        publish(status="organizing", done=0, total=len(ok_ops), current="")

        def on_progress(done, total_ops, current):
            publish(
                status="organizing", done=done, total=total_ops,
                current=current or "",
            )

        try:
            result = apply_plan(
                plan_data, db, sources=[op["source"] for op in ok_ops],
                dry_run=False, confirm=True, settings=settings,
                progress=on_progress,
                conflict_policies=payload.conflict_policies,
            )
        except Exception:
            publish(status="error", done=0, total=len(ok_ops), current="")
            raise
        publish(status="done", done=len(ok_ops), total=len(ok_ops), current="")
        # 手动整理成功的源文件同步进运行中扫描任务的 processed_paths：
        # 否则组完成时这些文件被判「源缺失」，整组永久卡「待补全」。
        renamed_sources = {
            entry.get("source") for entry in result.get("results") or []
            if entry.get("result") == "renamed" and entry.get("source")
        }
        if renamed_sources:
            with jobs.lock:
                lives = list(jobs.jobs.values())
            for live in lives:
                if live.kind != "scan" or live.status not in ("queued", "running"):
                    continue
                meta = live.meta or {}
                if not meta.get("auto") or live.processed_paths is None:
                    continue
                scan_root_path = str(meta.get("root") or "")
                if not scan_root_path:
                    continue
                root_norm = scan_root_path.rstrip("/") or "/"
                hits = [
                    src for src in renamed_sources
                    if src == root_norm or src.startswith(root_norm + "/")
                ]
                if not hits:
                    continue
                for src in hits:
                    live.processed_paths.add(src)
                    live.item_states[src] = "done"
                # 组级状态收敛：组内文件全部已整理时，把 conflict/review/
                # incomplete/probe_error/error 翻成 done——否则组徽标永久
                # 卡在旧状态（group_fired 已置位，收尾 sweep 不会再触发）。
                group_keys = {group_key_for_path(src) for src in hits}
                for gkey in group_keys:
                    prior = live.auto_states.get(gkey) or {}
                    if prior.get("status") not in (
                        "conflict", "review", "incomplete", "probe_error", "error",
                    ):
                        continue
                    total = int(prior.get("total") or 0)
                    done_count = sum(
                        1 for p, st in list(live.item_states.items())
                        if group_key_for_path(p) == gkey and st == "done"
                    )
                    if total and done_count >= total:
                        live.auto_states[gkey] = {"status": "done", "total": total}
        return {"ok": True, "result": result}

    @app.get("/api/apply-progress/{progress_id}")
    def get_apply_progress(progress_id: str):
        with apply_progress_lock:
            state = apply_progress.get(progress_id)
        if state is None:
            raise HTTPException(status_code=404, detail="进度不存在")
        return state

    @app.get("/api/jobs/{job_id}/result")
    def get_job_result(job_id: str):
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在")
        if job["status"] in ("queued", "running"):
            raise HTTPException(status_code=409, detail="任务尚未完成")
        return {**job, "result": jobs.result(job_id)}

    @app.post("/api/jobs/{job_id}/pause")
    def pause_job(job_id: str):
        if not jobs.pause(job_id, True):
            raise HTTPException(status_code=409, detail="任务无法暂停")
        return {"ok": True, "paused": True}

    @app.post("/api/jobs/{job_id}/resume")
    def resume_job(job_id: str):
        if not jobs.pause(job_id, False):
            raise HTTPException(status_code=409, detail="任务无法继续")
        return {"ok": True, "paused": False}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        if not jobs.cancel(job_id):
            raise HTTPException(status_code=409, detail="任务无法取消")
        return {"ok": True}

    # ------------------------------------------------------------------
    # probe / tmdb
    # ------------------------------------------------------------------
    @app.post("/api/probe")
    def probe(payload: ProbeRequest):
        path = os.path.abspath(payload.path)
        if not (settings.is_under_root(path) or settings.is_under_cd2_root(path)):
            raise HTTPException(status_code=400, detail="路径不在媒体库列表内；请先在扫描整理添加目录")
        runner = _make_probe(settings, db)
        if os.path.isfile(path):
            media = runner.probe(path, refresh=payload.refresh)
        else:
            info = find_file(
                settings.data.get("cd2_url") or "", path,
                username=settings.data.get("cd2_username", ""),
                password=settings.data.get("cd2_password", ""),
                token=settings.data.get("cd2_token", ""),
            )
            if not info:
                raise HTTPException(status_code=404, detail="CD2 文件不存在")
            if info["is_dir"]:
                raise HTTPException(status_code=400, detail="该路径是目录；探测针对单个视频文件，目录请用「预览目录最终路径」")
            url = download_url(
                settings.data.get("cd2_url") or "", path,
                username=settings.data.get("cd2_username", ""),
                password=settings.data.get("cd2_password", ""),
                token=settings.data.get("cd2_token", ""),
            )
            media = runner.probe_remote(
                path, url, size=info["size"], mtime=info["mtime"],
                refresh=payload.refresh,
            )
        return {
            "path": path,
            "release": parse_release_name(os.path.basename(path)).to_dict(),
            "media": media,
        }

    @app.post("/api/rematch")
    def rematch(payload: RematchRequest):
        if not payload.paths:
            raise HTTPException(status_code=400, detail="没有需要重新识别的文件")
        if len(payload.paths) > 200:
            raise HTTPException(status_code=400, detail="单次最多重新识别 200 个文件")
        if not settings.tmdb_token:
            raise HTTPException(status_code=400, detail="未配置 TMDB Token")
        client = _make_tmdb(settings, db)
        results = []
        try:
            for raw_path in payload.paths:
                path = os.path.abspath(str(raw_path))
                parsed = parse_release_name(os.path.basename(path))
                if not parsed.title:
                    results.append({
                        "path": path, "match": None, "candidates": [],
                        "match_error": "文件名无法解析出可搜索标题",
                    })
                    continue
                try:
                    match, candidates = client.match(
                        parsed, threshold=float(settings.data["tmdb_threshold"])
                    )
                    if match is not None:
                        match = client.enrich(
                            match, season=parsed.season, episode=parsed.episode
                        )
                        error = ""
                    else:
                        error = (
                            "TMDB 有候选但置信度不足"
                            if candidates else "TMDB 没有找到匹配"
                        )
                    results.append({
                        "path": path,
                        "match": match.to_dict() if match else None,
                        "candidates": [item.to_dict() for item in candidates[:6]],
                        "match_error": error,
                    })
                except TMDBError as exc:
                    results.append({
                        "path": path, "match": None, "candidates": [],
                        "match_error": f"TMDB 请求失败：{exc}",
                    })
        finally:
            client.close()
        return {"results": results, "count": len(results)}

    @app.get("/api/tmdb/lookup")
    def tmdb_lookup(tmdb_id: int = Query(..., ge=1), media_type: str = Query("movie")):
        client = _make_tmdb(settings, db)
        try:
            match = client.lookup(tmdb_id, "tv" if media_type == "tv" else "movie")
            if match is None:
                raise HTTPException(status_code=404, detail="TMDB ID 不存在或没有标题")
            return match.to_dict()
        except TMDBError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            client.close()

    @app.get("/api/tmdb/search")
    def tmdb_search(
        q: str = Query(..., min_length=1),
        type: str = Query("movie"),
        year: int | None = None,
    ):
        client = _make_tmdb(settings, db)
        try:
            matches = client.search_matches(q, "tv" if type == "tv" else "movie", year)
            return [{"tmdb_id": m.tmdb_id, **m.to_dict()} for m in matches[:10]]
        finally:
            client.close()

    # ------------------------------------------------------------------
    # rename plans
    # ------------------------------------------------------------------
    @app.post("/api/propose")
    def propose(payload: ProposeRequest):
        from .naming import build_context, missing_required_fields, render_template, sanitize_component
        match = {
            "tmdb_id": payload.tmdb_id,
            "media_type": payload.media_type,
            "title": payload.title or "",
            "year": payload.year,
            "episode_title": payload.episode_title or "",
        }
        overrides = {
            "title": payload.title,
            "year": payload.year,
            "season": payload.season,
            "episode": payload.episode,
            "episode_title": payload.episode_title,
            "tmdb_id": payload.tmdb_id,
            "media_type": payload.media_type,
            "websource": payload.websource,
        }
        overrides = {k: v for k, v in overrides.items() if v not in (None, "")}
        overrides.update({k: v for k, v in (payload.manual or {}).items() if v not in (None, "")})
        context = build_context(
            payload.release or {}, payload.media or {}, match,
            include_tmdb_tag=bool(settings.data.get("include_tmdb_tag")),
            overrides=overrides, media_type=payload.media_type,
            allow_release_tags=bool(settings.data.get("allow_release_tags")),
        )
        missing = missing_required_fields(context, payload.media_type)
        template = settings.template_for(payload.media_type, "file", mode=payload.mode)
        try:
            rendered = render_template(template, context)
            name = sanitize_component(rendered, 220) + os.path.splitext(payload.path)[1]
        except Exception as exc:
            return {"proposed": "", "missing": missing, "error": str(exc)}
        return {"proposed": name, "missing": missing, "error": ""}

    @app.post("/api/plan")
    def plan(payload: PlanRequest):
        if not payload.items:
            raise HTTPException(status_code=400, detail="没有选择任何文件")
        if len(payload.items) > 500:
            raise HTTPException(status_code=400, detail="单次最多规划 500 个文件")
        runner = _make_probe(settings, db)
        tmdb = _make_tmdb(settings, db)
        requests = [item.model_dump() for item in payload.items]
        native = any(not os.path.isfile(item["path"]) for item in requests)
        try:
            plan_data = (
                build_plan_cd2(requests, settings, db, runner, tmdb, target_root=payload.target_root)
                if native else build_plan(requests, settings, db, runner, tmdb, target_root=payload.target_root)
            )
        finally:
            tmdb.close()
        plans.put(plan_data)
        return plan_data

    @app.post("/api/apply")
    def apply(payload: ApplyRequest):
        plan_data = plans.get(payload.plan_id)
        if plan_data is None:
            raise HTTPException(status_code=404, detail="改名计划已过期，请重新生成")
        if not payload.dry_run and not payload.confirm:
            raise HTTPException(status_code=400, detail="实际执行需要确认")
        return apply_plan(
            plan_data, db,
            sources=payload.sources,
            dry_run=payload.dry_run,
            confirm=payload.confirm,
            settings=settings,
            conflict_policies=payload.conflict_policies,
        )

    # ------------------------------------------------------------------
    # history
    # ------------------------------------------------------------------
    @app.get("/api/history")
    def history(limit: int = Query(30, ge=1, le=100)):
        return db.list_batches(limit)

    @app.get("/api/history/{batch_id}")
    def history_detail(batch_id: str):
        batch = db.get_batch(batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail="批次不存在")
        return batch

    @app.post("/api/history/{batch_id}/undo")
    def history_undo(batch_id: str):
        result = undo_batch(batch_id, db, settings)
        # P0#1: 撤销成功后回写扫描任务的结果状态，否则刷新页面时
        # restoreLastScan 会把已还原的文件重新显示为「已整理」。
        sources = {
            r.get("source") for r in result.get("results") or []
            if r.get("result") == "restored" and r.get("source")
        }
        jobs.mark_sources_undone(sources)
        return result

    return app


app = create_app()
