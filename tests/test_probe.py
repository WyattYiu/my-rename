from __future__ import annotations

import pytest

from app.probe.ffprobe import DeepHdr
from app.probe.merge import merge_media_info


def _ff_video(**overrides):
    video = {
        "codec_type": "video",
        "codec_name": "hevc",
        "profile": "Main 10",
        "width": 3840,
        "height": 2160,
        "pix_fmt": "yuv420p10le",
        "avg_frame_rate": "24000/1001",
        "r_frame_rate": "24000/1001",
        "color_transfer": "smpte2084",
        "color_primaries": "bt2020",
        "color_space": "bt2020nc",
        "side_data_list": [],
    }
    video.update(overrides)
    return video


def _ffprobe(video=None, audios=None):
    streams = [video or _ff_video()]
    streams.extend(audios or [])
    return {
        "streams": streams,
        "format": {"format_name": "matroska,webm", "duration": "7200.5", "bit_rate": "60000000"},
        "chapters": [{"id": 1}],
    }


def _mi(video=None, audios=None):
    tracks = [
        {"@type": "General", "Format": "Matroska", "Duration": "7200.5", "OverallBitRate": "60000000"},
        video or {
            "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
            "BitDepth": "10", "FrameRate": "23.976", "ScanType": "Progressive",
            "HDR_Format": "SMPTE ST 2086", "HDR_Format_Compatibility": "HDR10",
        },
    ]
    tracks.extend(audios or [])
    return {"media": {"track": tracks}}


def _audio(**overrides):
    data = {
        "@type": "Audio", "Format": "E-AC-3", "Channels": "6",
        "ChannelLayout": "L R C LFE Ls Rs", "Language": "en", "BitRate": "640000",
    }
    data.update(overrides)
    return data


def _ff_audio(**overrides):
    data = {
        "codec_type": "audio", "codec_name": "eac3", "channels": 6,
        "channel_layout": "5.1", "bit_rate": "640000",
        "tags": {"language": "eng"}, "disposition": {"default": 1},
    }
    data.update(overrides)
    return data


def test_h264_codec_and_short_name():
    ff = _ffprobe(video=_ff_video(codec_name="h264", profile="High", width=1920, height=1080))
    mi_video = {
        "@type": "Video", "Format": "AVC", "Format_Profile": "High",
        "Width": "1920", "Height": "1080", "BitDepth": "8",
        "HDR_Format": "SMPTE ST 2086", "HDR_Format_Compatibility": "HDR10",
        "transfer_characteristics": "PQ",
    }
    info = merge_media_info("/x.mkv", ff, _mi(video=mi_video), size=1)
    assert info.video.codec == "H.264"
    assert info.video.codec_short == "H.264"
    assert info.video.resolution == "1080p"


def test_dolby_vision_profile8_side_data():
    ff = _ffprobe(
        video=_ff_video(
            side_data_list=[
                {
                    "side_data_type": "DOVI configuration record",
                    "dv_profile": 8,
                    "dv_level": 6,
                    "dv_bl_signal_compatibility_id": 1,
                    "bl_present_flag": 1,
                    "el_present_flag": 0,
                    "rpu_present_flag": 1,
                }
            ]
        )
    )
    info = merge_media_info("/x.mkv", ff, _mi(), size=1)
    hdr = info.video.hdr
    assert hdr.label == "DV P8.HDR10"
    assert "Dolby Vision P8" in hdr.display
    assert hdr.dolby_vision.profile == 8
    assert hdr.dolby_vision.compatibility == "HDR10"
    assert hdr.dolby_vision.settings == "BL+RPU"
    assert hdr.dolby_vision.rpu_present is True
    assert hdr.dolby_vision.el_present is False


@pytest.mark.parametrize(
    "profile,settings,compat,expected",
    [
        ("dvhe.05.06", "BL+RPU", "", "DV P5"),
        ("dvhe.07.06", "BL+EL+RPU", "HDR10", "DV P7.HDR10"),
        ("dvhe.08.06", "BL+RPU", "HDR10", "DV P8.HDR10"),
    ],
)
def test_dolby_vision_from_mediainfo(profile, settings, compat, expected):
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
        "BitDepth": "10", "HDR_Format": "Dolby Vision / SMPTE ST 2086",
        "HDR_Format_Profile": profile, "HDR_Format_Settings": settings,
        "HDR_Format_Compatibility": compat, "transfer_characteristics": "PQ",
    }
    ff = _ffprobe(video=_ff_video())
    info = merge_media_info("/x.mkv", ff, _mi(video=mi_video), size=1)
    hdr = info.video.hdr
    assert hdr.label == expected
    assert hdr.dolby_vision.profile == int(profile.split(".")[1])


