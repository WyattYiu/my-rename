"""Shared data models for probing, parsing, matching and renaming."""

from __future__ import annotations

import time

from dataclasses import asdict, dataclass, field
from typing import Any


def to_dict(obj: Any) -> Any:
    """Recursively convert dataclass instances to plain JSON-friendly values."""
    if hasattr(obj, "__dataclass_fields__"):
        return {k: to_dict(v) for k, v in asdict(obj).items()}
    if isinstance(obj, list):
        return [to_dict(v) for v in obj]
    if isinstance(obj, dict):
        return {k: to_dict(v) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------------------
# Technical media information
# ---------------------------------------------------------------------------


@dataclass
class DolbyVision:
    """Dolby Vision information merged from ffprobe side data and MediaInfo."""

    profile: int | None = None
    level: int | None = None
    compatibility: str = ""          # HDR10 / SDR / HLG / Blu-ray / None
    bl_compat_id: int | None = None
    bl_present: bool = False
    el_present: bool = False
    rpu_present: bool = False
    settings: str = ""               # e.g. BL+EL+RPU
    codec: str = ""                  # dvhe / dvh1 / dav1 / dva1
    raw_profile: str = ""            # e.g. dvhe.08.06

    def to_dict(self) -> dict:
        return to_dict(self)


@dataclass
class HdrInfo:
    dolby_vision: DolbyVision | None = None
    hdr10: bool = False
    hdr10_base: bool = False
    hdr10_plus: bool = False
    hlg: bool = False
    hdr_vivid: bool = False
    sdr: bool = True
    transfer: str = ""
    primaries: str = ""
    matrix: str = ""
    mastering_display: str = ""
    max_cll: int | None = None
    max_fall: int | None = None
    label: str = ""                  # compact token used by the namer
    display: str = "SDR"             # human readable badge

    def to_dict(self) -> dict:
        return to_dict(self)


@dataclass
class VideoTrack:
    codec: str = ""
    codec_short: str = ""
    profile: str = ""
    level: str = ""
    width: int = 0
    height: int = 0
    resolution: str = ""
    scan_type: str = "Progressive"
    fps: float = 0.0
    fps_text: str = ""
    fps_mode: str = ""
    bit_depth: int = 0
    pix_fmt: str = ""
    duration: float = 0.0
    aspect_ratio: str = ""
    color_range: str = ""
    color_space: str = ""
    color_transfer: str = ""
    color_primaries: str = ""
    hdr: HdrInfo = field(default_factory=HdrInfo)

    def to_dict(self) -> dict:
        return to_dict(self)


@dataclass
class AudioTrack:
    index: int = 0
    codec: str = ""
    codec_display: str = ""
    profile: str = ""
    channels: int = 0
    channel_layout: str = ""
    bitrate: int = 0
    sample_rate: int = 0
    bit_depth: int = 0
    language: str = ""
    language_raw: str = ""
    title: str = ""
    default: bool = False
    forced: bool = False
    atmos: bool = False
    dtsx: bool = False
    audio_vivid: bool = False
    vivid_evidence: str = ""
    score: float = 0.0
    label: str = ""
    is_best: bool = False

    def to_dict(self) -> dict:
        return to_dict(self)


@dataclass
class SubtitleTrack:
    index: int = 0
    codec: str = ""
    language: str = ""
    title: str = ""
    default: bool = False
    forced: bool = False

    def to_dict(self) -> dict:
        return to_dict(self)


@dataclass
class WebSource:
    """Best-effort detection of the streaming platform of a WEB release."""

    key: str = ""
    name: str = ""
    token: str = ""
    confidence: float = 0.0
    method: str = ""                 # filename / nfo / metadata / manual
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return to_dict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "WebSource | None":
        if not data:
            return None
        return cls(
            key=str(data.get("key", "")),
            name=str(data.get("name", "")),
            token=str(data.get("token", "")),
            confidence=float(data.get("confidence", 0) or 0),
            method=str(data.get("method", "")),
            evidence=[str(item) for item in (data.get("evidence") or [])],
        )


@dataclass
class MediaInfo:
    path: str = ""
    name: str = ""
    size: int = 0
    mtime: float = 0.0
    container: str = ""
    duration: float = 0.0
    overall_bitrate: int = 0
    video: VideoTrack | None = None
    audios: list[AudioTrack] = field(default_factory=list)
    subtitles: list[SubtitleTrack] = field(default_factory=list)
    chapters: int = 0
    best_audio_index: int = -1
    probe_engines: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    deep_probed: bool = False
    web_source: WebSource | None = None
    audio_vivid: bool = False
    audio_vivid_evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return to_dict(self)

    @property
    def best_audio(self) -> AudioTrack | None:
        if 0 <= self.best_audio_index < len(self.audios):
            return self.audios[self.best_audio_index]
        return self.audios[0] if self.audios else None


# ---------------------------------------------------------------------------
# Filename / release parsing
# ---------------------------------------------------------------------------


@dataclass
class ParsedRelease:
    raw_name: str = ""
    title: str = ""
    title_variants: list[str] = field(default_factory=list)
    year: int | None = None
    season: int | None = None
    episodes: list[int] = field(default_factory=list)
    episode: int | None = None
    media_type: str = "movie"        # movie / tv
    source: str = ""
    remux: bool = False
    group: str = ""
    edition: str = ""
    resolution_hint: str = ""
    video_codec_hint: str = ""
    fps_hint: str = ""
    hdr_hints: list[str] = field(default_factory=list)
    audio_hints: list[str] = field(default_factory=list)
    confidence: float = 0.0
    is_season_pack: bool = False
    web_source: WebSource | None = None

    def to_dict(self) -> dict:
        return to_dict(self)


# ---------------------------------------------------------------------------
# TMDB
# ---------------------------------------------------------------------------


@dataclass
class TMDBMatch:
    tmdb_id: int | None = None
    media_type: str = ""
    title: str = ""
    original_title: str = ""
    year: int | None = None
    score: float = 0.0
    raw_score: float = 0.0
    poster_path: str = ""
    overview: str = ""
    popularity: float = 0.0
    vote_average: float = 0.0
    episode_title: str = ""
    auto: bool = False
    imdb_id: str = ""
    genres: list[str] = field(default_factory=list)
    genre_ids: list[int] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    origin_country: list[str] = field(default_factory=list)
    production_countries: list[str] = field(default_factory=list)
    original_language: str = ""
    show_type: str = ""              # TMDB TV type: Scripted / Reality / Talk Show / ...
    platforms: list[str] = field(default_factory=list)

    @property
    def poster_url(self) -> str:
        return f"https://image.tmdb.org/t/p/w200{self.poster_path}" if self.poster_path else ""

    def to_dict(self) -> dict:
        data = to_dict(self)
        data["poster_url"] = self.poster_url
        return data


# ---------------------------------------------------------------------------
# Scan / rename plan
# ---------------------------------------------------------------------------


@dataclass
class ScanItem:
    path: str = ""
    name: str = ""
    size: int = 0
    mtime: float = 0.0
    seen_at: float = field(default_factory=time.time)
    release: ParsedRelease | None = None
    media: MediaInfo | None = None
    match: TMDBMatch | None = None
    candidates: list[TMDBMatch] = field(default_factory=list)
    proposed: str = ""
    proposed_folder: str = ""
    group_index: int = 0           # 1-based position inside the current group
    group_total: int = 0           # files discovered for the current group
    error: str = ""
    error_kind: str = ""
    match_error: str = ""

    def to_dict(self) -> dict:
        data = to_dict(self)
        if self.match is not None:
            data["match"] = self.match.to_dict()
        data["candidates"] = [match.to_dict() for match in self.candidates]
        return data


@dataclass
class RenameOp:
    kind: str = "file"               # file / sidecar / folder
    source: str = ""
    target: str = ""
    status: str = "ok"               # ok / same / conflict / missing / unsafe
    reason: str = ""
    size: int = 0

    def to_dict(self) -> dict:
        return to_dict(self)
