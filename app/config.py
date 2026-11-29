"""Persistent settings stored as a single JSON document."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from copy import deepcopy
from typing import Any

DEFAULT_EXTENSIONS = [
    ".mkv", ".mp4", ".m2ts", ".ts", ".mts", ".avi", ".mov",
    ".wmv", ".flv", ".webm", ".rmvb", ".rm", ".mpg", ".mpeg", ".vob",
]

DEFAULT_SKIP_DIRS = [
    "@eaDir", "#recycle", "#snapshot", ".Trash", "lost+found",
    "BDMV", "CERTIFICATE", "Extras", "Featurettes", "Behind The Scenes",
    "Deleted Scenes", "Interviews", "Trailers", "Samples",
]

DEFAULT_SKIP_PATTERNS = [
    r"(?i)(^|[.\s_-])sample([.\s_-]|$)",
    r"(?i)(^|[.\s_-])trailer([.\s_-]|$)",
    r"(?i)(^|[.\s_-])预告([.\s_-]|$)",
    r"(?i)(^|[.\s_-])花絮([.\s_-]|$)",
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "roots": [],
    "tmdb_token": "",
    "tmdb_language": "zh-CN",
    "tmdb_fallback_language": "zh-SG",
    "tmdb_threshold": 0.55,
    "proxy_url": "",
    "rename_mode": "inplace",
    "movie_template": "{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}",
    "tv_template": "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}",
    "movie_folder_template": "{title} ({year}) {tmdbid_tag_folder}",
    "tv_folder_template": "{title} ({year}) {tmdbid_tag_folder}",
    "organize_movie_template": "{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}",
    "organize_tv_template": "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}",
    "organize_movie_folder_template": "{title} ({year}) {tmdbid_tag_folder}",
    "organize_tv_folder_template": "{title} ({year}) {tmdbid_tag_folder}",
    "organize_season_folder_template": "Season {season}",
    "rename_folders": False,
    "rename_sidecars": False,
    "rename_tv_folders": False,
    "include_tmdb_tag": False,
    "allow_release_tags": False,
    "organize_categories": True,
    "strict_validation": True,
    "probe_on_scan": True,
    "dry_run_default": True,
    "min_size_mb": 30,
    "extensions": list(DEFAULT_EXTENSIONS),
    "skip_dirs": list(DEFAULT_SKIP_DIRS),
    "skip_patterns": list(DEFAULT_SKIP_PATTERNS),
    "concurrency": 1,
    "max_parallel_scans": 5,
    "probe_timeout": 120,
    "ffprobe_timeout": 6.0,
    "scan_interval": 3.0,
    "discover_batch_size": 100,
    "discover_batch_pause": 3.0,
    "probe_read_mb": 128,
    "probe_read_mb_remote": 24,
    "deep_hdr": "always",
    "audio_prefer_lang": "",
    "max_scan_files": 5000,
    "delete_empty_dirs": True,
    "cd2_url": "http://host.docker.internal:19798",
    "cd2_root": "/cloud",
    "cd2_native": True,
    "cd2_username": "",
    "cd2_password": "",
    "cd2_token": "",
    "scan_prefs": {},
    "cd2_watch_dirs": [],
    "cd2_watch_seconds": 60,
    "settings_version": 7,
}

_ALLOWED = set(DEFAULT_SETTINGS)
_TEMPLATE_FIELDS = {
    "movie_template", "tv_template", "movie_folder_template", "tv_folder_template",
    "organize_movie_template", "organize_tv_template",
    "organize_movie_folder_template", "organize_tv_folder_template",
    "organize_season_folder_template",
}


class SettingsError(ValueError):
    pass


class Settings:
    def __init__(self, path: str, data: dict | None = None, *, apply_env: bool = True) -> None:
        self.path = path
        self._lock = threading.RLock()
        self.data = deepcopy(DEFAULT_SETTINGS)
        raw_version = int(DEFAULT_SETTINGS.get("settings_version", 5))
        if data:
            try:
                raw_version = int(data.get("settings_version", 1) or 1)
            except (TypeError, ValueError):
                raw_version = 1
            self.data.update({k: v for k, v in data.items() if k in _ALLOWED})
        self.migrated = False
        if raw_version < 3:
            # Precision-first defaults introduced after the first release.
            self.data["concurrency"] = 1
            self.data["probe_timeout"] = max(600, int(self.data.get("probe_timeout", 600)))
            self.data["probe_read_mb"] = 128
            self.data["deep_hdr"] = "always"
            self.data["settings_version"] = 3
            self.migrated = True
        if raw_version < 4:
            old_defaults = {
                "movie_template": "{title} ({year}) {tmdb_tag_bracket} {resolution} {video_codec_short} {hdr} {audio}",
                "tv_template": "{title} - {season_episode}[ - {episode_title}] - [{resolution} {video_codec_short} {hdr} {audio}]",
                "movie_folder_template": "{title} ({year}) {tmdb_tag_bracket}",
                "tv_folder_template": "{title} ({year}) {tmdb_tag_bracket}",
            }
            for field, old in old_defaults.items():
                if self.data.get(field) == old:
                    self.data[field] = DEFAULT_SETTINGS[field]
            self.data["settings_version"] = 4
            self.migrated = True
        if raw_version < 5:
            if str(self.data.get("cd2_url") or "") in (
                "http://localhost:19798", "http://127.0.0.1:19798",
            ):
                self.data["cd2_url"] = "http://host.docker.internal:19798"
            self.data.setdefault("cd2_root", "/cloud")
            self.data["settings_version"] = 5
            self.migrated = True
        if raw_version < 6:
            # Traffic-friendly defaults for cloud providers (115 risk control):
            # remote probing reads a bounded head instead of the full 128MB,
            # and the mount watcher polls once a minute instead of every 5
            # seconds.
            try:
                remote_mb = int(self.data.get("probe_read_mb_remote", 0) or 0)
            except (TypeError, ValueError):
                remote_mb = 0
            if remote_mb <= 0:
                self.data["probe_read_mb_remote"] = 24
            try:
                watch = float(self.data.get("cd2_watch_seconds", 0) or 0)
            except (TypeError, ValueError):
                watch = 0
            if 0 < watch <= 5:
                self.data["cd2_watch_seconds"] = 60
            self.data["settings_version"] = 6
            self.migrated = True
        if raw_version < 7:
            # 1.1.0 briefly defaulted dynamic HDR decoding to "auto"; restore
            # precision-first "always" (the deep decode pass is the only way to
            # be certain about HDR10+ / HDR Vivid in stubborn muxes).
            if self.data.get("deep_hdr") == "auto":
                self.data["deep_hdr"] = "always"
            self.data["settings_version"] = 7
            self.migrated = True
        if apply_env:
            self._apply_env()
        self._normalize()

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: str) -> Settings:
        data: dict[str, Any] = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    raw = json.load(handle)
                if isinstance(raw, dict):
                    data = raw
            except (OSError, json.JSONDecodeError):
                data = {}
        obj = cls(path, data)
        if not os.path.exists(path) or obj.migrated:
            obj.save()
        return obj

    def save(self) -> None:
        with self._lock:
            folder = os.path.dirname(os.path.abspath(self.path)) or "."
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".settings-", dir=folder)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(self.data, handle, ensure_ascii=False, indent=2)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)

    # ------------------------------------------------------------------
    def _apply_env(self) -> None:
        token = os.environ.get("TMDB_TOKEN", "").strip()
        if token:
            self.data["tmdb_token"] = token
        proxy = (os.environ.get("PROXY_URL") or os.environ.get("TMDB_PROXY") or "").strip()
        if proxy:
            self.data["proxy_url"] = proxy
        roots_env = (os.environ.get("MYRENAME_ROOTS") or os.environ.get("NANRENAME_ROOTS") or "").strip()
        if roots_env:
            try:
                parsed = json.loads(roots_env)
                if isinstance(parsed, list):
                    self.data["roots"] = parsed
            except json.JSONDecodeError:
                roots = []
                for item in roots_env.split(";"):
                    if not item.strip():
                        continue
                    name, _, path = item.partition("=")
                    if path:
                        roots.append({"name": name.strip(), "path": path.strip()})
                if roots:
                    self.data["roots"] = roots
        if os.environ.get("DEEP_HDR"):
            self.data["deep_hdr"] = os.environ["DEEP_HDR"].strip().lower()
        if os.environ.get("AUDIO_PREFER_LANG"):
            self.data["audio_prefer_lang"] = os.environ["AUDIO_PREFER_LANG"].strip().lower()
        if os.environ.get("PREFER_LANG"):
            self.data["audio_prefer_lang"] = os.environ["PREFER_LANG"].strip().lower()
        if os.environ.get("CD2_URL"):
            self.data["cd2_url"] = os.environ["CD2_URL"].strip()
        if os.environ.get("CD2_ROOT"):
            self.data["cd2_root"] = os.environ["CD2_ROOT"].strip()
        if os.environ.get("CD2_USERNAME"):
            self.data["cd2_username"] = os.environ["CD2_USERNAME"].strip()
        if os.environ.get("CD2_PASSWORD"):
            self.data["cd2_password"] = os.environ["CD2_PASSWORD"]
        if os.environ.get("CD2_TOKEN"):
            self.data["cd2_token"] = os.environ["CD2_TOKEN"].strip()
        if os.environ.get("CD2_WATCH_DIRS"):
            self.data["cd2_watch_dirs"] = [
                item.strip() for item in os.environ["CD2_WATCH_DIRS"].split(",") if item.strip()
            ]
        if os.environ.get("CD2_WATCH_SECONDS"):
            self.data["cd2_watch_seconds"] = os.environ["CD2_WATCH_SECONDS"].strip()

    def _normalize(self) -> None:
        cleaned_roots = []
        seen = set()
        for root in self.data.get("roots") or []:
            if isinstance(root, str):
                root = {"name": os.path.basename(root) or "云盘", "path": root}
            if not isinstance(root, dict):
                continue
            path = str(root.get("path", "")).strip()
            name = str(root.get("name", "")).strip() or os.path.basename(path) or "云盘"
            if not path:
                continue
            if not os.path.isabs(path):
                raise SettingsError(f"媒体根目录必须是绝对路径：{path}")
            key = os.path.normpath(path)
            if bool(self.data.get("cd2_native", True)) and key == "/cloud":
                key = "/115open"
            if key in seen:
                continue
            seen.add(key)
            provider = str(root.get("provider") or "cd2").strip().lower()
            if provider not in ("cd2", "115", "123"):
                provider = "cd2"
            cleaned_roots.append({"name": name, "path": key, "provider": provider})
        self.data["roots"] = cleaned_roots

        extensions = []
        for ext in self.data.get("extensions") or []:
            ext = str(ext).strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = "." + ext
            if ext not in extensions:
                extensions.append(ext)
        self.data["extensions"] = extensions or list(DEFAULT_EXTENSIONS)

        for field in _TEMPLATE_FIELDS:
            value = str(self.data.get(field) or "").strip()
            if not value:
                if field == "organize_season_folder_template":
                    self.data[field] = ""
                    continue
                raise SettingsError(f"命名模板不能为空：{field}")
            if field != "organize_season_folder_template" and "{title}" not in value:
                raise SettingsError(f"命名模板必须包含 {{title}}：{field}")
            self.data[field] = value

        if self.data.get("rename_mode") not in ("inplace", "organize"):
            self.data["rename_mode"] = "inplace"
        if self.data["deep_hdr"] not in ("auto", "always", "off"):
            self.data["deep_hdr"] = "always"
        self.data["concurrency"] = max(1, min(8, int(self.data["concurrency"])))
        try:
            self.data["max_parallel_scans"] = max(
                1, min(10, int(self.data.get("max_parallel_scans", 5)))
            )
        except (TypeError, ValueError):
            self.data["max_parallel_scans"] = 5
        self.data["probe_timeout"] = max(30, min(1800, int(self.data["probe_timeout"])))
        self.data["probe_read_mb"] = max(8, min(512, int(self.data.get("probe_read_mb", 128))))
        try:
            remote_mb = int(self.data.get("probe_read_mb_remote", 24))
        except (TypeError, ValueError):
            remote_mb = 24
        self.data["probe_read_mb_remote"] = max(4, min(512, remote_mb))
        self.data["cd2_url"] = str(self.data.get("cd2_url") or "http://host.docker.internal:19798").strip().rstrip("/")
        cd2_root = str(self.data.get("cd2_root") or "/cloud").strip()
        if not os.path.isabs(cd2_root):
            raise SettingsError(f"CD2 本地根目录必须是绝对路径：{cd2_root}")
        self.data["cd2_root"] = os.path.normpath(cd2_root)
        dirs = self.data.get("cd2_watch_dirs") or []
        if isinstance(dirs, str):
            dirs = [item.strip() for item in dirs.replace("\n", ",").split(",")]
        clean_dirs = []
        for item in dirs:
            item = str(item).strip()
            if not item:
                continue
            if not os.path.isabs(item):
                raise SettingsError(f"CD2 监听目录必须是绝对路径：{item}")
            root = self.data["cd2_root"]
            if not (item == root or item.startswith(root.rstrip("/") + "/")) and os.path.isdir(root + item):
                item = root + item
            if item not in clean_dirs:
                clean_dirs.append(item)
        self.data["cd2_watch_dirs"] = clean_dirs
        self.data["cd2_watch_seconds"] = max(2, min(3600, int(self.data.get("cd2_watch_seconds", 5))))
        self.data["min_size_mb"] = max(0, min(1024 * 200, int(self.data["min_size_mb"])))
        self.data["max_scan_files"] = max(1, min(100000, int(self.data["max_scan_files"])))
        self.data["tmdb_threshold"] = max(0.0, min(1.0, float(self.data["tmdb_threshold"])))
        proxy_url = str(self.data.get("proxy_url") or "").strip()
        if proxy_url and not re.match(r"^https?://", proxy_url, re.I):
            raise SettingsError("代理地址必须以 http:// 或 https:// 开头")
        self.data["proxy_url"] = proxy_url
        self.data["rename_folders"] = bool(self.data["rename_folders"])
        self.data["rename_sidecars"] = bool(self.data["rename_sidecars"])
        self.data["rename_tv_folders"] = bool(self.data["rename_tv_folders"])
        self.data["include_tmdb_tag"] = bool(self.data["include_tmdb_tag"])
        self.data["probe_on_scan"] = bool(self.data["probe_on_scan"])
        try:
            self.data["ffprobe_timeout"] = max(1.0, min(600.0, float(self.data.get("ffprobe_timeout", 6.0))))
        except (TypeError, ValueError):
            self.data["ffprobe_timeout"] = 6.0
        try:
            self.data["scan_interval"] = max(0.0, min(60.0, float(self.data.get("scan_interval", 3.0))))
        except (TypeError, ValueError):
            self.data["scan_interval"] = 3.0
        try:
            self.data["discover_batch_size"] = max(10, min(5000, int(self.data.get("discover_batch_size", 100))))
        except (TypeError, ValueError):
            self.data["discover_batch_size"] = 100
        try:
            self.data["discover_batch_pause"] = max(0.0, min(120.0, float(self.data.get("discover_batch_pause", 3.0))))
        except (TypeError, ValueError):
            self.data["discover_batch_pause"] = 3.0
        self.data["dry_run_default"] = bool(self.data["dry_run_default"])
        self.data["delete_empty_dirs"] = bool(self.data["delete_empty_dirs"])
        self.data["tmdb_language"] = str(self.data["tmdb_language"] or "zh-CN")
        self.data["tmdb_fallback_language"] = str(self.data["tmdb_fallback_language"] or "zh-SG")
        movie_candidates = {
            "{title}.{year}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
            "{title}.{year}.{resolution}.{source}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
            "{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
            "{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}",
            "{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}[-{webSource}]",
        }
        tv_candidates = {
            "{title}.{year}.{season_episode}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
            "{title}.{year}.{season_episode}.{resolution}.{source}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
            "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}",
            "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}",
            "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}[-{webSource}]",
        }
        new_movie = "{title}.{year}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}"
        new_tv = "{title}.{year}.{season_episode}.{source}.{resolution}.{video_codec_short}.{hdr}.{bit_depth_tag}.{fps_tag}.{audio}-{webSource}"
        for key in ("movie_template", "organize_movie_template"):
            if self.data.get(key) in movie_candidates:
                self.data[key] = new_movie
        for key in ("tv_template", "organize_tv_template"):
            if self.data.get(key) in tv_candidates:
                self.data[key] = new_tv
        folder_candidates = {
            "{title} ({year}) {tmdbid_tag}",
            "{title} ({year}) {tmdbid_tag} [-{webSource}]",
        }
        for key in ("movie_folder_template", "tv_folder_template", "organize_movie_folder_template", "organize_tv_folder_template"):
            if self.data.get(key) in folder_candidates:
                self.data[key] = "{title} ({year}) {tmdbid_tag_folder}"
        self.data["audio_prefer_lang"] = str(self.data["audio_prefer_lang"] or "").lower()

    # ------------------------------------------------------------------
    def update(self, payload: dict) -> None:
        with self._lock:
            changed: dict[str, Any] = {}
            for key, value in payload.items():
                if key not in _ALLOWED:
                    continue
                if key == "tmdb_token":
                    value = str(value or "").strip()
                    if value in ("********", "**********"):
                        continue
                changed[key] = value
            if not changed:
                return
            candidate = deepcopy(self.data)
            candidate.update(changed)
            checker = Settings(self.path, candidate, apply_env=False)
            self.data = checker.data
            self.save()

    def public(self) -> dict:
        data = deepcopy(self.data)
        token = data.pop("tmdb_token", "")
        data["tmdb_token_set"] = bool(token)
        data["tmdb_token_hint"] = "已配置" if token else ""
        cd2_token = data.pop("cd2_token", "")
        data["cd2_token_set"] = bool(cd2_token)
        data["cd2_username"] = data.get("cd2_username", "")
        data.pop("cd2_password", "")
        data["cd2_password_set"] = bool(self.data.get("cd2_password"))
        return data

    @property
    def tmdb_token(self) -> str:
        return str(self.data.get("tmdb_token") or "")

    def template_for(
        self, media_type: str, kind: str = "file", mode: str | None = None
    ) -> str:
        mode = mode or str(self.data.get("rename_mode") or "inplace")
        if mode == "organize":
            if kind == "folder":
                return self.data[
                    "organize_tv_folder_template" if media_type == "tv"
                    else "organize_movie_folder_template"
                ]
            if kind == "season":
                return self.data["organize_season_folder_template"]
            return self.data[
                "organize_tv_template" if media_type == "tv" else "organize_movie_template"
            ]
        if kind == "folder":
            return self.data["tv_folder_template" if media_type == "tv" else "movie_folder_template"]
        return self.data["tv_template" if media_type == "tv" else "movie_template"]

    def root_paths(self) -> list[str]:
        return [root["path"] for root in self.data["roots"]]

    def find_root(self, path: str) -> dict | None:
        target = os.path.realpath(path)
        for root in self.data["roots"]:
            base = os.path.realpath(root["path"])
            if target == base or target.startswith(base + os.sep):
                return root
        return None

    def is_under_root(self, path: str) -> bool:
        return self.find_root(path) is not None

    def is_under_cd2_root(self, path: str) -> bool:
        root = os.path.realpath(self.data.get("cd2_root") or "/cloud")
        target = os.path.realpath(path)
        try:
            return os.path.commonpath([root, target]) == root
        except ValueError:
            return False