def test_hdr10_plus_from_mediainfo():
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
        "BitDepth": "10", "HDR_Format": "SMPTE ST 2094 App 4",
        "transfer_characteristics": "PQ",
    }
    info = merge_media_info("/x.mkv", _ffprobe(), _mi(video=mi_video), size=1)
    assert info.video.hdr.hdr10_plus is True
    assert info.video.hdr.label == "HDR10+"
    assert info.video.hdr.display == "HDR10+"


def test_hdr_vivid_from_mediainfo():
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
        "BitDepth": "10", "HDR_Format": "HDR Vivid",
        "transfer_characteristics": "HLG",
    }
    ff = _ffprobe(video=_ff_video(color_transfer="arib-std-b67"))
    info = merge_media_info("/x.mp4", ff, _mi(video=mi_video), size=1)
    assert info.video.hdr.hdr_vivid is True
    assert info.video.hdr.label == "HDR Vivid"
    assert "HDR Vivid" in info.video.hdr.display


def test_hdr_vivid_from_deep_frame_scan():
    ff = _ffprobe(video=_ff_video(color_transfer="arib-std-b67"))
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
        "BitDepth": "10", "HDR_Format": "HLG", "transfer_characteristics": "HLG",
    }
    info = merge_media_info(
        "/x.mkv", ff, _mi(video=mi_video), deep=DeepHdr(hdr_vivid=True), size=1
    )
    assert info.video.hdr.hdr_vivid is True
    assert info.video.hdr.label == "HDR Vivid"


def test_sdr():
    ff = _ffprobe(
        video=_ff_video(color_transfer="bt709", color_primaries="bt709", color_space="bt709")
    )
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "1920", "Height": "1080",
        "BitDepth": "8", "transfer_characteristics": "BT.709",
    }
    info = merge_media_info("/x.mkv", ff, _mi(video=mi_video), size=1)
    assert info.video.hdr.sdr is True
    assert info.video.hdr.label == ""


def test_truehd_atmos_and_best_track():
    ff = _ffprobe(
        audios=[
            _ff_audio(
                codec_name="truehd", channels=8, channel_layout="7.1", bit_rate="4000000",
                tags={"language": "eng", "title": "Atmos"}, disposition={"default": 1},
            ),
            _ff_audio(codec_name="aac", channels=2, channel_layout="stereo", bit_rate="192000",
                      tags={"language": "chi"}),
        ]
    )
    mi_audios = [
        _audio(Format="MLP FBA", Format_Commercial_IfAny="Dolby Atmos",
               Format_AdditionalFeatures="Dolby Atmos", Channels="8",
               ChannelLayout="L R C LFE Ls Rs Lb Rb", Language="en", Title="Atmos"),
        _audio(Format="AAC", Channels="2", ChannelLayout="L R", Language="zh", BitRate="192000"),
    ]
    info = merge_media_info("/x.mkv", ff, _mi(audios=mi_audios), size=1)
    assert len(info.audios) == 2
    best = info.best_audio
    assert best.codec == "TrueHD"
    assert best.atmos is True
    assert best.label == "TrueHD7.1.Atmos"
    assert best.channel_layout == "7.1"


def test_dts_x():
    ff = _ffprobe(
        audios=[
            _ff_audio(
                codec_name="dts", channels=8, channel_layout="7.1",
                profile="DTS-HD MA", tags={"language": "eng", "title": "DTS:X"},
            )
        ]
    )
    mi_audios = [
        _audio(Format="DTS", Format_Commercial_IfAny="DTS:X",
               Format_AdditionalFeatures="DTS:X", Channels="8",
               ChannelLayout="L R C LFE Ls Rs Lb Rb", Language="en"),
    ]
    info = merge_media_info("/x.mkv", ff, _mi(audios=mi_audios), size=1)
    audio = info.audios[0]
    assert audio.dtsx is True
    assert audio.codec == "DTS-X"
    assert audio.label == "DTS-X.7.1"


