"""MediaInfo wrapper (JSON output, raw field names)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from functools import lru_cache
from typing import Any

from .ffprobe import ProbeError

log = logging.getLogger(__name__)

MEDIAINFO = os.environ.get("MEDIAINFO_PATH", "mediainfo")


@lru_cache(maxsize=1)
def mediainfo_version() -> str:
    try:
        out = subprocess.run(
            [MEDIAINFO, "--Version"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    for line in lines:
        if "mediainfolib" in line.lower():
            return line
    for line in lines:
        if line.lower().startswith("mediainfo"):
            return line
    return lines[0] if lines else ""


def available() -> bool:
    return bool(shutil.which(MEDIAINFO))


def run(path: str, timeout: float = 60) -> dict[str, Any]:
    cmd = [
        MEDIAINFO,
        "--Output=JSON",
        "--Language=raw",
        # 0.5 skips the deep stream-stats pass (which can read tens of GB from
        # a 20GB remux over a network mount) while still returning every
        # HDR / Dolby Vision / audio track field used for naming.
        "--ParseSpeed=0.5",
        "--File_TestContinuousFileNames=0",
        "--Details=0",
        path,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "LC_ALL": "C", "LANG": "C"},
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"MediaInfo 超时（{timeout:g}s）") from exc
    except OSError as exc:
        raise ProbeError(f"无法执行 MediaInfo：{exc}") from exc

    stdout = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0 and not stdout.strip():
        stderr = proc.stderr.decode("utf-8", "replace").strip()
        raise ProbeError(stderr[-500:] or f"MediaInfo 退出码 {proc.returncode}")
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"MediaInfo 输出不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ProbeError("MediaInfo 输出为空")
    return data


def tracks(data: dict[str, Any]) -> list[dict[str, Any]]:
    media = data.get("media") or {}
    value = media.get("track") or []
    if isinstance(value, dict):
        return [value]
    return [t for t in value if isinstance(t, dict)]
