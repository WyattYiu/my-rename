"""Release-name parsing and a small, safe template renderer."""

from __future__ import annotations

import os
import re
import string
from collections.abc import Iterable, Mapping
from typing import Any

from .models import ParsedRelease
from .websource import canonical_web_source, detect_web_source, resolve_web_source

# ---------------------------------------------------------------------------
# token vocabulary
# ---------------------------------------------------------------------------

_RESOLUTION_RE = re.compile(
    r"(?i)(?<![a-z0-9])(2160p|1080p|1080i|720p|576p|480p|4k|uhd|ultra[ ._-]?hd|\d{3,4}[pi])(?![a-z0-9])"
)

_SOURCE_TOKENS = {
    "remux": ("Remux", True),
    "bluray": ("BluRay", False),
    "blu-ray": ("BluRay", False),
    "bdrip": ("BluRay", False),
    "brrip": ("BluRay", False),
    "bdremux": ("BluRay", True),
    "web-dl": ("WEB-DL", False),
    "webdl": ("WEB-DL", False),
    "webrip": ("WEBRip", False),
    "hdtv": ("HDTV", False),
    "dvdrip": ("DVDRip", False),
    "hdrip": ("HDRip", False),
    "sdtv": ("SDTV", False),
    "tvrip": ("TVRip", False),
    "dvd": ("DVD", False),
}

_CODEC_RE = re.compile(
    r"(?i)(?<![a-z0-9])(x264|x265|h[._]?264|h[._]?265|hevc|avc|av1|vp9|mpeg-?2)(?![a-z0-9])"
)

_HDR_TOKEN_RE = re.compile(
    r"(?i)(?<![a-z0-9])(dolby[.\s_-]?vision|dovi|dv|hdr10\+|hdr10plus|hdr10|hdr[.\s_-]?vivid|hdrvivid|vivid|hlg|hdr)(?![a-z0-9])"
)

_AUDIO_TOKEN_RE = re.compile(
    r"(?i)(?<![a-z0-9])(atmos|truehd|dts[.\s_-]?hd(?:[.\s_-]?ma)?|dts[.\s_-]?x|dtsx|dts|ddp|dd\+|eac3|ac3|aac|flac|lpcm|pcm|opus)(?![a-z0-9])"
)

_EDITION_RE = re.compile(
    r"(?i)(?<![a-z0-9])(director'?s[.\s_-]?cut|extended(?:[.\s_-]?(?:cut|edition))?|imax|uncut|remastered|criterion|theatrical|final[.\s_-]?cut|special[.\s_-]?edition)(?![a-z0-9])"
)

_FPS_RE = re.compile(r"(?i)(?<![a-z0-9])(23[.,]976|24|25|29[.,]97|30|48|50|59[.,]94|60|120)[.\s_-]?fps")

_LANG_TAG_RE = re.compile(
    r"(?i)^(chs|cht|eng|jpn|kor|gb|big5|sc|tc|简|繁|简中|繁中|中字|国语|粤语|双语|"
    r"简繁|简繁字幕|简繁日|简日|繁日|简英|繁英|简繁英|chs&cht|chs/cht|"
    r"内封|内嵌|外挂|字幕|mp4|mkv|ass|srt|sub)$"
)

_TECH_TOKENS = {
    "remux", "bluray", "blu-ray", "bdrip", "brrip", "web-dl", "webdl", "webrip",
    "hdtv", "dvdrip", "hdrip", "sdtv", "tvrip", "dvd", "uhd", "4k",
    "2160p", "1080p", "1080i", "720p", "576p", "480p",
    "x264", "x265", "h264", "h265", "h.264", "h.265", "hevc", "avc", "av1",
    "10bit", "8bit", "12bit", "hdr", "hdr10", "hdr10+", "hdr10plus", "dv",
    "dovi", "hlg", "vivid", "atmos", "truehd", "dts", "dts-hd", "dtsx",
    "ddp", "dd+", "eac3", "ac3", "aac", "flac", "lpcm", "pcm", "opus",
    "repack", "proper", "internal", "limited", "complete", "remastered",
    "imax", "extended", "uncut", "criterion", "theatrical",
    "chs", "cht", "eng", "jpn", "kor", "gb", "big5", "sc", "tc",
    "mp4", "mkv", "avi", "ts", "m2ts", "mov",
}