def test_audio_vivid_from_mediainfo_only():
    ff = _ffprobe(audios=[])
    mi_audios = [
        _audio(
            Format="AVS3-P3", Format_Commercial_IfAny="Audio Vivid",
            CodecID="av3a", Channels="6", ChannelLayout="L R C LFE Ls Rs",
            Language="zh", Title="菁彩声",
        )
    ]
    info = merge_media_info("/x.mp4", ff, _mi(audios=mi_audios), size=1)
    audio = info.audios[0]
    assert audio.audio_vivid is True
    assert audio.codec == "AudioVivid"
    assert audio.label == "Audio Vivid.5.1"
    assert audio.language == "zh"


def test_audio_vivid_preferred_language():
    ff = _ffprobe(
        audios=[
            _ff_audio(codec_name="truehd", channels=8, channel_layout="7.1",
                      tags={"language": "eng"}),
            _ff_audio(codec_name="aac", channels=2, channel_layout="stereo",
                      tags={"language": "chi"}),
        ]
    )
    mi_audios = [
        _audio(Format="MLP FBA", Format_Commercial_IfAny="Dolby Atmos", Channels="8",
               ChannelLayout="L R C LFE Ls Rs Lb Rb", Language="en"),
        _audio(Format="AAC", Channels="2", ChannelLayout="L R", Language="zh"),
    ]
    info = merge_media_info(
        "/x.mkv", ff, _mi(audios=mi_audios), size=1, prefer_lang="zh"
    )
    assert info.best_audio.language == "zh"


def test_resolution_1080p_for_scope_frame():
    ff = _ffprobe(video=_ff_video(width=1920, height=800, avg_frame_rate="24000/1001"))
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "1920", "Height": "800",
        "BitDepth": "10", "ScanType": "Progressive", "HDR_Format": "SMPTE ST 2086",
        "transfer_characteristics": "PQ",
    }
    info = merge_media_info("/x.mkv", ff, _mi(video=mi_video), size=1)
    assert info.video.resolution == "1080p"
    assert info.video.aspect_ratio == "2.40:1"
    assert info.video.fps_text == "23.976"


