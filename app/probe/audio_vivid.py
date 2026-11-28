"""Container-level Audio Vivid (AVS3-P3 / av3a) signatures.

We do not need to decode AVS3-P3 to identify it.  This module looks at the
container structures that are *required* to carry Audio Vivid:

* MP4/CMAF: ``av3a`` sample entry and optional ``dca3`` (CA3SpecificBox)
* Matroska: AVS3 CodecID variants
* MPEG-TS: PMT stream_type 0xD5 or Audio Vivid descriptor tag 0x2D
* raw .av3a elementary stream

This is a fallback for the cases where ffprobe does not expose the track and
MediaInfo does not print a commercial name.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class AudioVividSignature:
    detected: bool = False
    count: int = 0
    method: str = ""
    evidence: list[str] = field(default_factory=list)

    def merge(self, other: "AudioVividSignature") -> None:
        if not other.detected:
            return
        self.detected = True
        self.count = max(self.count, other.count)
        if other.method and other.method not in self.method.split("+"):
            self.method = "+".join(part for part in (self.method, other.method) if part)
        for item in other.evidence:
            if item not in self.evidence:
                self.evidence.append(item)


def _mp4(data: bytes) -> AudioVividSignature:
    if b"av3a" not in data and b"dca3" not in data:
        return AudioVividSignature()
    evidence = []
    count = data.count(b"av3a")
    if count:
        evidence.append("MP4 样本入口 av3a")
    if b"dca3" in data:
        evidence.append("MP4 CA3SpecificBox dca3")
        if not count:
            count = 1
    return AudioVividSignature(True, count or 1, "mp4", evidence)


def _matroska(data: bytes) -> AudioVividSignature:
    markers = (b"A_AVS3", b"A_AV3A", b"A_AVS3A", b"A_AVS3-P3")
    hits = [marker.decode("ascii") for marker in markers if marker in data]
    if not hits:
        return AudioVividSignature()
    count = max(data.count(marker) for marker in markers)
    return AudioVividSignature(
        True, count or 1, "matroska", [f"Matroska CodecID {hits[0]}"]
    )


def _ts_section_payload(packet: bytes) -> bytes | None:
    if len(packet) < 188 or packet[0] != 0x47:
        return None
    pusi = bool(packet[1] & 0x40)
    afc = (packet[3] >> 4) & 0x03
    offset = 4
    if afc & 0x02:
        if offset >= len(packet):
            return None
        offset += 1 + packet[offset]
    if not (afc & 0x01) or offset >= len(packet):
        return None
    payload = packet[offset:]
    if pusi:
        if not payload:
            return None
        pointer = payload[0]
        payload = payload[1 + pointer :]
    return payload


def _ts(data: bytes) -> AudioVividSignature:
    # Locate the first 188-byte sync (some captures start mid-packet).
    start = -1
    for candidate in range(min(188, max(1, len(data) - 188))):
        if data[candidate] == 0x47 and (
            len(data) <= candidate + 188 or data[candidate + 188] == 0x47
        ):
            start = candidate
            break
    if start < 0:
        return AudioVividSignature()

    pmt_pids: set[int] = set()
    for offset in range(start, len(data) - 187, 188):
        packet = data[offset : offset + 188]
        if packet[0] != 0x47:
            continue
        pid = ((packet[1] & 0x1F) << 8) | packet[2]
        section = _ts_section_payload(packet)
        if not section or len(section) < 8:
            continue
        table_id = section[0]
        section_length = ((section[1] & 0x0F) << 8) | section[2]

        if pid == 0 and table_id == 0x00:
            end = min(len(section), 3 + section_length - 4)
            index = 8
            while index + 4 <= end:
                program = (section[index] << 8) | section[index + 1]
                pmt_pid = ((section[index + 2] & 0x1F) << 8) | section[index + 3]
                if program:
                    pmt_pids.add(pmt_pid)
                index += 4
        elif pid in pmt_pids and table_id == 0x02:
            end = min(len(section), 3 + section_length - 4)
            if end < 12:
                continue
            program_info_length = ((section[10] & 0x0F) << 8) | section[11]
            index = 12 + program_info_length
            while index + 5 <= end:
                stream_type = section[index]
                es_info_length = (
                    ((section[index + 3] & 0x0F) << 8) | section[index + 4]
                )
                descriptors = section[index + 5 : index + 5 + es_info_length]
                if stream_type == 0xD5:
                    return AudioVividSignature(
                        True, 1, "mpegts", ["MPEG-TS PMT stream_type 0xD5 (Audio Vivid)"]
                    )
                descriptor_index = 0
                while descriptor_index + 2 <= len(descriptors):
                    tag = descriptors[descriptor_index]
                    length = descriptors[descriptor_index + 1]
                    if tag == 0x2D:
                        # descriptor_tag 0x2D is Audio Vivid in the UWA set
                        return AudioVividSignature(
                            True, 1, "mpegts",
                            ["MPEG-TS Audio Vivid descriptor tag 0x2D"],
                        )
                    descriptor_index += 2 + length
                index += 5 + es_info_length

    return AudioVividSignature()


def detect_audio_vivid_bytes(
    data: bytes, filename: str = "", tail: bytes = b""
) -> AudioVividSignature:
    if data and data[0] == 0x47:
        return _ts(data)
    lower = filename.lower()
    if lower.endswith(".av3a"):
        return AudioVividSignature(True, 1, "raw", ["AV3A elementary stream (.av3a)"])
    if data.startswith(b"\x1aE\xdf\xa3"):
        return _matroska(data)
    if b"ftyp" in data[:32] or lower.endswith((".mp4", ".mov", ".m4v", ".m4a")):
        result = _mp4(data + tail)
        return result
    # Unknown container: a conservative MP4/AV3A marker scan.
    return _mp4(data + tail)


def scan_audio_vivid(path: str, read_mb: int = 4) -> AudioVividSignature:
    limit = max(1, int(read_mb)) * 1024 * 1024
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            head = handle.read(limit)
            tail = b""
            if size > limit:
                handle.seek(max(0, size - limit))
                tail = handle.read(limit)
    except OSError:
        return AudioVividSignature()
    return detect_audio_vivid_bytes(head, os.path.basename(path), tail)
