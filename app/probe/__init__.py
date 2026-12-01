"""Probe orchestration: run MediaInfo + ffprobe, optionally decode one frame."""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Callable
from . import ffprobe, mediainfo
from .ffprobe import DeepHdr, ProbeError
from .merge import merge_media_info
from .audio_vivid import scan_audio_vivid
from ..websource import detect_web_source, extract_metadata_texts, read_nfo

log = logging.getLogger(__name__)

PROBE_SCHEMA = 11


def is_forbidden_error(exc: Exception | str) -> bool:
    """CD2/115 rejected the stream: expired signed URL or risk control."""
    text = str(exc)
    return "403" in text or "forbidden" in text.lower()


def _ffprobe_with_timeout_retry(run, base_timeout: float):
    """Retry ffprobe on timeout with 1x, 2x and 4x the configured timeout."""
    timeout = max(1.0, float(base_timeout))
    last: Exception | None = None
    for attempt in range(3):
        try:
            return run(timeout)
        except ProbeError as exc:
            last = exc
            if "超时" not in str(exc) or attempt >= 2:
                raise
            timeout *= 2
            log.warning("ffprobe timed out; retrying with %.0fs (attempt %d)", timeout, attempt + 2)
    raise last if last else ProbeError("ffprobe 失败")


class ProbeRunner:
    def __init__(
        self,
        *,
        timeout: float = 60,
        ffprobe_timeout: float | None = None,
        deep_hdr: str = "always",
        prefer_lang: str = "",
        cache: Any = None,
        read_mb: int = 64,
        read_mb_remote: int | None = None,
    ) -> None:
        self.timeout = timeout
        self.ffprobe_timeout = ffprobe_timeout or timeout
        self.deep_hdr = deep_hdr
        self.read_mb = read_mb
        # Remote (CD2 HTTP stream) probing reads over the cloud provider; keep
        # it well below the local read budget to stay gentle on rate limits.
        self.read_mb_remote = max(4, int(read_mb_remote or read_mb))
        self.prefer_lang = prefer_lang
        self.cache = cache
        self.versions = {
            "ffprobe": ffprobe.ffprobe_version(),
            "mediainfo": mediainfo.mediainfo_version(),
            "schema": PROBE_SCHEMA,
        }

    # ------------------------------------------------------------------
    def peek_cached(self, path: str, size: int | None = None, mtime: float | None = None) -> dict | None:
        """Return the cached probe document without touching the network.

        Callers use this to skip download_url / pacing for files whose probe
        result is already cached (no stream will be read).
        """
        if self.cache is None:
            return None
        try:
            if size is None or mtime is None:
                stat = os.stat(path)
                size, mtime = stat.st_size, stat.st_mtime
            return self.cache.get_probe(path, int(size), float(mtime), self.versions)
        except Exception:
            return None

    # ------------------------------------------------------------------
    def probe(self, path: str, *, refresh: bool = False) -> dict:
        """Return a JSON-friendly media info document.

        Raises :class:`ProbeError` only when both engines failed and nothing
        useful could be derived from the file.
        """
        try:
            stat = os.stat(path)
        except OSError as exc:
            raise ProbeError(f"无法读取文件：{exc}") from exc

        if self.cache is not None and not refresh:
            cached = self.cache.get_probe(
                path, stat.st_size, stat.st_mtime, self.versions
            )
            if cached:
                return cached

        ff_data: dict | None = None
        mi_data: dict | None = None
        errors: list[str] = []

        # MediaInfo first: it is usually fastest on a network mount and gives
        # us the HDR metadata before ffprobe has to touch the file.
        try:
            mi_data = mediainfo.run(path, timeout=self.timeout)
        except ProbeError as exc:
            errors.append(f"MediaInfo: {exc}")
            log.warning("MediaInfo failed for %s: %s", path, exc)

        try:
            ff_data = _ffprobe_with_timeout_retry(
                lambda timeout: ffprobe.run(path, timeout=timeout, read_mb=self.read_mb),
                self.ffprobe_timeout,
            )
        except ProbeError as exc:
            errors.append(f"ffprobe: {exc}")
            log.warning("ffprobe failed for %s: %s", path, exc)

        if (not mi_data or not mediainfo.tracks(mi_data)) and not (ff_data and ff_data.get("streams")):
            raise ProbeError("；".join(errors) or "无法解析媒体信息")

        deep: DeepHdr | None = None
        deep_probed = False
        if self._needs_deep(ff_data, mi_data, path):
            deep = _ffprobe_with_timeout_retry(
                lambda timeout: ffprobe.deep_hdr_scan(path, timeout=timeout),
                min(self.ffprobe_timeout, 120),
            )
            deep_probed = True

        warnings = list(errors)
        try:
            audio_signature = scan_audio_vivid(path, read_mb=4)
        except Exception:
            log.exception("Audio Vivid signature scan failed for %s", path)
            audio_signature = None
        info = merge_media_info(
            path,
            ff_data,
            mi_data,
            deep=deep,
            prefer_lang=self.prefer_lang,
            size=stat.st_size,
            mtime=stat.st_mtime,
            engines=self.versions,
            warnings=warnings,
            deep_probed=deep_probed,
            audio_signature=audio_signature,
        )
        try:
            info.web_source = detect_web_source(
                os.path.basename(path),
                nfo_text=read_nfo(path),
                metadata_texts=extract_metadata_texts(ff_data, mi_data),
            )
        except Exception:  # platform detection must never fail a probe
            log.exception("webSource detection failed for %s", path)
        data = info.to_dict()
        data["cached"] = False
        data["probe_schema"] = PROBE_SCHEMA

        if self.cache is not None:
            try:
                self.cache.set_probe(
                    path, stat.st_size, stat.st_mtime, self.versions, data
                )
            except Exception:  # cache must never break a probe
                log.exception("failed to cache probe for %s", path)
        return data

    # ------------------------------------------------------------------
    def _remote_ffprobe(self, path: str, url: str) -> dict:
        return _ffprobe_with_timeout_retry(
            lambda timeout: ffprobe.run(url, timeout=timeout, read_mb=self.read_mb_remote),
            self.ffprobe_timeout,
        )

    def _remote_mediainfo(self, url: str) -> dict | None:
        """MediaInfo over HTTP: reads far less than ffprobe's analyse pass and
        usually succeeds when ffprobe times out or chokes on the stream."""
        try:
            data = mediainfo.run(url, timeout=self.timeout)
        except ProbeError:
            return None
        return data if data and mediainfo.tracks(data) else None

    # ------------------------------------------------------------------
    def probe_remote(
        self,
        path: str,
        url: str,
        *,
        size: int = 0,
        mtime: float = 0.0,
        refresh: bool = False,
        refetch_url: Callable[[], str] | None = None,
    ) -> dict:
        """Probe a CD2 HTTP stream without a local FUSE mount.

        ``refetch_url`` returns a freshly signed download URL: when the cloud
        provider rejects the stream with 403 (expired direct link or risk
        control), the probe retries once with a new URL instead of failing
        the file.
        """
        if self.cache is not None and not refresh:
            cached = self.cache.get_probe(path, int(size), float(mtime), self.versions)
            if cached:
                return cached
        errors: list[str] = []
        ff_data = None
        mi_data = None
        try:
            ff_data = self._remote_ffprobe(path, url)
        except ProbeError as exc:
            if refetch_url is None or not is_forbidden_error(exc):
                # ffprobe 失败不直接判死：MediaInfo 直读 HTTP 兜底，读取量
                # 更小，超时/流异常时经常仍能拿到轨道与 HDR 元数据。
                mi_data = self._remote_mediainfo(url)
                if mi_data is None:
                    raise ProbeError(f"CD2 远程探测失败：{exc}") from exc
                log.warning(
                    "ffprobe failed for %s (%s); MediaInfo HTTP fallback used",
                    path, exc,
                )
                errors.append(f"ffprobe: {exc}")
                errors.append("已用 MediaInfo 直读 HTTP 兜底（缺少 ffprobe 级字段）")
            else:
                log.warning("probe stream rejected (403) for %s; retrying with a fresh URL", path)
                try:
                    url = refetch_url()
                except Exception as fetch_exc:
                    raise ProbeError(
                        f"CD2 远程探测失败：{exc}（重取直链也失败：{fetch_exc}）"
                    ) from fetch_exc
                try:
                    ff_data = self._remote_ffprobe(path, url)
                except ProbeError as exc2:
                    mi_data = self._remote_mediainfo(url)
                    if mi_data is None:
                        raise ProbeError(
                            f"CD2 远程探测失败：{exc2}（已换新直链重试一次仍 403，"
                            "可能是 115 限流或文件无读取权限；稍后会自动退避重试）"
                        ) from exc2
                    errors.append(f"ffprobe: {exc2}")
                    errors.append("已用 MediaInfo 直读 HTTP 兜底（缺少 ffprobe 级字段）")
        deep = None
        deep_probed = False
        # ffprobe 整体失败（走了 MediaInfo 兜底）时跳过深度 HDR 帧扫描：
        # 它同样走 ffprobe 读同一条流，几乎必然再失败，且重试链最长可拖
        # 10+20+40 秒/文件。HDR 信息以 MediaInfo 解析结果为准并在 warnings 注明。
        if ff_data is not None and self._needs_deep(ff_data, None, path):
            try:
                deep = _ffprobe_with_timeout_retry(
                    lambda timeout: ffprobe.deep_hdr_scan(url, timeout=timeout),
                    min(self.ffprobe_timeout, 120),
                )
                deep_probed = True
            except Exception as exc:
                if refetch_url is None or not is_forbidden_error(exc):
                    errors.append(f"深度 HDR：{exc}")
                else:
                    # Deep scan reads the stream a second time; the direct
                    # link can expire between the two reads.
                    try:
                        url = refetch_url()
                        deep = _ffprobe_with_timeout_retry(
                            lambda timeout: ffprobe.deep_hdr_scan(url, timeout=timeout),
                            min(self.ffprobe_timeout, 120),
                        )
                        deep_probed = True
                    except Exception as exc2:
                        errors.append(f"深度 HDR：{exc2}（换新直链重试后仍失败）")
        info = merge_media_info(
            path,
            ff_data,
            mi_data,
            deep=deep,
            prefer_lang=self.prefer_lang,
            size=int(size),
            mtime=float(mtime),
            engines=self.versions,
            warnings=errors,
            deep_probed=deep_probed,
            audio_signature=None,
        )
        try:
            info.web_source = detect_web_source(os.path.basename(path))
        except Exception:
            pass
        data = info.to_dict()
        data["cached"] = False
        data["probe_schema"] = PROBE_SCHEMA
        if self.cache is not None:
            try:
                self.cache.set_probe(path, int(size), float(mtime), self.versions, data)
            except Exception:
                pass
        return data

    # ------------------------------------------------------------------
    def _needs_deep(
        self, ff_data: dict | None, mi_data: dict | None, path: str
    ) -> bool:
        if self.deep_hdr == "off":
            return False
        if self.deep_hdr == "always":
            return True

        text_parts: list[str] = []
        transfer = ""
        if ff_data:
            for stream in ff_data.get("streams") or []:
                if stream.get("codec_type") == "video":
                    transfer = str(stream.get("color_transfer") or "").lower()
                    for side in stream.get("side_data_list") or []:
                        text_parts.append(str(side.get("side_data_type", "")))
                    break
        if mi_data:
            for track in mediainfo.tracks(mi_data):
                if track.get("@type") == "Video":
                    for key, value in track.items():
                        if "hdr" in key.lower() or "mastering" in key.lower():
                            text_parts.append(str(value))
                    transfer = transfer or str(
                        track.get("transfer_characteristics", "")
                    ).lower()
                    break
        haystack = " ".join(text_parts).lower()

        # MediaInfo already found dynamic metadata: no decode needed.
        if any(token in haystack for token in ("vivid", "2094", "dolby vision", "dovi")):
            return False

        filename = os.path.basename(path).lower()
        name_hint = bool(re.search(r"hdr[.\s_-]?vivid|vivid|菁彩|audio[.\s_-]?vivid", filename))
        if name_hint:
            return True

        # HLG is the usual base layer for HDR Vivid in Chinese streaming
        # releases.  Plain HLG is rare enough that one decoded frame is worth
        # the certainty.
        if transfer in ("arib-std-b67", "hlg"):
            return True

        # PQ or HLG without a dynamic metadata record: let the decoder look at
        # one frame.  This is the only reliable way to catch HDR10+ / HDR Vivid
        # in muxes that MediaInfo only labels as "SMPTE ST 2086" / "HLG".
        if transfer in ("smpte2084", "pq", "st2084", "arib-std-b67", "hlg"):
            return True
        return False


def probe_file(path: str, **kwargs) -> dict:
    return ProbeRunner(**kwargs).probe(path)


__all__ = ["DeepHdr", "ProbeError", "ProbeRunner", "probe_file"]
