"""Best-effort detection of the streaming platform behind a WEB release.

There is no platform field inside a video bitstream.  The reliable signals are
release naming conventions (``NF``, ``AMZN``, ``YOUKU``...), an accompanying
NFO, and occasionally container metadata (copyright / service / encoder tags).
This module combines them, keeps the evidence, and never guesses silently.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Iterable

from .models import WebSource


@dataclass(frozen=True)
class Platform:
    key: str
    name: str
    token: str
    tokens: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    priority: int = 50


# Strong, user-facing platforms first.  Short/ambiguous aliases are marked as
# weak and only accepted on a WEB release.
PLATFORMS: tuple[Platform, ...] = (
    Platform("netflix", "Netflix", "NF", ("NF", "NETFLIX"), ("netflix",), ("netflix.com",), 100),
    Platform("amazon", "Amazon Prime Video", "AMZN", ("AMZN", "AMAZON", "PRIMEVIDEO"),
             ("amazon prime video", "prime video", "amazon prime", "amazon"), ("primevideo.com", "amazon.com"), 98),
    Platform("disney", "Disney+", "DSNP", ("DSNP", "DISNEYPLUS", "DISNEY"),
             ("disney+", "disney plus", "disneyplus"), ("disneyplus.com",), 96),
    Platform("max", "HBO Max / Max", "HMAX", ("HMAX", "HBOMAX", "HBO"),
             ("hbo max",), ("max.com", "hbomax.com"), 94),
    Platform("appletv", "Apple TV+", "ATVP", ("ATVP", "APPLETV"),
             ("apple tv+", "apple tv plus", "appletv+"), ("tv.apple.com",), 92),
    Platform("itunes", "iTunes", "iT", ("iT", "ITUNES"), ("itunes",), ("itunes.apple.com",), 90),
    Platform("youku", "Youku", "YOUKU", ("YOUKU", "YK", "优酷"),
             ("youku", "优酷"), ("youku.com",), 88),
    Platform("wetv", "WeTV", "WETV", ("WETV",), ("wetv", "we tv"), ("wetv.vip",), 87),
    Platform("tencent", "Tencent Video", "TENCENT", ("TENCENT", "TX", "腾讯", "腾讯视频"),
             ("tencent video", "tencent", "腾讯视频", "腾讯"), ("v.qq.com", "qq.com"), 86),
    Platform("iqiyi", "iQIYI", "IQIYI", ("IQIYI", "IQ", "爱奇艺"),
             ("iqiyi", "爱奇艺"), ("iqiyi.com",), 85),
    Platform("mgtv", "Mango TV", "MGTV", ("MGTV", "MANGO", "芒果TV", "芒果"),
             ("mango tv", "mgtv", "芒果tv", "芒果"), ("mgtv.com",), 84),
    Platform("bilibili", "Bilibili", "BILIBILI", ("BILIBILI", "B站", "哔哩哔哩"),
             ("bilibili", "哔哩哔哩", "b站"), ("bilibili.com", "acfun.cn"), 83),
    Platform("baha", "Bahamut Anime", "BAHA", ("BAHA", "BAHAG", "巴哈"),
             ("bahamut", "baha", "巴哈姆特"), ("ani.gamer.com.tw", "gamer.com.tw"), 82),
    Platform("crunchyroll", "Crunchyroll", "CR", ("CR", "CRUNCHYROLL"),
             ("crunchyroll",), ("crunchyroll.com",), 81),
    Platform("hulu", "Hulu", "HULU", ("HULU",), ("hulu",), ("hulu.com", "hulu.jp"), 80),
    Platform("peacock", "Peacock", "PCOK", ("PCOK", "PEACOCK"), ("peacock",), ("peacocktv.com",), 78),
    Platform("paramount", "Paramount+", "PARAMOUNT", ("PARAMOUNT", "PMTP"),
             ("paramount+", "paramount plus"), ("paramountplus.com",), 77),
    Platform("viu", "Viu", "VIU", ("VIU",), ("viu",), ("viu.com",), 76),
    Platform("viki", "Rakuten Viki", "VIKI", ("VIKI",), ("viki", "rakuten viki"), ("viki.com",), 75),
    Platform("abema", "ABEMA", "ABEMA", ("ABEMA",), ("abema", "abema tv"), ("abema.tv",), 74),
    Platform("unext", "U-NEXT", "UNEXT", ("UNEXT",), ("u next", "u-next", "unext"), ("unext.jp",), 73),
    Platform("dmm", "DMM TV", "DMM", ("DMM",), ("dmm tv", "dmm"), ("dmm.com", "dmm.co.jp"), 72),
    Platform("telasa", "TELASA", "TELASA", ("TELASA",), ("telasa",), ("telasa.jp",), 71),
    Platform("paravi", "Paravi", "PARAVI", ("PARAVI",), ("paravi",), ("paravi.jp",), 70),
    Platform("lemino", "Lemino", "LEMINO", ("LEMINO",), ("lemino",), ("lemino.docomo.ne.jp",), 69),
    Platform("wowow", "WOWOW", "WOWOW", ("WOWOW",), ("wowow",), ("wowow.co.jp",), 68),
    Platform("hami", "Hami Video", "HAMI", ("HAMI",), ("hami video", "hami"), ("hamivideo.hinet.net",), 67),
    Platform("kktv", "KKTV", "KKTV", ("KKTV",), ("kktv",), ("kktv.me",), 66),
    Platform("litv", "LiTV", "LITV", ("LITV",), ("litv",), ("litv.tv",), 65),
    Platform("myvideo", "myVideo", "MYVIDEO", ("MYVIDEO",), ("myvideo",), ("myvideo.net.tw",), 64),
    Platform("friday", "Friday Video", "FRIDAY", ("FRIDAY",), ("friday影音", "friday"), ("friday.tw",), 63),
    Platform("catchplay", "CATCHPLAY+", "CATCHPLAY", ("CATCHPLAY",), ("catchplay+", "catchplay"), ("catchplay.com",), 62),
    Platform("mytv", "myTV SUPER", "MYTV", ("MYTV",), ("mytv super", "mytv"), ("mytvsuper.com",), 61),
    Platform("tvb", "TVB", "TVB", ("TVB",), ("tvb",), ("tvb.com",), 60),
    Platform("viutv", "ViuTV", "VIUTV", ("VIUTV",), ("viutv",), ("viutv.com",), 60),
    Platform("linetv", "LINE TV", "LINETV", ("LINETV",), ("line tv",), ("linetv.tw",), 59),
    Platform("nowtv", "Now TV", "NOWTV", ("NOWTV",), ("now tv", "nowtv"), ("nowtv.hk", "nowtv.com"), 59),
    Platform("stan", "Stan", "STAN", ("STAN",), ("stan",), ("stan.com.au",), 58),
    Platform("crave", "Crave", "CRAVE", ("CRAVE",), ("crave",), ("crave.ca",), 57),
    Platform("cbc", "CBC Gem", "CBC", ("CBC",), ("cbc gem", "cbc"), ("cbc.ca",), 56),
    Platform("sky", "Sky", "SKY", ("SKY",), ("sky go", "sky"), ("sky.com",), 55),
    Platform("sonyliv", "SonyLIV", "SONYLIV", ("SONYLIV",), ("sonyliv",), ("sonyliv.com",), 54),
    Platform("zee5", "ZEE5", "ZEE5", ("ZEE5",), ("zee5",), ("zee5.com",), 53),
    Platform("hotstar", "Disney+ Hotstar", "HOTSTAR", ("HOTSTAR",),
             ("hotstar", "disney+ hotstar"), ("hotstar.com",), 52),
    Platform("jiocinema", "JioCinema", "JIOCINEMA", ("JIOCINEMA",), ("jiocinema",), ("jiocinema.com",), 51),
    Platform("mubi", "MUBI", "MUBI", ("MUBI",), ("mubi",), ("mubi.com",), 50),
    Platform("shudder", "Shudder", "SHUDDER", ("SHUDDER",), ("shudder",), ("shudder.com",), 49),
    Platform("amc", "AMC+", "AMC", ("AMC",), ("amc+", "amc plus"), ("amcplus.com",), 48),
    Platform("starz", "STARZ", "STARZ", ("STARZ",), ("starz",), ("starz.com",), 47),
    Platform("showtime", "Showtime", "SHOWTIME", ("SHOWTIME",), ("showtime",), ("showtime.com",), 46),
    Platform("tving", "TVING", "TVING", ("TVING",), ("tving",), ("tving.com",), 45),
    Platform("wavve", "Wavve", "WAVVE", ("WAVVE",), ("wavve",), ("wavve.com",), 44),
    Platform("kocowa", "KOCOWA", "KOCOWA", ("KOCOWA",), ("kocowa",), ("kocowa.com",), 43),
    Platform("coupang", "Coupang Play", "COUPANG", ("COUPANG",),
             ("coupang play", "coupang"), ("coupangplay.com",), 42),
    Platform("naver", "Naver", "NAVER", ("NAVER",), ("naver",), ("naver.com",), 41),
    Platform("kakao", "Kakao TV", "KAKAO", ("KAKAO",), ("kakao tv", "kakao"), ("kakao.com",), 40),
    Platform("nhk", "NHK", "NHK", ("NHK",), ("nhk",), ("nhk.or.jp",), 39),
    Platform("fuji", "Fuji TV", "FUJI", ("FUJI",), ("fuji tv", "fujitv"), ("fujitv.co.jp",), 38),
    Platform("tbs", "TBS", "TBS", ("TBS",), ("tbs",), ("tbs.co.jp",), 37),
    Platform("migu", "Migu Video", "MIGU", ("MIGU", "咪咕"), ("migu video", "migu", "咪咕视频"), ("miguvideo.com",), 36),
    Platform("cctv", "CCTV", "CCTV", ("CCTV", "央视"), ("cctv", "央视"), ("cctv.com",), 35),
    Platform("sohu", "Sohu Video", "SOHU", ("SOHU", "搜狐"), ("sohu", "搜狐视频"), ("sohu.com",), 34),
    Platform("pptv", "PPTV", "PPTV", ("PPTV",), ("pptv",), ("pptv.com",), 33),
    Platform("1905", "1905 Movie", "1905", ("1905",), ("1905电影网",), ("1905.com",), 32),
    Platform("youtube", "YouTube", "YT", ("YOUTUBE", "YT"), ("youtube",), ("youtube.com", "youtu.be"), 31),
    Platform("tubi", "Tubi", "TUBI", ("TUBI",), ("tubi",), ("tubi.tv",), 30),
    Platform("pluto", "Pluto TV", "PLUTO", ("PLUTO",), ("pluto tv", "pluto"), ("pluto.tv",), 29),
    Platform("roku", "The Roku Channel", "ROKU", ("ROKU",),
             ("roku channel", "the roku channel"), ("therokuchannel.roku.com",), 28),
    Platform("freevee", "Freevee", "FREEVEE", ("FREEVEE",), ("freevee",), ("freevee.com",), 27),
    Platform("hidive", "HIDIVE", "HIDIVE", ("HIDIVE",), ("hidive",), ("hidive.com",), 26),
    Platform("adn", "Anime Digital Network", "ADN", ("ADN",),
             ("anime digital network",), ("animedigitalnetwork.fr",), 25),
    Platform("vrv", "VRV", "VRV", ("VRV",), ("vrv",), ("vrv.co",), 24),
    Platform("niconico", "niconico", "NICONICO", ("NICONICO",), ("niconico", "niconico动画"),
             ("nicovideo.jp",), 23),
)

# Aliases that are also normal English words.  Only accept them on a WEB
# release (or when they carry a domain in an NFO).
WEAK_TOKENS = {
    "STAN", "SKY", "TBS", "AMC", "CBC", "NAVER", "KAKAO", "HBO",
    "iT", "IT", "CR", "IQ", "YK", "TX", "QQ", "DMM", "NHK", "FUJI", "CCTV", "1905",
}
WEAK_NAMES = {
    "stan", "sky", "tbs", "amc", "cbc", "naver", "kakao", "dmm",
    "fuji", "nhk", "cctv", "hbo",
}
CASE_SENSITIVE_TOKENS = {
    "NF", "iT", "CR", "YK", "IQ", "TX", "QQ", "HBO", "AMC", "CBC", "SKY",
    "STAN", "TBS", "NAVER", "KAKAO", "DMM", "NHK", "FUJI", "CCTV", "1905",
}

_WEB_RE = re.compile(r"(?i)(web[ ._-]?(dl|rip)|webdl|webrip)")
_NON_WEB_RE = re.compile(
    r"(?i)(blu-?ray|bdrip|brrip|remux|hdtv|dvdrip|hdrip|dvd|sdtv|tvrip|uhd blu)"
)
_META_KEYS = {
    "encoder", "encoded_by", "encoded_application", "writing_application",
    "writing_library", "encoded_library", "copyright", "comment", "description",
    "publisher", "distributed_by", "service_name", "network", "networkname",
    "source", "original_source", "url", "website", "purl", "label",
}
_DEFAULT_NFO_LIMIT = 262144


def _normalize(value: str) -> str:
    value = (value or "").casefold()
    value = re.sub(r"[\-_.\s_\[\](){}]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _tokenize(filename: str) -> list[str]:
    stem = os.path.splitext(os.path.basename(filename))[0]
    stem = re.sub(r"[\[\](){}]", " ", stem)
    return [token for token in re.split(r"[.\s_\-–—]+", stem) if token]


def _token_equals(token: str, alias: str) -> bool:
    if alias in CASE_SENSITIVE_TOKENS:
        return token == alias
    return token.casefold() == alias.casefold()


def _add(
    found: list[tuple[Platform, float, str, str, str]], platform: Platform,
    confidence: float, method: str, evidence: str, observed: str = "",
) -> None:
    found.append((platform, confidence, method, evidence, observed))


def _match_filename(filename: str, webish: bool) -> list[tuple[Platform, float, str, str, str]]:
    found: list[tuple[Platform, float, str, str, str]] = []
    tokens = _tokenize(filename)
    joined = _normalize(filename)
    # Keep the original case for English names while still matching separators.
    raw_joined = re.sub(r"[._\-]+", " ", filename)
    for platform in PLATFORMS:
        token_hit = False
        for alias in platform.tokens:
            for token in tokens:
                if not _token_equals(token, alias):
                    continue
                if alias in WEAK_TOKENS and not webish:
                    continue
                confidence = 0.62 if alias in WEAK_TOKENS else 0.90
                _add(found, platform, confidence, "filename", f"文件名 token: {token}", token)
                token_hit = True
                break
            if token_hit:
                break
        for name in platform.names:
            normalized_name = _normalize(name)
            if not normalized_name:
                continue
            weak_name = normalized_name in WEAK_NAMES
            if weak_name and not webish:
                continue
            pattern = r"(?<![a-z0-9])" + re.escape(normalized_name) + r"(?![a-z0-9])"
            match = re.search(pattern, joined)
            if match:
                raw_match = re.search(re.escape(normalized_name), raw_joined, re.I)
                observed = raw_match.group(0) if raw_match else name
                _add(found, platform, 0.65 if weak_name else 0.95, "filename", f"文件名: {observed}", observed)
                break
    return found


def _match_text(
    text: str, method: str, base_confidence: float, domain_confidence: float
) -> list[tuple[Platform, float, str, str, str]]:
    found: list[tuple[Platform, float, str, str, str]] = []
    if not text:
        return found
    lowered = text.casefold()
    joined = _normalize(text)
    for platform in PLATFORMS:
        for domain in platform.domains:
            if domain.casefold() in lowered:
                _add(found, platform, domain_confidence, method, f"{method} 域名: {domain}")
                break
        for name in platform.names:
            normalized_name = _normalize(name)
            if not normalized_name:
                continue
            pattern = r"(?<![a-z0-9])" + re.escape(normalized_name) + r"(?![a-z0-9])"
            match = re.search(pattern, joined)
            if match:
                raw_match = re.search(re.escape(normalized_name), text, re.I)
                observed = raw_match.group(0) if raw_match else name
                _add(found, platform, base_confidence, method, f"{method} 名称: {observed}", observed)
                break
    return found


def _pick(found: list[tuple[Platform, float, str, str, str]]) -> WebSource | None:
    if not found:
        return None
    grouped: dict[str, list[tuple[Platform, float, str, str, str]]] = {}
    for item in found:
        grouped.setdefault(item[0].key, []).append(item)
    best_key = max(
        grouped,
        key=lambda key: (
            max(item[1] for item in grouped[key]),
            grouped[key][0][0].priority,
        ),
    )
    items = grouped[best_key]
    platform = items[0][0]
    best_item = max(items, key=lambda item: item[1])
    observed = best_item[4].strip()
    has_cjk = bool(re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", observed))
    is_domain = bool(re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", observed, re.I))
    display_name = observed if observed and not has_cjk and not is_domain else platform.name
    confidence = max(item[1] for item in items)
    if len({item[2] for item in items}) > 1:
        confidence = min(0.99, confidence + 0.02)
    methods: list[str] = []
    evidence: list[str] = []
    for item in items:
        if item[2] not in methods:
            methods.append(item[2])
        if item[3] not in evidence:
            evidence.append(item[3])
    return WebSource(
        key=platform.key,
        name=display_name,
        token=platform.token,
        confidence=round(confidence, 2),
        method="+".join(methods),
        evidence=evidence[:8],
    )


def detect_web_source(
    filename: str,
    *,
    nfo_text: str = "",
    metadata_texts: Iterable[str] = (),
    source: str = "",
) -> WebSource | None:
    """Detect a platform from filename / NFO / container metadata.

    ``source`` is the already parsed release source (WEB-DL/BluRay).  If it is
    clearly a disc/broadcast source we return ``None`` instead of labelling it
    with a platform that merely appeared in the movie title.
    """
    webish = bool(_WEB_RE.search(filename))
    if source:
        if source in ("WEB-DL", "WEBRip"):
            webish = True
        elif source not in ("", "WEB-DL", "WEBRip"):
            return None
    elif _NON_WEB_RE.search(filename) and not webish:
        return None

    found = _match_filename(filename, webish)
    if nfo_text:
        found.extend(_match_text(nfo_text, "nfo", 0.92, 0.98))
    metadata = "\n".join(str(value) for value in metadata_texts if value)
    if metadata:
        found.extend(_match_text(metadata, "metadata", 0.80, 0.90))
    return _pick(found)


def resolve_web_source(value: str | None) -> WebSource | None:
    """Resolve a manual override (token/name/domain) to a WebSource."""
    text = (value or "").strip()
    if not text:
        return None
    key = text.casefold()
    normalized = _normalize(text)
    is_ascii = text.isascii()
    is_domain = bool(re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", text, re.I))
    for platform in PLATFORMS:
        names = {_normalize(name) for name in platform.names}
        if key in (platform.key.casefold(), platform.name.casefold(), platform.token.casefold()) or normalized in names:
            display = text if is_ascii and not is_domain else platform.name
            return WebSource(
                key=platform.key, name=display, token=platform.token,
                confidence=1.0, method="manual", evidence=[f"手动指定: {text}"],
            )
        if key in {domain.casefold() for domain in platform.domains}:
            return WebSource(
                key=platform.key, name=platform.name, token=platform.token,
                confidence=1.0, method="manual", evidence=[f"手动指定: {text}"],
            )
    token = re.sub(r"[^A-Za-z0-9+._-]", "", text)
    if not token:
        return None
    return WebSource(
        key=token.casefold(), name=text, token=token, confidence=1.0,
        method="manual", evidence=[f"手动指定: {text}"],
    )


def best_web_source(first: Any, second: Any = None) -> WebSource | None:
    """Merge two detections, preferring the more confident one."""
    a = first if isinstance(first, WebSource) else WebSource.from_dict(first)
    b = second if isinstance(second, WebSource) else WebSource.from_dict(second)
    if a is not None and not a.key:
        a = None
    if b is not None and not b.key:
        b = None
    if a is None:
        return b
    if b is None:
        return a
    if a.key == b.key:
        evidence = list(dict.fromkeys(a.evidence + b.evidence))[:8]
        methods = list(dict.fromkeys(
            [part for part in (a.method, b.method) if part]
        ))
        return WebSource(
            key=a.key, name=a.name or b.name, token=a.token or b.token,
            confidence=round(min(0.99, max(a.confidence, b.confidence) + 0.02), 2),
            method="+".join(methods), evidence=evidence,
        )
    if b.confidence > a.confidence:
        a, b = b, a
    a.evidence = list(dict.fromkeys(a.evidence + [f"另有检测: {b.name} ({b.confidence:.2f})"]))[:8]
    return a


def read_nfo(path: str, limit: int = _DEFAULT_NFO_LIMIT) -> str:
    """Read a same-stem .nfo sidecar if present (UTF-8 or GB18030)."""
    stem = os.path.splitext(path)[0]
    candidates = [stem + ".nfo", stem + ".NFO", stem + ".Nfo"]
    for candidate in candidates:
        try:
            if not os.path.isfile(candidate):
                continue
            with open(candidate, "rb") as handle:
                raw = handle.read(limit)
            for encoding in ("utf-8-sig", "gb18030"):
                try:
                    return raw.decode(encoding)
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", "replace")
        except OSError:
            continue
    return ""


def extract_metadata_texts(
    ffprobe_data: dict | None, mediainfo_data: dict | None
) -> list[str]:
    """Collect only metadata-ish tags, never codec/format fields."""
    values: list[str] = []

    def add(value: Any) -> None:
        if value is None:
            return
        text = str(value).strip()
        if text and len(text) <= 512 and text not in values:
            values.append(text)

    if ffprobe_data:
        groups = [(ffprobe_data.get("format") or {}).get("tags") or {}]
        for stream in ffprobe_data.get("streams") or []:
            groups.append(stream.get("tags") or {})
        for tags in groups:
            for key, value in tags.items():
                if str(key).casefold() in _META_KEYS:
                    add(value)

    if mediainfo_data:
        media = mediainfo_data.get("media") or {}
        tracks = media.get("track") or []
        if isinstance(tracks, dict):
            tracks = [tracks]
        for track in tracks:
            if not isinstance(track, dict):
                continue
            for key, value in track.items():
                if str(key).casefold() in _META_KEYS:
                    add(value)
    return values


def canonical_web_source(value: str | None) -> WebSource | None:
    """Resolve a detected token/key to the platform's canonical display name."""
    text = (value or "").strip()
    if not text:
        return None
    key = text.casefold()
    normalized = _normalize(text)
    for platform in PLATFORMS:
        names = {_normalize(name) for name in platform.names}
        if key in (platform.key.casefold(), platform.name.casefold(), platform.token.casefold()) or normalized in names:
            return WebSource(
                key=platform.key, name=platform.name, token=platform.token,
                confidence=1.0, method="detected", evidence=[f"检测: {text}"],
            )
    return resolve_web_source(text)
