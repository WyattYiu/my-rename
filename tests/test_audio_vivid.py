from __future__ import annotations

from app.naming import build_context
from app.probe.audio_vivid import (
    AudioVividSignature,
    detect_audio_vivid_bytes,
    scan_audio_vivid,
)
from app.probe.merge import merge_media_info


def _ffprobe(audio: bool = False):
    video = {
        "codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160,
        "pix_fmt": "yuv420p10le", "avg_frame_rate": "24/1",
        "color_transfer": "smpte2084", "color_primaries": "bt2020",
    }
    streams = [video]
    if audio:
        streams.append({
            "codec_type": "audio", "codec_name": "aac", "channels": 2,
            "channel_layout": "stereo", "tags": {"language": "eng"},
        })
    return {"streams": streams, "format": {"format_name": "matroska,webm"}}


def _mediainfo(audio: bool = False):
    tracks = [
        {"@type": "General", "Format": "Matroska"},
        {"@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160", "BitDepth": "10"},
    ]
    if audio:
        tracks.append({"@type": "Audio", "Format": "AAC", "Channels": "2", "Language": "en"})
    return {"media": {"track": tracks}}


def test_mp4_av3a_signature():
    data = b"\x00\x00\x00\x18ftypisom" + b"\x00\x00\x00\x20stsd" + b"av3a"
    result = detect_audio_vivid_bytes(data, "movie.mp4")
    assert result.detected is True
    assert result.method == "mp4"
    assert result.count >= 1
    assert "av3a" in " ".join(result.evidence)


def test_matroska_avs3_signature():
    data = b"\x1aE\xdf\xa3" + b"\x00" * 16 + b"A_AVS3"
    result = detect_audio_vivid_bytes(data, "movie.mkv")
    assert result.detected is True
    assert result.method == "matroska"
    assert "A_AVS3" in " ".join(result.evidence)


def _ts_packet(pid: int, payload: bytes, cc: int = 0) -> bytes:
    header = bytes([0x47, 0x40 | ((pid >> 8) & 0x1F), pid & 0xFF, 0x10 | (cc & 0x0F)])
    body = bytes([0]) + payload
    return (header + body).ljust(188, b"\xff")


def test_mpegts_stream_type_d5():
    # PAT: program 1 -> PMT PID 0x1000
    pat = bytes([0x00, 0xB0, 0x0D, 0x00, 0x01, 0xC1, 0x00, 0x00,
                 0x00, 0x01, 0xF0, 0x00, 0, 0, 0, 0])
    # PMT: stream_type 0xD5, elementary PID 0x0102
    pmt = bytes([0x02, 0xB0, 0x12, 0x00, 0x01, 0xC1, 0x00, 0x00,
                 0xE1, 0x01, 0xF0, 0x00,
                 0xD5, 0xE1, 0x02, 0xF0, 0x00, 0, 0, 0, 0])
    data = _ts_packet(0, pat) + _ts_packet(0x1000, pmt)
    result = detect_audio_vivid_bytes(data, "movie.ts")
    assert result.detected is True
    assert result.method == "mpegts"
    assert "0xD5" in " ".join(result.evidence)


def test_container_signature_creates_audio_track():
    info = merge_media_info(
        "/x.mp4",
        _ffprobe(audio=False),
        _mediainfo(audio=False),
        audio_signature=AudioVividSignature(
            True, 1, "mp4", ["MP4 样本入口 av3a"]
        ),
    )
    assert info.audio_vivid is True
    assert info.audio_vivid_evidence
    assert len(info.audios) == 1
    assert info.audios[0].codec == "AudioVivid"
    assert info.audios[0].label == "Audio Vivid"
    assert info.best_audio_index == 0


def test_container_signature_with_existing_aac_marks_file():
    info = merge_media_info(
        "/x.mkv",
        _ffprobe(audio=True),
        _mediainfo(audio=True),
        audio_signature=AudioVividSignature(
            True, 1, "matroska", ["Matroska CodecID A_AVS3"]
        ),
    )
    assert info.audio_vivid is True
    assert info.audios[0].codec == "AAC"
    assert any("Audio Vivid" in warning for warning in info.warnings)
    context = build_context({}, info.to_dict(), None)
    assert context["audio"] == "Audio Vivid"
    assert context["audio_codec"] == "AVS3"


def test_scan_audio_vivid_file(tmp_path):
    path = tmp_path / "x.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"av3a")
    assert scan_audio_vivid(str(path)).detected is True
