"""Merge ffprobe + MediaInfo data into a single, opinionated media model.

The merge is intentionally evidence driven:

* ffprobe is the source of truth for stream geometry, frame rate and exact
  channel layouts;
* MediaInfo is the source of truth for HDR/Dolby Vision commercial metadata
  and audio "commercial" names (Atmos, DTS:X, Audio Vivid);
* a one-frame ffprobe decode (``deep_hdr_scan``) is the tie breaker for
  per-frame dynamic metadata such as HDR Vivid / HDR10+.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from ..models import (
    AudioTrack,
    DolbyVision,
    HdrInfo,
    MediaInfo,
    SubtitleTrack,
    VideoTrack,
)
from .ffprobe import DeepHdr
from .audio_vivid import AudioVividSignature

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# small parsing helpers
# ---------------------------------------------------------------------------


def _text(mapping: dict | None, *keys: str) -> str:
    if not mapping:
        return ""
    for key in keys:
        value = mapping.get(key)
        if value is None:
            continue
        value = str(value).strip()
        if value:
            return value
    return ""


def _int(value: Any) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return 0.0


def _ratio(value: Any) -> float:
    """Parse ffprobe rationals such as ``24000/1001``."""
    text = str(value or "").strip()
    if not text or text in ("0/0", "N/A"):
        return 0.0
    if "/" in text:
        num, _, den = text.partition("/")
        try:
            den_f = float(den)
            return float(num) / den_f if den_f else 0.0
        except ValueError:
            return 0.0
    return _float(text)


def _yes(value: Any) -> bool:
    return str(value or "").strip().lower() in ("yes", "true", "1")


def _pretty_fraction(value: Any) -> float:
    return _ratio(value)


# ---------------------------------------------------------------------------
# language / codec normalisation
# ---------------------------------------------------------------------------

_LANG_MAP = {
    "en": "en", "eng": "en", "english": "en",
    "zh": "zh", "zho": "zh", "chi": "zh", "chs": "zh", "cht": "zh",
    "cmn": "zh", "mandarin": "zh", "cantonese": "zh", "yue": "zh",
    "ja": "ja", "jpn": "ja", "jp": "ja",
    "ko": "ko", "kor": "ko",
    "fr": "fr", "fre": "fr", "fra": "fr",
    "de": "de", "ger": "de", "deu": "de",
    "es": "es", "spa": "es",
    "ru": "ru", "rus": "ru",
    "th": "th", "tha": "th",
    "vi": "vi", "vie": "vi",
    "ms": "ms", "may": "ms", "msa": "ms",
    "id": "id", "ind": "id",
    "pt": "pt", "por": "pt",
    "it": "it", "ita": "it",
    "ar": "ar", "ara": "ar",
    "hi": "hi", "hin": "hi",
}

_LANG_LABEL = {
    "en": "英语", "zh": "中文", "ja": "日语", "ko": "韩语",
    "fr": "法语", "de": "德语", "es": "西班牙语", "ru": "俄语",
    "th": "泰语", "vi": "越南语", "ms": "马来语", "id": "印尼语",
    "pt": "葡萄牙语", "it": "意大利语", "ar": "阿拉伯语", "hi": "印地语",
}


def normalize_language(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    if raw in _LANG_MAP:
        return _LANG_MAP[raw]
    base = re.split(r"[-_]", raw)[0]
    return _LANG_MAP.get(base, base[:8])


def language_label(code: str) -> str:
    return _LANG_LABEL.get(code, code or "")


_VIDEO_CODECS = {
    "hevc": "HEVC", "h265": "HEVC", "h.265": "HEVC",
    "h264": "H.264", "h.264": "H.264", "avc": "H.264",
    "av1": "AV1", "vp9": "VP9", "vp8": "VP8",
    "mpeg2video": "MPEG-2", "mpeg2": "MPEG-2",
    "mpeg4": "MPEG-4", "msmpeg4v3": "MPEG-4",
    "vc1": "VC-1", "avs3": "AVS3", "avs2": "AVS2",
    "prores": "ProRes", "dnxhd": "DNxHD",
}

_VIDEO_SHORT = {
    "HEVC": "H.265", "H.264": "H.264", "AV1": "AV1", "VP9": "VP9",
    "MPEG-2": "MPEG-2", "MPEG-4": "MPEG-4", "VC-1": "VC-1",
}


def normalize_video_codec(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        key = text.lower().replace(" ", "")
        if key in _VIDEO_CODECS:
            return _VIDEO_CODECS[key]
        for needle, name in _VIDEO_CODECS.items():
            if needle in key:
                return name
        # Unknown engine string: drop parenthetical notes ("MPEG Video
        # (Version 2)" -> "MPEG Video") to keep filenames readable.
        return re.sub(r"\s*\([^)]*\)", "", text).strip() or text
    return ""


def _pix_fmt_depth(pix_fmt: str) -> int:
    text = (pix_fmt or "").lower()
    # yuv420p10le, p010le, yuv422p12be, gray16le ...
    match = re.search(r"(?:^|[^0-9])(9|10|12|14|16)(?:le|be)?$", text)
    if match:
        return int(match.group(1))
    match = re.search(r"p0?(9|10|12|14|16)(?:le|be)?$", text)
    if match:
        return int(match.group(1))
    if text.startswith(("nv12", "nv21", "yuv420p", "yuvj420p", "nv16")):
        return 8
    return 0


def _resolution(width: int, height: int, scan_type: str) -> str:
    if not width or not height:
        return ""
    if width >= 3000 or height >= 2000:
        label = "2160p"
    elif width >= 1800 or height >= 1000:
        label = "1080p"
    elif width >= 1200 or height >= 700:
        label = "720p"
    elif width >= 700 or height >= 560:
        label = "576p"
    else:
        label = "480p"
    if scan_type.lower().startswith("interlac") and label in ("1080p", "576p"):
        label = label[:-1] + "i"
    return label


_COMMON_FPS = (23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0, 100.0, 119.88, 120.0)


def _fps_text(fps: float) -> str:
    if fps <= 0:
        return ""
    for common in _COMMON_FPS:
        if abs(fps - common) < 0.01:
            return f"{common:g}"
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def _aspect_ratio(width: int, height: int, mi: dict) -> str:
    dar = _text(mi, "DisplayAspectRatio")
    if dar:
        try:
            value = round(float(dar), 2)
        except ValueError:
            value = 0.0
    elif width and height:
        value = round(width / height, 2)
    else:
        return ""
    known = {
        1.33: "4:3", 1.78: "16:9", 1.85: "1.85:1", 1.90: "1.90:1",
        2.00: "2.00:1", 2.20: "2.20:1", 2.35: "2.35:1", 2.39: "2.39:1",
        2.40: "2.40:1", 2.76: "2.76:1",
    }
    if value:
        key = min(known, key=lambda candidate: abs(value - candidate))
        if abs(value - key) <= 0.03:
            return known[key]
    return f"{value:g}:1" if value else ""


def _scan_type(mi: dict, ff: dict) -> str:
    text = _text(mi, "ScanType").lower()
    if "interlac" in text:
        return "Interlaced"
    if "progress" in text:
        return "Progressive"
    field_order = _text(ff, "field_order").lower()
    if field_order in ("tt", "bb", "tb", "bt"):
        return "Interlaced"
    return "Progressive"


def _channel_layout(ff: dict, mi: dict) -> tuple[int, str]:
    channels = _int(ff.get("channels")) or _int(mi.get("Channels"))
    layout = _text(ff, "channel_layout")
    if layout:
        layout = layout.lower().strip()
        layout = re.sub(r"\(.*?\)", "", layout).strip()
        if layout in ("mono", "1.0"):
            return channels or 1, "1.0"
        if layout in ("stereo", "2.0"):
            return channels or 2, "2.0"
        if re.fullmatch(r"\d(?:\.\d){1,3}", layout):
            return channels or _int(layout.split(".")[0]), layout
    mi_layout = _text(mi, "ChannelLayout")
    if mi_layout:
        normalized = mi_layout.replace(",", " ").strip()
        if re.fullmatch(r"\d(?:\.\d){1,3}", normalized):
            return channels or _int(normalized.split(".")[0]), normalized
    count_map = {1: "1.0", 2: "2.0", 3: "2.1", 4: "4.0", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}
    if channels in count_map:
        return channels, count_map[channels]
    return channels, f"{channels}ch" if channels else ""


# ---------------------------------------------------------------------------
# HDR
# ---------------------------------------------------------------------------


def _parse_dv_profile(text: str) -> tuple[int | None, int | None, str]:
    match = re.search(r"(dvhe|dvh1|dav1|dva1)[.\-](\d{1,2})(?:[.\-](\d{1,2}))?", text or "", re.IGNORECASE)
    if not match:
        return None, None, ""
    return int(match.group(2)), (int(match.group(3)) if match.group(3) else None), match.group(1).lower()


def _compat_from_id(value: Any) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ""
    return {0: "None", 1: "HDR10", 2: "SDR", 4: "HLG", 6: "Blu-ray"}.get(number, "")


def build_hdr(
    ff_video: dict,
    mi_video: dict,
    deep: DeepHdr | None,
    warnings: list[str],
) -> HdrInfo:
    side_data = ff_video.get("side_data_list") or []
    side_text = " ".join(str(s.get("side_data_type", "")) for s in side_data)
    mi_hdr_text = " ".join(
        str(mi_video.get(key, ""))
        for key in mi_video
        if "hdr" in key.lower() or key.startswith("MasteringDisplay")
    )
    all_text = f"{side_text} {mi_hdr_text}".lower()

    transfer = _text(ff_video, "color_transfer") or _text(mi_video, "transfer_characteristics")
    primaries = _text(ff_video, "color_primaries") or _text(mi_video, "colour_primaries")
    matrix = _text(ff_video, "color_space") or _text(mi_video, "colour_space")
    pq = transfer.lower() in ("smpte2084", "pq", "st2084", "smpte-st-2084")
    hlg = transfer.lower() in ("arib-std-b67", "hlg")

    dv: DolbyVision | None = None

    # 1) ffprobe Dolby Vision configuration record (authoritative)
    for side in side_data:
        kind = str(side.get("side_data_type", "")).lower()
        if "dovi" not in kind and "dolby vision" not in kind:
            continue
        profile = _int(side.get("dv_profile")) or None
        level = _int(side.get("dv_level")) or None
        compat = _compat_from_id(side.get("dv_bl_signal_compatibility_id"))
        bl = bool(_int(side.get("bl_present_flag")))
        el = bool(_int(side.get("el_present_flag")))
        rpu = bool(_int(side.get("rpu_present_flag")))
        settings = "+".join(
            part for part, present in (("BL", bl), ("EL", el), ("RPU", rpu)) if present
        )
        dv = DolbyVision(
            profile=profile, level=level, compatibility=compat,
            bl_compat_id=_int(side.get("dv_bl_signal_compatibility_id")),
            bl_present=bl, el_present=el, rpu_present=rpu,
            settings=settings, raw_profile="",
        )
        break

    # 2) MediaInfo commercial metadata (works for MKV/MP4/TS)
    if dv is None:
        raw_profile = _text(mi_video, "HDR_Format_Profile")
        profile, level, codec = _parse_dv_profile(raw_profile)
        if not profile:
            profile, level, codec = _parse_dv_profile(_text(mi_video, "HDR_Format"))
        if "dolby vision" in all_text or profile or "dovi" in all_text:
            compat = _text(mi_video, "HDR_Format_Compatibility")
            compat = compat.split("/")[0].strip() if compat else ""
            if not compat:
                if profile == 5:
                    compat = "None"
                elif profile in (7, 8) and hlg:
                    compat = "HLG"
                elif profile in (7, 8):
                    compat = "HDR10"
            settings = _text(mi_video, "HDR_Format_Settings")
            dv = DolbyVision(
                profile=profile,
                level=level or _int(_text(mi_video, "HDR_Format_Level")) or None,
                compatibility=compat,
                settings=settings,
                codec=codec,
                raw_profile=raw_profile,
            )

    # 3) one-frame decode fallback
    if dv is None and deep and deep.dolby_vision:
        dv = DolbyVision(profile=None, compatibility="")

    vivid = (
        "hdr vivid" in all_text
        or "t/uwa 005" in all_text
        or "cuva" in all_text
        or bool(deep and deep.hdr_vivid)
    )
    hdr10_plus = (
        "2094" in all_text
        or "hdr10+" in all_text
        or "hdr10plus" in all_text
        or bool(deep and deep.hdr10_plus)
    )
    mi_compat = _text(mi_video, "HDR_Format_Compatibility").lower()
    hdr10 = pq or "hdr10" in mi_compat
    if dv is not None and dv.profile == 5:
        # Profile 5 is a Dolby Vision only stream; do not claim an HDR10 base.
        hdr10 = False

    hdr10_base = bool(
        dv and (dv.compatibility in ("HDR10", "Blu-ray") or dv.profile in (7, 8))
    ) or hdr10

    mastering = _mastering_display(ff_video, mi_video)
    max_cll, max_fall = _content_light(ff_video)
    if max_cll is None:
        max_cll = _int(mi_video.get("MaxCLL")) or None
        max_fall = _int(mi_video.get("MaxFALL")) or max_fall
    if max_cll is None and deep is not None:
        max_cll, max_fall = deep.max_cll, deep.max_fall

    info = HdrInfo(
        dolby_vision=dv,
        hdr10=hdr10,
        hdr10_base=hdr10_base,
        hdr10_plus=hdr10_plus,
        hlg=hlg,
        hdr_vivid=vivid,
        sdr=not (dv or vivid or hdr10_plus or hdr10 or hlg),
        transfer=transfer,
        primaries=primaries,
        matrix=matrix,
        mastering_display=mastering,
        max_cll=max_cll,
        max_fall=max_fall,
    )

    parts: list[str] = []
    display: list[str] = []
    if dv is not None:
        if dv.profile:
            parts.append(f"DV P{dv.profile}")
            display.append(f"Dolby Vision P{dv.profile}")
        else:
            parts.append("DV")
            display.append("Dolby Vision")
        if hdr10_plus:
            # HDR10+ already carries the HDR10 base; keep one concise token.
            parts.append("HDR10+")
            display.append("HDR10+")
        elif dv.profile != 5 and dv.compatibility in ("HDR10", "HLG"):
            parts.append(dv.compatibility)
            display.append(dv.compatibility)
        elif dv.profile == 7 and "HDR10" not in parts:
            parts.append("HDR10")
            display.append("HDR10")
        if dv.profile == 7 and dv.settings and "EL" in dv.settings:
            display.append(dv.settings)
    elif vivid:
        parts.append("HDR Vivid")
        display.append("HDR Vivid" + (" (HLG)" if hlg else ""))
    elif hdr10_plus:
        parts.append("HDR10+")
        display.append("HDR10+")
    elif hdr10:
        parts.append("HDR10")
        display.append("HDR10")
    elif hlg:
        parts.append("HLG")
        display.append("HLG")
    else:
        display.append("SDR")

    info.label = ".".join(parts)
    info.display = " · ".join(display) if display else "SDR"

    # Sanity warnings: filename claims that the bitstream does not support.
    if vivid and hlg:
        log.debug("HDR Vivid stream detected with HLG base")
    if dv is not None and dv.profile is None:
        warnings.append("检测到 Dolby Vision，但未能解析具体 Profile")

    return info


def _range_label(value: str) -> str:
    text = (value or "").strip().lower()
    if text in ("tv", "limited", "mpeg"):
        return "Limited"
    if text in ("pc", "full", "jpeg"):
        return "Full"
    return value


def _mastering_display(ff_video: dict, mi_video: dict) -> str:
    for side in ff_video.get("side_data_list") or []:
        if "mastering display" not in str(side.get("side_data_type", "")).lower():
            continue
        try:
            max_lum = _ratio(side.get("max_luminance"))
            min_lum = _ratio(side.get("min_luminance"))
            primaries = _text(mi_video, "MasteringDisplay_ColorPrimaries")
            bits = []
            if primaries:
                bits.append(primaries)
            if max_lum:
                bits.append(f"{max_lum:g} nits")
            if min_lum:
                bits.append(f"min {min_lum:g} nits")
            return " / ".join(bits)
        except (TypeError, ValueError):
            break
    text = _text(mi_video, "MasteringDisplay_Luminance")
    if text:
        primaries = _text(mi_video, "MasteringDisplay_ColorPrimaries")
        return f"{primaries} / {text}" if primaries else text
    return ""


def _content_light(ff_video: dict) -> tuple[int | None, int | None]:
    for side in ff_video.get("side_data_list") or []:
        if "content light" in str(side.get("side_data_type", "")).lower():
            max_cll = _int(side.get("max_content"))
            max_fall = _int(side.get("max_average"))
            return (max_cll or None), (max_fall or None)
    return None, None


# ---------------------------------------------------------------------------
# video / audio / subtitle tracks
# ---------------------------------------------------------------------------


def build_video(ff: dict, mi: dict, deep: DeepHdr | None, warnings: list[str]) -> VideoTrack:
    width = _int(ff.get("width")) or _int(mi.get("Width"))
    height = _int(ff.get("height")) or _int(mi.get("Height"))
    scan = _scan_type(mi, ff)
    codec = normalize_video_codec(ff.get("codec_name"), mi.get("Format"))
    profile = _text(mi, "Format_Profile") or _text(ff, "profile")
    level = _text(mi, "Format_Level")
    if not level:
        raw_level = _int(ff.get("level"))
        if raw_level:
            level = f"{raw_level / 30:.1f}".rstrip("0").rstrip(".")

    rate = _ratio(ff.get("avg_frame_rate"))
    if rate <= 0:
        rate = _ratio(ff.get("r_frame_rate"))
    fps = rate or _float(mi.get("FrameRate"))
    fps_text = _fps_text(fps)
    fps_mode = _text(mi, "FrameRate_Mode")
    if not fps_mode:
        r_rate = _ratio(ff.get("r_frame_rate"))
        if r_rate and rate and abs(r_rate - rate) / max(rate, 0.001) > 0.005:
            fps_mode = "VFR"
        else:
            fps_mode = "CFR"

    bit_depth = _int(ff.get("bits_per_raw_sample")) or _pix_fmt_depth(_text(ff, "pix_fmt"))
    if not bit_depth:
        bit_depth = _int(mi.get("BitDepth"))


    duration = _float(ff.get("duration")) or _float(mi.get("Duration"))
    aspect = _aspect_ratio(width, height, mi)
    hdr = build_hdr(ff, mi, deep, warnings)

    return VideoTrack(
        codec=codec,
        codec_short=_VIDEO_SHORT.get(codec, codec),
        profile=profile,
        level=level,
        width=width,
        height=height,
        resolution=_resolution(width, height, scan),
        scan_type=scan,
        fps=round(fps, 3),
        fps_text=fps_text,
        fps_mode=fps_mode,
        bit_depth=bit_depth,
        pix_fmt=_text(ff, "pix_fmt"),
        duration=round(duration, 3),
        aspect_ratio=aspect,
        color_range=_range_label(_text(ff, "color_range") or _text(mi, "colour_range")),
        color_space=_text(ff, "color_space") or _text(mi, "colour_space"),
        color_transfer=_text(ff, "color_transfer") or _text(mi, "transfer_characteristics"),
        color_primaries=_text(ff, "color_primaries") or _text(mi, "colour_primaries"),
        hdr=hdr,
    )


def _audio_codec(
    ff: dict, mi: dict
) -> tuple[str, str, str, bool, bool, bool]:
    """Return (naming codec, display codec, profile, atmos, dtsx, vivid)."""
    ff_name = _text(ff, "codec_name").lower()
    mi_format = _text(mi, "Format")
    commercial = _text(mi, "Format_Commercial_IfAny")
    additional = _text(mi, "Format_AdditionalFeatures")
    codec_tag = _text(ff, "codec_tag_string").lower()
    profile = _text(ff, "profile") or _text(mi, "Format_Profile")
    title = _text(ff, "tags", "title") or _text(mi, "Title")

    haystack = " ".join([ff_name, mi_format, commercial, additional, codec_tag, profile, title]).lower()
    vivid = (
        codec_tag == "av3a"
        or "av3a" in haystack
        or "avs3-p3" in haystack
        or "avs3" in haystack
        or "audio vivid" in haystack
        or "audio-vivid" in haystack
        or "菁彩声" in haystack
    )
    atmos = "atmos" in haystack
    dtsx = any(token in haystack for token in ("dts:x", "dts-x", "dtsx", "dts x"))

    fmt = mi_format.lower()
    if vivid:
        return "AudioVivid", "Audio Vivid", profile or "AVS3-P3", atmos, dtsx, True
    if "truehd" in ff_name or "mlp" in fmt or "truehd" in commercial.lower():
        return "TrueHD", "TrueHD", profile or "Dolby TrueHD", atmos, dtsx, False
    if "eac3" in ff_name or fmt in ("e-ac-3", "eac3") or "e-ac-3" in commercial.lower():
        return "DDP", "E-AC-3", profile or "Dolby Digital Plus", atmos, dtsx, False
    if "ac3" in ff_name or fmt in ("ac-3", "ac3"):
        return "DD", "AC-3", profile or "Dolby Digital", atmos, dtsx, False
    if "dts" in ff_name or "dts" in fmt:
        if dtsx:
            return "DTS-X", "DTS:X", profile or "DTS:X", atmos, True, False
        extra = f"{profile} {additional} {commercial}".lower()
        if "ma" in extra or "master audio" in extra:
            return "DTS-HD.MA", "DTS-HD MA", profile or "DTS-HD MA", atmos, dtsx, False
        if "hra" in extra or "high resolution" in extra:
            return "DTS-HD.HRA", "DTS-HD HRA", profile or "DTS-HD HRA", atmos, dtsx, False
        return "DTS", "DTS", profile or "DTS", atmos, dtsx, False
    if "aac" in ff_name or "aac" in fmt:
        return "AAC", "AAC", profile or additional or "AAC", atmos, dtsx, False
    if "flac" in fmt or "flac" in ff_name:
        return "FLAC", "FLAC", profile or "FLAC", atmos, dtsx, False
    if "alac" in fmt or "alac" in ff_name:
        return "ALAC", "ALAC", profile or "ALAC", atmos, dtsx, False
    if "pcm" in ff_name or "pcm" in fmt or "lpcm" in fmt:
        return "PCM", "PCM", profile or "LPCM", atmos, dtsx, False
    if "opus" in ff_name or "opus" in fmt:
        return "Opus", "Opus", profile or "Opus", atmos, dtsx, False
    if "vorbis" in ff_name or "vorbis" in fmt:
        return "Vorbis", "Vorbis", profile or "Vorbis", atmos, dtsx, False
    short = _fallback_audio_short(ff_name, fmt, profile, commercial or mi_format or _text(ff, "codec_long_name"))
    return short, short, profile, atmos, dtsx, False


def _fallback_audio_short(ff_name: str, fmt: str, profile: Any, display: str) -> str:
    """Map unknown codecs to the industry-standard short tag.

    Engine strings are verbose ("MP2 (MPEG audio layer 2)"); release-name
    conventions use the short form ("MP2").  Strip parenthetical notes and
    match the common community tags; fall back to the cleaned engine name.
    """
    haystack = " ".join([ff_name, fmt, str(profile or "")]).lower()
    if ff_name == "mp3" or "layer 3" in haystack or "layer iii" in haystack:
        return "MP3"
    if ff_name in ("mp2", "mpga", "mp1") or "layer 2" in haystack or "layer ii" in haystack:
        return "MP2"
    if "mpeg audio" in haystack:
        # MPEG Audio without a layer hint: MP3 is the common default.
        return "MP3"
    for needle, tag in (
        ("wma", "WMA"), ("amr", "AMR"), ("ape", "APE"), ("midi", "MIDI"),
        ("g711", "G.711"), ("g722", "G.722"), ("g726", "G.726"), ("g729", "G.729"),
    ):
        if needle in haystack:
            return tag
    text = re.sub(r"\([^)]*\)", "", str(display or "")).strip()
    text = re.sub(r"\s+", " ", text)
    return text or "Unknown"


def _audio_label(codec: str, layout: str, atmos: bool, dtsx: bool, vivid: bool) -> str:
    layout = layout or ""
    if vivid:
        return f"Audio Vivid{('.' + layout) if layout else ''}"
    if codec == "DTS-X" or dtsx:
        return f"DTS-X{('.' + layout) if layout else ''}"
    if codec == "DTS-HD.MA":
        return f"DTS-HD.MA{('.' + layout) if layout else ''}"
    if codec == "DTS-HD.HRA":
        return f"DTS-HD.HRA{('.' + layout) if layout else ''}"
    if atmos:
        base = {"DDP": "DDP", "TrueHD": "TrueHD"}.get(codec, codec)
        return f"{base}{layout}.Atmos"
    if codec in ("DDP", "DD", "TrueHD", "AAC", "FLAC", "ALAC", "PCM", "Opus"):
        return f"{codec}{layout}"
    return f"{codec}{('.' + layout) if layout else ''}"


def _audio_score(codec: str, layout: str, atmos: bool, dtsx: bool, vivid: bool, is_default: bool, prefer_lang: str, lang: str) -> float:
    base = {
        "AudioVivid": 82, "TrueHD": 80, "DTS-HD.MA": 74, "DTS-HD.HRA": 68,
        "FLAC": 64, "DTS-X": 76, "DTS": 58, "DDP": 54, "DD": 50,
        "AAC": 40, "ALAC": 62, "PCM": 45, "Opus": 38, "Vorbis": 34,
        "MP3": 26, "MP2": 24, "WMA": 20, "AMR": 12,
    }.get(codec, 30)
    if atmos:
        base += 14
    if dtsx:
        base += 12
    if vivid:
        base += 16
    if "7.1" in layout or "5.1.2" in layout or "7.1.2" in layout:
        base += 4
    if is_default:
        base += 2
    if prefer_lang and lang == prefer_lang:
        base += 100
    return float(base)


def _audio_family(codec: str) -> str:
    codec = (codec or "").lower()
    if "truehd" in codec or "mlp" in codec:
        return "truehd"
    if "eac3" in codec or "e-ac-3" in codec:
        return "eac3"
    if "ac3" in codec or "ac-3" in codec:
        return "ac3"
    if "dts" in codec:
        return "dts"
    if "aac" in codec:
        return "aac"
    if "flac" in codec:
        return "flac"
    if "alac" in codec:
        return "alac"
    if "pcm" in codec or "lpcm" in codec:
        return "pcm"
    if "av3a" in codec or "avs3" in codec:
        return "av3a"
    if "opus" in codec:
        return "opus"
    if "vorbis" in codec:
        return "vorbis"
    return codec


def _audio_compatible(ff: dict, mi: dict) -> bool:
    ff_family = _audio_family(_text(ff, "codec_name"))
    mi_family = _audio_family(_text(mi, "Format") + " " + _text(mi, "Format_Commercial_IfAny") + " " + _text(mi, "CodecID"))
    if not ff_family or not mi_family:
        return True
    if ff_family == mi_family:
        return True
    # ffprobe often reports a generic/unknown codec for av3a.
    if ff_family in ("unknown", "none", "bin_data") and mi_family == "av3a":
        return True
    return False


def _match_audio(ff_audios: list[dict], mi_audios: list[dict]) -> list[tuple[dict | None, dict | None]]:
    """Match tracks MI-first.

    MediaInfo understands Audio Vivid / AVS3 sample entries that ffprobe may
    expose as an unknown stream, so it owns the track list.  ffprobe is then
    used to fill exact channel layouts, bitrates and dispositions.
    """
    if not ff_audios:
        return [(None, mi) for mi in mi_audios]
    if not mi_audios:
        return [(ff, None) for ff in ff_audios]

    used: set[int] = set()
    pairs: list[tuple[dict | None, dict | None]] = []
    for mi in mi_audios:
        best_index = -1
        best_score = -1.0
        for index, ff in enumerate(ff_audios):
            if index in used or not _audio_compatible(ff, mi):
                continue
            score = 3.0
            ff_lang = normalize_language((ff.get("tags") or {}).get("language"))
            mi_lang = normalize_language(mi.get("Language"))
            if ff_lang and ff_lang == mi_lang:
                score += 2
            ff_ch = _int(ff.get("channels"))
            mi_ch = _int(mi.get("Channels"))
            if ff_ch and ff_ch == mi_ch:
                score += 2
            if score > best_score:
                best_score, best_index = score, index
        if best_index >= 0:
            used.add(best_index)
            pairs.append((ff_audios[best_index], mi))
        else:
            pairs.append((None, mi))
    for index, ff in enumerate(ff_audios):
        if index not in used:
            pairs.append((ff, None))
    return pairs


def build_audios(
    ff_audios: list[dict],
    mi_audios: list[dict],
    warnings: list[str],
    prefer_lang: str = "",
) -> tuple[list[AudioTrack], int]:
    tracks: list[AudioTrack] = []
    for ff, mi in _match_audio(ff_audios, mi_audios):
        ff = ff or {}
        mi = mi or {}
        codec, display, profile, atmos, dtsx, vivid = _audio_codec(ff, mi)
        channels, layout = _channel_layout(ff, mi)
        raw_lang = mi.get("Language") or (ff.get("tags") or {}).get("language") or ""
        lang = normalize_language(raw_lang)
        title = _text(mi, "Title") or _text(ff, "tags", "title")
        is_default = bool((ff.get("disposition") or {}).get("default")) or _yes(mi.get("Default"))
        forced = bool((ff.get("disposition") or {}).get("forced")) or _yes(mi.get("Forced"))
        vivid_evidence = ""
        if vivid:
            pieces = [
                _text(mi, "Format"), _text(mi, "Format_Commercial_IfAny"),
                profile, _text(ff, "codec_tag_string"), title,
            ]
            vivid_evidence = " / ".join(
                dict.fromkeys(str(piece) for piece in pieces if piece)
            )[:240]
        track = AudioTrack(
            index=len(tracks),
            codec=codec,
            codec_display=display,
            profile=profile,
            channels=channels,
            channel_layout=layout,
            bitrate=_int(ff.get("bit_rate")) or _int(mi.get("BitRate")),
            sample_rate=_int(ff.get("sample_rate")) or _int(mi.get("SamplingRate")),
            bit_depth=_int(ff.get("bits_per_sample")) or _int(mi.get("BitDepth")),
            language=lang,
            language_raw=str(raw_lang),
            title=title,
            default=is_default,
            forced=forced,
            atmos=atmos,
            dtsx=dtsx,
            audio_vivid=vivid,
            vivid_evidence=vivid_evidence,
            label=_audio_label(codec, layout, atmos, dtsx, vivid),
        )
        track.score = _audio_score(
            codec, layout, atmos, dtsx, vivid, is_default, prefer_lang, lang
        )
        tracks.append(track)

    if not tracks:
        warnings.append("未检测到音频轨道")
        return [], -1

    best = max(range(len(tracks)), key=lambda i: (tracks[i].score, tracks[i].default))
    tracks[best].is_best = True
    return tracks, best


_SUBTITLE_CODECS = {
    "subrip": "SubRip (SRT)", "srt": "SubRip (SRT)", "ass": "ASS",
    "ssa": "SSA", "hdmv_pgs_subtitle": "PGS", "dvd_subtitle": "VobSub",
    "mov_text": "MOV Text", "webvtt": "WebVTT", "text": "Text",
    "eia_608": "CC", "dvb_subtitle": "DVB Sub",
}


def build_subtitles(ff_streams: list[dict], mi_texts: list[dict]) -> list[SubtitleTrack]:
    subs: list[SubtitleTrack] = []
    for ff in ff_streams:
        raw = _text(ff, "codec_name").lower()
        codec = _SUBTITLE_CODECS.get(raw)
        if not codec:
            codec = _text(ff, "codec_long_name") or raw.upper()
        subs.append(
            SubtitleTrack(
                index=len(subs),
                codec=codec,
                language=normalize_language((ff.get("tags") or {}).get("language")),
                title=_text(ff, "tags", "title"),
                default=bool((ff.get("disposition") or {}).get("default")),
                forced=bool((ff.get("disposition") or {}).get("forced")),
            )
        )
    if not subs:
        for mi in mi_texts:
            fmt = _text(mi, "Format")
            codec = _SUBTITLE_CODECS.get(fmt.lower(), fmt or "Subtitle")
            subs.append(
                SubtitleTrack(
                    index=len(subs),
                    codec=codec,
                    language=normalize_language(mi.get("Language")),
                    title=_text(mi, "Title"),
                    default=_yes(mi.get("Default")),
                    forced=_yes(mi.get("Forced")),
                )
            )
    return subs


# ---------------------------------------------------------------------------
# top level
# ---------------------------------------------------------------------------


def _container(ff_format: dict, mi_general: dict) -> str:
    names = set()
    for value in (_text(mi_general, "Format"), _text(ff_format, "format_name")):
        for part in re.split(r"[,/]", value.lower()):
            part = part.strip()
            if part:
                names.add(part)
    if "matroska" in names or "webm" in names:
        return "MKV"
    if "mp4" in names or "mov" in names or "m4a" in names:
        return "MP4"
    if "mpegts" in names or "ts" in names or "mpeg-ts" in names:
        return "TS"
    if "avi" in names:
        return "AVI"
    if "asf" in names:
        return "WMV"
    if "flv" in names:
        return "FLV"
    if "mpeg" in names:
        return "MPEG"
    return _text(mi_general, "Format") or _text(ff_format, "format_name").split(",")[0].upper()


def merge_media_info(
    path: str,
    ffprobe_data: dict[str, Any] | None,
    mediainfo_data: dict[str, Any] | None,
    *,
    deep: DeepHdr | None = None,
    prefer_lang: str = "",
    size: int = 0,
    mtime: float = 0.0,
    engines: dict | None = None,
    warnings: list[str] | None = None,
    deep_probed: bool = False,
    audio_signature: AudioVividSignature | None = None,
) -> MediaInfo:
    from .mediainfo import tracks as mi_tracks

    warnings = list(warnings or [])
    ffprobe_data = ffprobe_data or {}
    mediainfo_data = mediainfo_data or {}
    ff_streams = ffprobe_data.get("streams") or []
    ff_format = ffprobe_data.get("format") or {}
    mi_all = mi_tracks(mediainfo_data) if mediainfo_data else []
    mi_video = next((t for t in mi_all if t.get("@type") == "Video"), {})
    mi_audios = [t for t in mi_all if t.get("@type") == "Audio"]
    mi_texts = [t for t in mi_all if t.get("@type") == "Text"]
    mi_general = next((t for t in mi_all if t.get("@type") == "General"), {})

    ff_video = next(
        (
            s
            for s in ff_streams
            if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
        ),
        {},
    )
    ff_audios = [s for s in ff_streams if s.get("codec_type") == "audio"]
    ff_subs = [s for s in ff_streams if s.get("codec_type") == "subtitle"]

    video = None
    if ff_video or mi_video:
        video = build_video(ff_video, mi_video, deep, warnings)
        if not video.width or not video.height:
            warnings.append("无法解析视频分辨率")
        if not video.fps:
            warnings.append("无法解析帧率")
    else:
        warnings.append("未检测到视频轨道")

    audios, best = build_audios(ff_audios, mi_audios, warnings, prefer_lang=prefer_lang)
    audios_vivid = any(track.audio_vivid for track in audios)
    vivid_evidence: list[str] = []
    if audios_vivid:
        vivid_evidence.extend(
            track.vivid_evidence for track in audios if track.audio_vivid and track.vivid_evidence
        )
    if audio_signature is not None and audio_signature.detected:
        vivid_evidence.extend(audio_signature.evidence)
        audios_vivid = True
        if not audios:
            audios = [
                AudioTrack(
                    index=0,
                    codec="AudioVivid",
                    codec_display="Audio Vivid",
                    profile="AVS3-P3",
                    label="Audio Vivid",
                    audio_vivid=True,
                    vivid_evidence=" / ".join(audio_signature.evidence)[:240],
                    score=98.0,
                    is_best=True,
                )
            ]
            best = 0
            audios_vivid = True
        elif not any(track.audio_vivid for track in audios):
            warnings.append(
                "容器签名检测到 Audio Vivid，但未解析到独立音轨（可能被封装为未知轨道）"
            )
    subtitles = build_subtitles(ff_subs, mi_texts)

    duration = _float(ff_format.get("duration")) or _float(mi_general.get("Duration"))
    overall = _int(ff_format.get("bit_rate")) or _int(mi_general.get("OverallBitRate"))
    container = _container(ff_format, mi_general)

    evidence: dict[str, str] = {}
    if video:
        evidence["resolution"] = "ffprobe" if ff_video.get("width") else "mediainfo"
        evidence["fps"] = "ffprobe" if ff_video else "mediainfo"
        evidence["hdr"] = "mediainfo/ffprobe" + ("+deep" if deep_probed else "")
        if video.hdr.dolby_vision:
            evidence["dolby_vision"] = "ffprobe side_data" if ff_video else "mediainfo"
        if video.hdr.hdr_vivid:
            evidence["hdr_vivid"] = "mediainfo/deep"
    if audios:
        evidence["audio"] = "ffprobe+mediainfo" if ff_audios and mi_audios else ("ffprobe" if ff_audios else "mediainfo")
    if audios_vivid:
        evidence["audio_vivid"] = "container signature" if audio_signature and audio_signature.detected else "mediainfo/ffprobe"

    return MediaInfo(
        path=path,
        name=os.path.basename(path),
        size=size,
        mtime=mtime,
        container=container,
        duration=round(duration, 3),
        overall_bitrate=overall,
        video=video,
        audios=audios,
        subtitles=subtitles,
        chapters=len(ffprobe_data.get("chapters") or []),
        best_audio_index=best,
        probe_engines=engines or {},
        warnings=warnings,
        evidence=evidence,
        deep_probed=deep_probed,
        audio_vivid=audios_vivid,
        audio_vivid_evidence=list(dict.fromkeys(vivid_evidence))[:8],
    )
