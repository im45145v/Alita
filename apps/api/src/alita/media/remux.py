"""Make browser recordings seekable.

MediaRecorder writes WebM without a duration or cue index, so players show
the wrong length and cannot scrub. A stream-copy remux (no re-encode, no
quality loss) with PyAV adds both. Without PyAV the original is kept.
"""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

log = logging.getLogger(__name__)


def remux_webm(src: Path) -> bool:
    if importlib.util.find_spec("av") is None:
        return False
    import av

    tmp = src.with_suffix(".remux.webm")
    try:
        with av.open(str(src)) as inp, av.open(str(tmp), "w", format="webm") as out:
            mapping = {
                s.index: out.add_stream_from_template(s)
                for s in inp.streams
                if s.type in ("video", "audio")
            }
            if not mapping:
                return False
            for packet in inp.demux(*[inp.streams[i] for i in mapping]):
                if packet.dts is None:
                    continue
                packet.stream = mapping[packet.stream.index]
                out.mux(packet)
        tmp.replace(src)
        return True
    except Exception as exc:  # pragma: no cover - codec edge cases
        log.warning("remux failed, keeping original: %s", exc)
        tmp.unlink(missing_ok=True)
        return False
