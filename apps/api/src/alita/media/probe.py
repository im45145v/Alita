"""Server-side container probe for uploaded viva recordings.

Nothing the browser says about a recording (content type, duration, camera
state) is trusted. The uploaded bytes are opened with PyAV and must be a real
audio+video container with an allow-listed codec; the duration used for every
check is the one measured here.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

VIDEO_CODECS = {"vp8", "vp9", "av1", "h264", "hevc"}
AUDIO_CODECS = {"opus", "vorbis", "aac", "mp3"}
FORMATS = {"matroska", "webm", "mov", "mp4", "m4a", "3gp", "3g2", "mj2"}


class ProbeError(ValueError):
    pass


@dataclass
class Probe:
    verified: bool
    container: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "verified": self.verified,
            "container": self.container,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "duration_s": self.duration_s,
            "width": self.width,
            "height": self.height,
            "notes": self.notes,
        }


def sniff_container(data: bytes) -> str | None:
    """Magic bytes only (used when PyAV is not installed)."""
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "matroska"
    if data[4:8] == b"ftyp":
        return "mp4"
    return None


def probe(path: Path) -> Probe:
    data_head = path.read_bytes()[:16]
    sniffed = sniff_container(data_head)
    if sniffed is None:
        raise ProbeError("File is not a WebM/Matroska or MP4 video")
    if importlib.util.find_spec("av") is None:
        return Probe(
            verified=False,
            container=sniffed,
            notes=["PyAV not installed: only the file signature was checked"],
        )
    import av

    try:
        container = av.open(str(path))
    except Exception as exc:
        raise ProbeError("Recording could not be decoded") from exc
    with container:
        fmt = set((container.format.name or "").split(","))
        if not fmt & FORMATS:
            raise ProbeError(f"Unsupported container {container.format.name}")
        if not container.streams.video:
            raise ProbeError("Recording has no video track")
        if not container.streams.audio:
            raise ProbeError("Recording has no audio track")
        v = container.streams.video[0]
        a = container.streams.audio[0]
        vname = (v.codec_context.name or "").lower()
        aname = (a.codec_context.name or "").lower()
        if vname not in VIDEO_CODECS:
            raise ProbeError(f"Unsupported video codec {vname}")
        if aname not in AUDIO_CODECS:
            raise ProbeError(f"Unsupported audio codec {aname}")
        duration: float | None = None
        if container.duration:
            duration = container.duration / 1_000_000
        # MediaRecorder WebM often lacks a header duration: measure packets.
        last = 0.0
        frames = 0
        for packet in container.demux(v):
            if packet.pts is not None and packet.time_base is not None:
                last = max(last, float(packet.pts * packet.time_base))
            frames += 1
        if frames == 0:
            raise ProbeError("Recording has no video frames")
        duration = max(duration or 0.0, last)
        return Probe(
            verified=True,
            container=container.format.name,
            video_codec=vname,
            audio_codec=aname,
            duration_s=round(duration, 2),
            width=v.codec_context.width or None,
            height=v.codec_context.height or None,
        )