def test_dolby_vision_without_profile_uses_dv_hdr10():
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
        "BitDepth": "10", "HDR_Format": "Dolby Vision / SMPTE ST 2086",
        "HDR_Format_Compatibility": "HDR10", "transfer_characteristics": "PQ",
    }
    ff = {"streams": [{"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160}]}
    info = merge_media_info("/x.mkv", ff, {"media": {"track": [mi_video]}}, size=1)
    assert info.video.hdr.label == "DV.HDR10"


def test_dolby_vision_profile8_with_hdr10_plus():
    ff = _ffprobe(
        video=_ff_video(
            side_data_list=[{
                "side_data_type": "DOVI configuration record",
                "dv_profile": 8, "dv_level": 6,
                "dv_bl_signal_compatibility_id": 1,
                "bl_present_flag": 1, "el_present_flag": 0, "rpu_present_flag": 1,
            }],
        )
    )
    mi_video = {
        "@type": "Video", "Format": "HEVC", "Width": "3840", "Height": "2160",
        "BitDepth": "10", "HDR_Format": "Dolby Vision / SMPTE ST 2094 App 4",
        "HDR_Format_Compatibility": "HDR10", "transfer_characteristics": "PQ",
    }
    info = merge_media_info("/x.mkv", ff, _mi(video=mi_video), size=1)
    assert info.video.hdr.hdr10_plus is True
    assert info.video.hdr.label == "DV P8.HDR10+"
    assert "HDR10+" in info.video.hdr.display

def test_unknown_audio_codec_falls_back_to_short_tag():
    from app.probe.merge import _audio_codec

    codec, display, _profile, _atmos, _dtsx, _vivid = _audio_codec(
        {"codec_name": "mp2", "codec_long_name": "MP2 (MPEG audio layer 2)", "profile": "Layer 2"},
        {"Format": "MPEG Audio"},
    )
    assert codec == "MP2"
    assert display == "MP2"


def test_probe_remote_retries_with_fresh_url_on_403(monkeypatch):
    """115 直链过期（403）时自动换新直链重试一次。"""
    from app.probe import ProbeRunner
    from app.probe.ffprobe import ProbeError

    calls = []

    def fake_run(url, timeout=30, read_mb=64):
        calls.append(url)
        if url == "stale-url":
            raise ProbeError(
                'GeneralFailure("read_from_url /x.mkv error, response status code 403 Forbidden")'
            )
        return _ffprobe()

    monkeypatch.setattr("app.probe.ffprobe.run", fake_run)
    runner = ProbeRunner(cache=None, read_mb=8, read_mb_remote=8)
    refetches = []

    def refetch():
        refetches.append(True)
        return "fresh-url"

    data = runner.probe_remote("/x/剧.S01E01.mkv", "stale-url", refetch_url=refetch)
    assert calls == ["stale-url", "fresh-url"]
    assert len(refetches) == 1
    assert data["video"]["resolution"] == "2160p"


def test_probe_remote_no_refetch_raises_cleanly(monkeypatch):
    """未提供 refetch 或非 403 错误时保持原失败行为（MediaInfo 兜底也失败）。"""
    from app.probe import ProbeRunner
    from app.probe.ffprobe import ProbeError

    calls = []

    def fake_run(url, timeout=30, read_mb=64):
        calls.append(url)
        raise ProbeError("connection reset by peer")

    def fake_mi(url, timeout=30):
        raise ProbeError("mediainfo failed")

    monkeypatch.setattr("app.probe.ffprobe.run", fake_run)
    monkeypatch.setattr("app.probe.mediainfo.run", fake_mi)
    runner = ProbeRunner(cache=None, read_mb=8, read_mb_remote=8)
    with pytest.raises(ProbeError):
        runner.probe_remote("/x/f.mkv", "url", refetch_url=lambda: "new")
    assert calls == ["url"]  # 非 403 不重试


def test_probe_remote_mediainfo_fallback_on_ffprobe_failure(monkeypatch):
    """ffprobe 失败（超时/流异常）时用 MediaInfo 直读 HTTP 兜底，不再整文件判死。"""
    from app.probe import ProbeRunner
    from app.probe.ffprobe import ProbeError

    def fake_run(url, timeout=30, read_mb=64):
        raise ProbeError("ffprobe 超时（10s）")

    def fake_mi(url, timeout=30):
        assert url == "http://cd2/stream", url
        return _mi()

    monkeypatch.setattr("app.probe.ffprobe.run", fake_run)
    monkeypatch.setattr("app.probe.mediainfo.run", fake_mi)
    deep_calls = []
    monkeypatch.setattr(
        "app.probe.ffprobe.deep_hdr_scan",
        lambda url, timeout=120: deep_calls.append(url) or (_ for _ in ()).throw(AssertionError("不应触发深度扫描")),
    )
    runner = ProbeRunner(cache=None, read_mb=8, read_mb_remote=8)
    data = runner.probe_remote("/x/剧.S01E01.mkv", "http://cd2/stream")
    assert data["video"]["resolution"] == "2160p"
    # 兜底来源要写进 warnings，前端日志能看到。
    assert any("MediaInfo" in w for w in data.get("warnings", []))
    # ffprobe 已失败：不得再走深度 HDR 帧扫描（避免每文件再拖最长 70s）。
    assert deep_calls == []


def test_probe_remote_mediainfo_fallback_failure_still_raises(monkeypatch):
    """两个引擎都失败时保持失败并携带 ffprobe 原因。"""
    from app.probe import ProbeRunner
    from app.probe.ffprobe import ProbeError

    monkeypatch.setattr(
        "app.probe.ffprobe.run",
        lambda url, timeout=30, read_mb=64: (_ for _ in ()).throw(ProbeError("超时")),
    )
    monkeypatch.setattr(
        "app.probe.mediainfo.run",
        lambda url, timeout=30: (_ for _ in ()).throw(ProbeError("mediainfo failed")),
    )
    runner = ProbeRunner(cache=None, read_mb=8, read_mb_remote=8)
    with pytest.raises(ProbeError, match="CD2 远程探测失败"):
        runner.probe_remote("/x/f.mkv", "url")


def test_is_forbidden_error():
    from app.probe import is_forbidden_error

    assert is_forbidden_error('x error, response status code 403 Forbidden')
    assert not is_forbidden_error("connection reset by peer")
