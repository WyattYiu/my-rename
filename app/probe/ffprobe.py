"""Thin, well-behaved wrappers around ffprobe."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

log = logging.getLogger(__name__)

FFPROBE = os.environ.get("FFPROBE_PATH", "ffprobe")


class ProbeError(RuntimeError):
    """Raised when a probe subprocess fails in a way we cannot recover from."""


@lru_cache(maxsize=1)
def ffprobe_version() -> str:
    try:
        out = subprocess.run(
            [FFPROBE, "-version"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    first = out.splitlines()[0] if out else ""
    # "ffprobe version 7.1.1-tessus ..." -> "7.1.1-tessus"
    parts = first.split()
    if len(parts) >= 3 and parts[0] == "ffprobe":
        return parts[2]
    return first.strip()


def available() -> bool:
    return bool(shutil.which(FFPROBE))


def _run(cmd: list[str], timeout: float) -> str:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "LC_ALL": "C", "LANG": "C"},
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"ffprobe 超时（{timeout:g}s）") from exc
    except OSError as exc:
        raise ProbeError(f"无法执行 ffprobe：{exc}") from exc

    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace").strip()
    if proc.returncode != 0 and not stdout.strip():
        raise ProbeError(stderr[-500:] or f"ffprobe 退出码 {proc.returncode}")
    return stdout


def run(path: str, timeout: float = 60, read_mb: int = 64) -> dict[str, Any]:
    """Return the full ffprobe JSON document for *path*.

    ``read_mb`` raises ffprobe's probe size so tracks / metadata that sit
    behind a long header are not missed.  This is intentionally generous; the
    project prefers accuracy over scan speed.
    """
    cmd = [
        FFPROBE,
        "-v",
        "error",
        "-hide_banner",
        "-analyzeduration",
        "100M",
        "-probesize",
        f"{max(1, int(read_mb))}M",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        path,
    ]
    out = _run(cmd, timeout)
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"ffprobe 输出不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ProbeError("ffprobe 输出为空")
    return data


@dataclass
class DeepHdr:
    hdr_vivid: bool = False
    hdr10_plus: bool = False
    dolby_vision: bool = False
    max_cll: int | None = None
    max_fall: int | None = None
    raw_types: list[str] | None = None

    def any(self) -> bool:
        return self.hdr_vivid or self.hdr10_plus or self.dolby_vision


def deep_hdr_scan(path: str, timeout: float = 120, frames: int = 10) -> DeepHdr:
    """Decode the first video frame and inspect its dynamic HDR side data.

    HDR Vivid / HDR10+ metadata are per-frame SEI payloads.  MediaInfo reads
    them for most containers, but some MKV/TS muxes are only understood by the
    decoder.  One frame is cheap compared to a full analyse and gives us a
    definitive answer for HDR Vivid (CUVA T/UWA 005.1).
    """
    cmd = [
        FFPROBE,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_frames",
        "-read_intervals",
        f"%+#{max(1, int(frames))}",
        "-show_entries",
        "frame=side_data_list",
        "-print_format",
        "json",
        path,
    ]
    try:
        out = _run(cmd, timeout)
        data = json.loads(out)
    except (ProbeError, json.JSONDecodeError) as exc:
        log.debug("deep HDR scan failed for %s: %s", path, exc)
        return DeepHdr()

    types: list[str] = []
    for frame in data.get("frames", []) or []:
        for side in frame.get("side_data_list", []) or []:
            kind = str(side.get("side_data_type", ""))
            if kind:
                types.append(kind)

    joined = " | ".join(types).lower()
    max_cll = None
    max_fall = None
    for frame in data.get("frames", []) or []:
        for side in frame.get("side_data_list", []) or []:
            if "content light" in str(side.get("side_data_type", "")).lower():
                try:
                    max_cll = int(side.get("max_content")) or max_cll
                    max_fall = int(side.get("max_average")) or max_fall
                except (TypeError, ValueError):
                    pass
    return DeepHdr(
        hdr_vivid=("vivid" in joined) or ("cuva" in joined) or ("t/uwa 005" in joined),
        hdr10_plus=("2094-40" in joined) or ("hdr10+" in joined),
        dolby_vision=("dovi" in joined) or ("dolby vision" in joined),
        max_cll=max_cll,
        max_fall=max_fall,
        raw_types=types,
    )


def stream_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Small diagnostic summary used by tests and the UI."""
    fmt = data.get("format", {}) or {}
    return {
        "format": fmt.get("format_name", ""),
        "duration": fmt.get("duration", ""),
        "bit_rate": fmt.get("bit_rate", ""),
        "streams": [
            {
                "index": s.get("index"),
                "type": s.get("codec_type"),
                "codec": s.get("codec_name"),
                "profile": s.get("profile"),
                "width": s.get("width"),
                "height": s.get("height"),
                "channels": s.get("channels"),
                "channel_layout": s.get("channel_layout"),
                "language": (s.get("tags") or {}).get("language"),
            }
            for s in data.get("streams", []) or []
        ],
    }