# Everything that terminates the "title" part of a release name.
_META_RE = re.compile(
    r"(?i)(?<![a-z0-9])(" 
    r"2160p|1080p|1080i|720p|576p|480p|4k|uhd|ultra[.\s_-]?hd|\d{3,4}[pi]|"
    r"remux|bluray|blu-ray|bdrip|brrip|web-dl|webdl|webrip|hdtv|dvdrip|hdrip|sdtv|tvrip|"
    r"x264|x265|h[._]?264|h[._]?265|hevc|avc|av1|vp9|"
    r"dolby[.\s_-]?vision|dovi|dv|hdr10\+|hdr10plus|hdr10|hdr[.\s_-]?vivid|hdrvivid|vivid|hlg|hdr|"
    r"atmos|truehd|dts[.\s_-]?hd|dts[.\s_-]?x|dtsx|dts|ddp|dd\+|eac3|ac3|aac|flac|lpcm|pcm|opus|"
    r"10bit|8bit|12bit|repack|proper|extended|imax|uncut|remastered|criterion|theatrical|"
    r"chs|cht|eng|jpn|kor|big5|sc|tc"
    r")(?![a-z0-9])"
)

_YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")

_SEASON_EPISODE_RE = re.compile(
    r"(?i)(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,4})"
    r"(?:(?:[ ._-]?e|[-~]e?)(\d{1,4}))?(?![a-z0-9])"
)
_X_FORMAT_RE = re.compile(r"(?i)(?<!\d)(\d{1,2})x(\d{2,3})(?!\d)")
_SEASON_RE = re.compile(r"(?i)(?<![a-z0-9])s(\d{1,2})(?![a-z0-9])")
_SEASON_WORD_RE = re.compile(r"(?i)(?<![a-z0-9])season[ ._-]?(\d{1,2})(?![a-z0-9])")
_EP_WORD_RE = re.compile(r"(?i)(?<![a-z0-9])(?:ep|e)[ ._-]?(\d{1,4})(?![a-z0-9])")
_CN_EP_RE = re.compile(r"第\s*([0-9一二三四五六七八九十百]{1,3})\s*[集话話]")
_CN_SEASON_RE = re.compile(r"第\s*([0-9一二三四五六七八九十两]{1,2})\s*季")

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn_number(value: str) -> int:
    value = str(value).strip()
    if value.isdigit():
        return int(value)
    if value == "十":
        return 10
    total = 0
    current = 0
    for char in value:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
        elif char == "十":
            total += (current or 1) * 10
            current = 0
        elif char == "百":
            total += (current or 1) * 100
            current = 0
    return total + current
_ANIME_EP_RE = re.compile(r"(?:^|[\s._-])-\s*(\d{1,3})(?:v\d+)?(?=$|[\s._\[]|\s*-\s*(?:19|20)\d{2})")

_TRAILING_GROUP_RE = re.compile(r"[-–]\s*([A-Za-z0-9@._&!+]{2,30})$")
_BRACKET_RE = re.compile(r"\[([^\]]*)\]")


def _clean_title(value: str) -> str:
    value = value.replace("_", " ")
    value = re.sub(r"[\[\]{}]", " ", value)
    value = re.sub(r"[.]{1,}", " ", value)
    value = re.sub(r"\s*[-–]\s*$", "", value)
    value = re.sub(r"^[\s\-–._]+", "", value)
    value = re.sub(r"\s{2,}", " ", value)
    value = value.strip(" .-_[](){}")
    return value


def _dedupe(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen = set()
    for value in values:
        value = value.strip()
        key = re.sub(r"\s+", " ", value).casefold()
        if value and key not in seen:
            seen.add(key)
            out.append(value)
    return out


def title_variants(title: str) -> list[str]:
    title = _clean_title(title)
    if not title:
        return []
    variants = [title]
    # Chinese title followed by an English title (very common in Chinese releases)
    match = re.match(
        r"^([\u3400-\u4dbf\u4e00-\u9fff][\u3400-\u4dbf\u4e00-\u9fff0-9：:！!？?·、，,]*)\s+([A-Za-z].*)$", title
    )
    if match:
        variants.extend([match.group(1), match.group(2)])
    else:
        match = re.match(
            r"^([A-Za-z][A-Za-z0-9'’:,.!?&\- ]*?)\s+([\u3400-\u4dbf\u4e00-\u9fff].*)$",
            title,
        )
        if match:
            variants.extend([match.group(1), match.group(2)])
    # A year-looking number can be part of the title; also offer a variant
    # without a trailing parenthesised year.
    stripped = re.sub(r"\s*\((?:19|20)\d{2}\)\s*$", "", title).strip()
    if stripped and stripped != title:
        variants.append(stripped)
    return _dedupe(variants)


def _is_technical(token: str) -> bool:
    key = token.strip().lower().replace(" ", "")
    key = re.sub(r"[\[\](){}]", "", key)
    if key in _TECH_TOKENS:
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?(?:ch|bit|fps|[pi])?", key):
        return True
    if any(part in key for part in ("x264", "x265", "h264", "h265", "hevc", "avc")):
        return True
    return False


def _looks_like_group(token: str) -> bool:
    token = token.strip().strip("[]()")
    if not token or len(token) > 30:
        return False
    if _is_technical(token):
        return False
    if _LANG_TAG_RE.match(token):
        return False
    if not re.search(r"[A-Za-z\u3400-\u9fff]", token):
        return False
    # "1080p", "DDP5.1", "S01E02" etc.
    if re.match(r"(?i)^(s\d{1,2}e\d{1,4}|\d+p|\d+bit|\d+\.\d+)$", token):
        return False
    if re.search(r"(?i)(?:^|[.\-_])(?:5|7)\.1(?:\.\d)?$", token):
        return False
    if re.match(
        r"(?i)^(hd|uhd|dts|ddp|dd|truehd|atmos|hdr|dv|web|bluray|aac|ac3|x264|x265|h264|h265|dl|ray|rip|remux)(?:[.\-_]|$)",
        token,
    ):
        return False
    return True


def _leading_group_is_release(token: str) -> bool:
    token = token.strip()
    if not token:
        return False
    if re.search(r"(?i)(www\.|\.com|\.net|\.org|字幕组|字幕社|压制|发布|raws?|sub|fansub|&|屋|组|社|制作|汉化|译制)", token):
        return True
    if token.isascii() and re.search(r"[A-Za-z]", token):
        return True
    return False


def parse_release_name(filename: str) -> ParsedRelease:
    """Parse a scene/anime/Chinese release filename without external services."""
    base = os.path.basename(filename)
    stem, _ext = os.path.splitext(base)
    original = stem
    work = stem

    groups: list[str] = []
    bracket_tokens: list[str] = []
    trailing_tokens: list[str] = []
    group = ""

    # Leading [group] tags (anime), but keep bracketed CJK titles.
    for _ in range(2):
        match = re.match(r"^\s*\[([^\]]+)\]\s*", work)
        if not match:
            break
        token = match.group(1).strip()
        if _leading_group_is_release(token):
            groups.append(token)
            work = work[match.end():]
        else:
            break

    # Trailing [tags] - collect all of them.
    while True:
        match = re.search(r"\s*\[([^\]]+)\]\s*$", work)
        if not match:
            break
        token = match.group(1).strip()
        trailing_tokens.append(token)
        bracket_tokens.append(token)
        work = work[: match.start()]
    # Brackets in the middle still carry metadata; keep a copy for hints.
    bracket_tokens.extend(m.group(1).strip() for m in _BRACKET_RE.finditer(work))

    hint_text = " ".join([original, *bracket_tokens])
    resolution_hint = ""
    res_match = _RESOLUTION_RE.search(hint_text)
    if res_match:
        resolution_hint = res_match.group(1).lower()
        if resolution_hint in ("4k", "uhd", "ultra hd", "ultrahd"):
            resolution_hint = "2160p"

    video_codec_hint = ""
    codec_match = _CODEC_RE.search(hint_text)
    if codec_match:
        token = codec_match.group(1).lower().replace(".", "").replace("_", "")
        video_codec_hint = {
            "x265": "H.265", "h265": "H.265", "hevc": "H.265",
            "x264": "H.264", "h264": "H.264", "avc": "H.264",
            "av1": "AV1", "vp9": "VP9", "mpeg2": "MPEG-2",
        }.get(token, token.upper())

    # ---- season / episode -------------------------------------------------
    season: int | None = None
    episodes: list[int] = []
    is_season_pack = False

    cn_season = _CN_SEASON_RE.search(work)
    if cn_season:
        season = cn_number(cn_season.group(1))
        work = work[: cn_season.start()] + " " + work[cn_season.end():]

    match = _SEASON_EPISODE_RE.search(work)
    if match:
        season = int(match.group(1))
        episodes.append(int(match.group(2)))
        if match.group(3):
            episodes.append(int(match.group(3)))
        work = work[: match.start()] + " " + work[match.end():]
    else:
        match = _X_FORMAT_RE.search(work)
        if match:
            season = int(match.group(1))
            episodes.append(int(match.group(2)))
            work = work[: match.start()] + " " + work[match.end():]
        else:
            match = _CN_EP_RE.search(work)
            if match:
                episodes.append(cn_number(match.group(1)))
                work = work[: match.start()] + " " + work[match.end():]
            else:
                match = _ANIME_EP_RE.search(work)
                if match:
                    episodes.append(int(match.group(1)))
                    work = work[: match.start()] + " " + work[match.end():]
                else:
                    match = _EP_WORD_RE.search(work)
                    if match and not re.search(r"(?i)season", work):
                        episodes.append(int(match.group(1)))
                        work = work[: match.start()] + " " + work[match.end():]

    if not episodes:
        # A bare numeric bracket, e.g. "[01]" or "[12v2]".
        for token in bracket_tokens:
            match = re.fullmatch(r"(\d{1,3})(?:v\d+)?", token)
            if match and int(match.group(1)) <= 999:
                number = int(match.group(1))
                if not (1900 <= number <= 2099):
                    episodes.append(number)
                    break

    if not episodes:
        match = _SEASON_WORD_RE.search(work) or _CN_SEASON_RE.search(work)
        if match:
            season = int(match.group(1))
            is_season_pack = True
            work = work[: match.start()] + " " + work[match.end():]
        elif season is None:
            match = _SEASON_RE.search(work)
            if match:
                season = int(match.group(1))
                is_season_pack = True
                work = work[: match.start()] + " " + work[match.end():]

    # ---- release group ----------------------------------------------------
    match = _TRAILING_GROUP_RE.search(work)
    if match and _looks_like_group(match.group(1)):
        group = match.group(1).strip()
        work = work[: match.start()].rstrip(" ._-")
    if groups:
        group = groups[0]
    if not group:
        for token in reversed(trailing_tokens):
            if _looks_like_group(token) and not _LANG_TAG_RE.match(token):
                group = token.strip()
                break

    # ---- year -------------------------------------------------------------
    year: int | None = None
    candidates = [
        (m.start(), int(m.group(1)))
        for m in _YEAR_RE.finditer(work)
        if not re.match(r"[pi]", work[m.end(): m.end() + 1], re.IGNORECASE)
    ]
    if candidates:
        # Prefer the last year before technical metadata; titles such as
        # "1917.2019" are handled because 2019 is last.
        position, value = candidates[-1]
        before = _clean_title(work[:position])
        current_year = __import__("time").localtime().tm_year
        # A single future-looking number is usually part of the title
        # ("Blade Runner 2049"), not a release year.
        future_title = len(candidates) == 1 and value > current_year + 1
        if before and not future_title and not (
            len(candidates) == 1 and len(before) <= 2 and position <= 2
        ):
            year = value
            work = work[:position] + " " + work[position + 4:]

    if year is None:
        for token in bracket_tokens:
            for candidate in _YEAR_RE.finditer(token):
                year = int(candidate.group(1))

    # ---- title ------------------------------------------------------------
    meta = _META_RE.search(work)
    cut = meta.start() if meta else len(work)
    title = _clean_title(work[:cut])
    if not title:
        title = _clean_title(work)
    if not title:
        title = _clean_title(original)
    title = re.sub(r"(?i)\s*[-–]\s*$", "", title).strip()

    # ---- hints ------------------------------------------------------------
    source = ""
    remux = False
    lowered = hint_text.lower()
    for token, (label, is_remux) in _SOURCE_TOKENS.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", lowered):
            source = label
            remux = remux or is_remux
            if token in ("remux", "bdremux"):
                source = "BluRay"
            break
    if remux:
        source = source or "BluRay"

    hdr_hints: list[str] = []
    for match in _HDR_TOKEN_RE.finditer(hint_text):
        token = match.group(1).lower().replace(" ", "").replace("_", "").replace("-", "")
        token = token.replace(".", "")
        if token in ("dolbyvision", "dovi", "dv"):
            label = "DV"
        elif token in ("hdr10+", "hdr10plus"):
            label = "HDR10Plus"
        elif token in ("hdrvivid", "vivid"):
            label = "HDRVivid"
        elif token == "hdr10":
            label = "HDR10"
        elif token == "hlg":
            label = "HLG"
        elif token == "hdr":
            label = "HDR"
        else:
            label = token
        if label not in hdr_hints:
            hdr_hints.append(label)
    hdr_hints = [h for h in hdr_hints if h != "HDR"] + (["HDR"] if "HDR" in hdr_hints else [])

    audio_hints: list[str] = []
    for label, pattern in (
        ("Atmos", r"atmos"),
        ("DTS-X", r"dts[ ._-]?x|dtsx"),
        ("DTS-HD.MA", r"dts[ ._-]?hd[ ._-]?ma"),
        ("DTS-HD", r"dts[ ._-]?hd"),
        ("TrueHD", r"truehd|mlp[ ._-]?fba"),
        ("DDP", r"ddp|dd\+|eac3"),
        ("DD", r"(?<![a-z])ac3(?![a-z])"),
        ("AAC", r"(?<![a-z])aac(?![a-z])"),
        ("FLAC", r"(?<![a-z])flac(?![a-z])"),
        ("PCM", r"lpcm|(?<![a-z])pcm(?![a-z])"),
        ("AudioVivid", r"audio[ ._-]?vivid|avs3|av3a"),
        ("Opus", r"(?<![a-z])opus(?![a-z])"),
    ):
        if re.search(pattern, hint_text, re.IGNORECASE) and label not in audio_hints:
            audio_hints.append(label)

    edition = ""
    match = _EDITION_RE.search(hint_text)
    if match:
        edition = re.sub(r"[._]", " ", match.group(1)).strip().title()
        edition = edition.replace("Imax", "IMAX").replace("Directors", "Director's")

    fps_hint = ""
    match = _FPS_RE.search(hint_text)
    if match:
        fps_hint = match.group(1).replace(",", ".")

    media_type = "tv" if (episodes or season is not None) else "movie"
    confidence = 0.35
    if year:
        confidence += 0.2
    if episodes:
        confidence += 0.25
    elif is_season_pack:
        confidence += 0.12
    if source:
        confidence += 0.1
    if resolution_hint:
        confidence += 0.05
    if group:
        confidence += 0.05
    if not title:
        confidence = 0.0

    return ParsedRelease(
        raw_name=filename,
        title=title,
        title_variants=title_variants(title),
        year=year,
        season=season,
        episodes=episodes,
        episode=episodes[0] if episodes else None,
        media_type=media_type,
        source=source,
        remux=remux,
        group=group,
        edition=edition,
        resolution_hint=resolution_hint,
        video_codec_hint=video_codec_hint,
        fps_hint=fps_hint,
        hdr_hints=hdr_hints,
        audio_hints=audio_hints,
        confidence=round(confidence, 2),
        is_season_pack=is_season_pack,
        web_source=detect_web_source(filename, source=source),
    )


def version_signature(parsed: ParsedRelease) -> str:
    """Release-version fingerprint used to split multi-version seasons.

    Built from filename-parsed technical tags only (no probing), so it is
    available before any media read and stable across plan/scan passes.
    片源不参与拆分：同一剧集的 WEB-DL/HDTV 混合不值得拆成两个版本子组，
    版本只按画质维度（分辨率/编码/HDR/帧率）区分。
    """
    return "|".join([
        parsed.resolution_hint or "",
        parsed.video_codec_hint or "",
        ",".join(parsed.hdr_hints or []),
        parsed.fps_hint or "",
    ])


def version_label(parsed: ParsedRelease) -> str:
    """Short human-readable discriminator appended to a split season folder."""
    bits = [
        parsed.source or "",
        ",".join(parsed.hdr_hints or []),
        f"{parsed.fps_hint}fps" if parsed.fps_hint else "",
    ]
    return ".".join(b for b in bits if b)


# ---------------------------------------------------------------------------
# template rendering
# ---------------------------------------------------------------------------


class _SafeFormatter(string.Formatter):
    def get_value(self, key, args, kwargs):
        if isinstance(key, str):
            return kwargs.get(key, "")
        try:
            return args[key]
        except (IndexError, KeyError):
            return ""

    def format_field(self, value, format_spec):
        if value is None or value == "":
            return ""
        try:
            return format(value, format_spec)
        except (TypeError, ValueError):
            return str(value)


_OPTIONAL_RE = re.compile(r"\[([^\[\]]*)\]")


def _render_group(inner: str, context: Mapping[str, Any]) -> str:
    rendered = _SafeFormatter().vformat(inner, (), context)
    if re.search(r"\{[^{}]+\}", inner):
        probe = re.sub(r"[\s\-–._:：()（）\[\]]", "", rendered)
        if not probe:
            return ""
    return rendered


def render_template(template: str, context: Mapping[str, Any]) -> str:
    text = template
    # One level of optional [ ... ] groups is enough for naming templates.
    for _ in range(3):
        if "[" not in text:
            break
        new_text = _OPTIONAL_RE.sub(lambda m: _render_group(m.group(1), context), text)
        if new_text == text:
            break
        text = new_text
    rendered = _SafeFormatter().vformat(text, (), context)
    return clean_rendered(rendered)


def clean_rendered(value: str) -> str:
    value = value.replace("\x00", " ")
    value = re.sub(r"[\r\n\t]+", " ", value)
    value = re.sub(r"\.{2,}", ".", value)
    value = re.sub(r"\s{2,}", " ", value)
    value = re.sub(r"\(\s*\)", "", value)
    value = re.sub(r"\[\s*\]", "", value)
    value = re.sub(r"\{\s*\}", "", value)
    value = re.sub(r"\s+\.\s+", ".", value)
    value = re.sub(r"\s*-\s*-\s*", " - ", value)
    value = re.sub(r"\.\s*-", "-", value)
    value = re.sub(r"^\s*[-–._]+\s*", "", value)
    value = re.sub(r"\s*[-–._]+\s*$", "", value)
    value = re.sub(r"\s{2,}", " ", value)
    return value.strip(" .")


_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_component(value: str, max_bytes: int = 240) -> str:
    value = _FORBIDDEN.sub(" ", value)
    value = re.sub(r"\s{2,}", " ", value).strip(" .-_")
    if not value or value in (".", ".."):
        return "Untitled"
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    cut = encoded[: max_bytes - 3]
    while cut:
        try:
            text = cut.decode("utf-8")
            break
        except UnicodeDecodeError:
            cut = cut[:-1]
    else:
        return "Untitled"
    text = text.rstrip(" .-_")
    return (text + "…").strip()


# ---------------------------------------------------------------------------
# context builder
# ---------------------------------------------------------------------------


def _get(obj: Any, *path: str, default: Any = None) -> Any:
    current = obj
    for key in path:
        if current is None:
            return default
        if isinstance(current, Mapping):
            current = current.get(key)
        else:
            current = getattr(current, key, None)
    return current if current is not None else default


def _season_episode(
    season: Any, episode: Any, release: Any, forced_episodes: list[int] | None = None
) -> str:
    if not (str(season).isdigit() and str(episode).isdigit()):
        return ""
    episodes = forced_episodes or _get(release, "episodes") or [episode]
    numbers = [int(value) for value in episodes if str(value).isdigit()]
    if not numbers:
        numbers = [int(episode)]
    tag = f"S{int(season):02d}E{numbers[0]:02d}"
    if len(numbers) > 1 and numbers[-1] != numbers[0]:
        tag += f"E{numbers[-1]:02d}"
    return tag


_COMMON_FPS = (24, 25, 30, 48, 50, 60, 100, 120)


# Verbose engine codec names -> industry-standard short tags.  Applied at
# render time so probe results cached before the mapping still produce
# readable filenames without a re-probe.
_AUDIO_TAG_PATTERNS = [
    (re.compile(r"mpeg\s*audio\s*layer\s*3|layer\s*iii", re.I), "MP3"),
    (re.compile(r"mpeg\s*audio\s*layer\s*2|layer\s*ii\b", re.I), "MP2"),
    (re.compile(r"he-?aac", re.I), "AAC"),
    (re.compile(r"dolby\s*digital\s*plus", re.I), "DDP"),
    (re.compile(r"dolby\s*digital(\s*ac-3)?", re.I), "DD"),
    (re.compile(r"dts[- ]hd[ -]master\s*audio|dts[- ]hd[ -]ma", re.I), "DTS-HD.MA"),
    (re.compile(r"windows\s*media\s*audio", re.I), "WMA"),
]


def normalize_audio_label(label: Any) -> str:
    """Collapse verbose codec names in an audio label to common short tags.

    "MP2 (MPEG audio layer 2).2.0" -> "MP2.2.0"; known verbose names are
    mapped ("MPEG Audio Layer 3" -> "MP3").  Everything else is kept as is.
    """
    text = str(label or "").strip()
    if not text:
        return ""
    for pattern, tag in _AUDIO_TAG_PATTERNS:
        text = pattern.sub(tag, text)
    if "(" in text:
        text = re.sub(r"\s*\([^)]*\)", "", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def normalize_display_value(value: Any) -> str:
    """Strip parenthetical notes from engine strings used in filenames."""
    text = str(value or "").strip()
    if "(" not in text:
        return text
    return re.sub(r"\s*\([^)]*\)", "", text).strip() or text


def _fps_tag(value: Any) -> str:
    """Use a familiar integer FPS token instead of 23.976/29.97/59.94."""
    try:
        fps = float(value)
    except (TypeError, ValueError):
        return f"{value}fps" if value not in ("", None) else ""
    if fps <= 0:
        return ""
    nearest = min(_COMMON_FPS, key=lambda candidate: abs(candidate - fps))
    if abs(nearest - fps) <= 0.08 + fps * 0.002:
        return f"{nearest:g}fps"
    return f"{round(fps):g}fps"


def missing_required_fields(context: dict, media_type: str) -> list[str]:
    """Fields that must be present before a rename plan can be generated."""
    required = {
        "标题": context.get("title"),
        "年份": context.get("year"),
        "片源": context.get("source"),
        "分辨率": context.get("resolution"),
        "视频编码": context.get("video_codec_short"),
        "HDR": context.get("hdr"),
        "色深": context.get("bit_depth_tag"),
        "帧率": context.get("fps_tag"),
        "音频": context.get("audio"),
    }
    if media_type == "tv":
        required["季"] = context.get("season")
        required["集"] = context.get("episode")
    return [name for name, value in required.items() if value in (None, "")]


def build_context(
    release: Any,
    media: Any = None,
    match: Any = None,
    *,
    include_tmdb_tag: bool = True,
    overrides: dict | None = None,
    media_type: str | None = None,
    allow_release_tags: bool = False,
) -> dict[str, Any]:
    overrides = overrides or {}
    release = release or {}
    media = media or {}
    match = match or {}

    media_type = media_type or overrides.get("media_type") or _get(match, "media_type") or _get(release, "media_type") or "movie"
    # Naming fields must come from TMDB or the media probe.  The filename is
    # only used to *find* the TMDB entry (and to locate a TV episode); it must
    # never leak into the output name.
    title = overrides.get("title") or _get(match, "title") or ""
    original_title = _get(match, "original_title") or ""
    year = overrides.get("year") or _get(match, "year") or ""
    tmdb_id = overrides.get("tmdb_id") or _get(match, "tmdb_id") or ""
    imdb_id = _get(match, "imdb_id") or ""

    season = overrides.get("season")
    if season is None:
        season = _get(release, "season")
    episode = overrides.get("episode")
    if episode is None:
        episode = _get(release, "episode")
    episode_title = overrides.get("episode_title") or _get(match, "episode_title") or ""

    video = _get(media, "video") or {}
    best_audio = None
    audios = _get(media, "audios") or []
    best_index = _get(media, "best_audio_index", default=-1)
    if isinstance(best_index, int) and 0 <= best_index < len(audios):
        best_audio = audios[best_index]
    elif audios:
        best_audio = audios[0]

    resolution = _get(video, "resolution") or ""
    hdr = _get(video, "hdr") or {}
    hdr_label = (_get(hdr, "label") if hdr else "") or ("SDR" if video else "")

    dv = _get(hdr, "dolby_vision") or {}
    dv_profile = _get(dv, "profile") or ""

    audio_label = normalize_audio_label(_get(best_audio, "label") or "")

    # These are release-name concepts, not media metadata.  They are shown in
    # the UI as reference but deliberately excluded from the output name.
    source = _get(release, "source") or ""
    remux = bool(_get(release, "remux"))
    if remux and source == "BluRay":
        source = "BluRay Remux"
    group = _get(release, "group") if allow_release_tags else ""
    edition = _get(release, "edition") if allow_release_tags else ""

    platforms = _get(match, "platforms") or []
    platform_name = str(platforms[0]).strip() if platforms else ""
    if platform_name:
        from .models import WebSource
        web = WebSource(
            key=f"tmdb-{re.sub(r'[^A-Za-z0-9]+', '', platform_name).lower()}",
            name=platform_name,
            token=re.sub(r"[^A-Za-z0-9]+", "", platform_name).upper() or platform_name,
            confidence=1.0, method="tmdb",
            evidence=[f"TMDB network: {platform_name}"],
        )
    else:
        web = None

    fps = _get(video, "fps_text") or ""
    video_codec = normalize_display_value(_get(video, "codec") or "")
    video_short = normalize_display_value(_get(video, "codec_short") or "")
    bit_depth = _get(video, "bit_depth") or ""
    width = _get(video, "width") or ""
    height = _get(video, "height") or ""
    container = _get(media, "container") or ""
    audio_codec = normalize_audio_label(_get(best_audio, "codec") or "")
    audio_channels = _get(best_audio, "channel_layout") or ""
    audio_lang = _get(best_audio, "language") or ""
    if _get(media, "audio_vivid") and not any(
        _get(track, "audio_vivid") for track in audios
    ):
        audio_label = "Audio Vivid"
        audio_codec = "AVS3"
        audio_channels = ""

    genres = _get(match, "genres") or []
    origin_country = _get(match, "origin_country") or []
    production_countries = _get(match, "production_countries") or []
    original_language = _get(match, "original_language") or ""

    season = int(season) if str(season).strip().isdigit() else (season or "")
    episode = int(episode) if str(episode).strip().isdigit() else (episode or "")
    # Anime / absolute-numbered episodes often have no season at all.  Default
    # to season 1 so the SxxEyy tag is still usable; the UI lets the user fix it.
    if str(episode).isdigit() and not str(season).isdigit():
        season = 1
    year_int = int(year) if str(year).strip().isdigit() else (year or "")
    forced_episodes = None
    if overrides.get("episode") not in (None, "") and str(episode).isdigit():
        forced_episodes = [int(episode)]

    fps_value = _get(video, "fps") or _get(video, "fps_text") or ""
    fps_tag = _fps_tag(fps_value)
    bit_depth_tag = f"{bit_depth}bit" if bit_depth not in ("", None) else ""
    tmdbid_tag = (
        "{tmdbid-" + str(tmdb_id) + "}"
        if tmdb_id and include_tmdb_tag
        else ""
    )
    tmdbid_tag_folder = "{tmdbid-" + str(tmdb_id) + "}" if tmdb_id else ""
    context = {
        "title": title,
        "original_title": original_title,
        "year": year_int,
        "tmdb_id": tmdb_id,
        "tmdb_tag": f"tmdb-{tmdb_id}" if tmdb_id and include_tmdb_tag else "",
        "tmdb_tag_bracket": f"[tmdb-{tmdb_id}]" if tmdb_id and include_tmdb_tag else "",
        "tmdbid": tmdb_id,
        "tmdbid_tag": tmdbid_tag,
        "tmdbid_tag_folder": tmdbid_tag_folder,
        "video_format": resolution,
        "bit_depth_tag": bit_depth_tag,
        "fps_tag": fps_tag,
        "resource_type": source,
        "resourceType": source,
        "videoFormat": resolution,
        "videoCodec": video_short,
        "dolbyVision": dv_profile,
        "effect": normalize_display_value(_get(hdr, "display") or ""),
        "bitDepth": bit_depth_tag,
        "fps": fps,
        "audioCodec": audio_codec,
        "webSource": web.name if web else "",
        "releaseGroup": group,
        "fileExt": "",
        "seasonInt": season,
        "tmdbidTag": tmdbid_tag,
        "imdb_id": imdb_id,
        "media_type": media_type,
        "resolution": resolution,
        "width": width,
        "height": height,
        "fps": fps,
        "video_codec": video_codec,
        "video_codec_short": video_short,
        "bit_depth": bit_depth,
        "hdr": hdr_label,
        "hdr_display": normalize_display_value(_get(hdr, "display") or ""),
        "dv_profile": dv_profile,
        "audio": audio_label,
        "audio_codec": audio_codec,
        "audio_channels": audio_channels,
        "audio_lang": audio_lang,
        "source": source,
        "remux": "REMUX" if remux else "",
        "websource": "",
        "web_source": "",
        "websource_name": "",
        "websource_evidence": [],
        "group": group,
        "edition": edition,
        "season": season,
        "episode": episode,
        "episode_title": episode_title,
        "genres": genres,
        "genre_ids": _get(match, "genre_ids") or [],
        "keywords": _get(match, "keywords") or [],
        "origin_country": origin_country,
        "production_countries": production_countries,
        "original_language": original_language,
        "show_type": _get(match, "show_type") or "",
        "season_episode": _season_episode(season, episode, release, forced_episodes),
        "episode_last": (
            int(((forced_episodes or _get(release, "episodes") or [episode])[-1]))
            if str(season).isdigit() and str(episode).isdigit()
            else ""
        ),
        "container": container,
        "duration": _get(media, "duration") or "",
        "best_audio_index": best_index,
    }
    manual_map = {
        "source": ("source", "resource_type", "resourceType"),
        "resolution": ("resolution", "video_format", "videoFormat"),
        "video_codec_short": ("video_codec_short", "videoCodec"),
        "hdr": ("hdr", "effect", "hdr_display"),
        "bit_depth_tag": ("bit_depth_tag", "bitDepth"),
        "fps_tag": ("fps_tag", "fps"),
        "audio": ("audio", "audioCodec"),
    }
    for key, aliases in manual_map.items():
        value = overrides.get(key)
        if value in (None, ""):
            continue
        for alias in aliases:
            context[alias] = str(value)
    return context
