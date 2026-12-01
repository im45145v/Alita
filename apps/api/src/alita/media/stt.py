"""Speech-to-text for the video viva.

Only free, local engines are supported. The default is faster-whisper
(CTranslate2 Whisper) running on the API host's CPU; nothing is sent to a
remote or paid service. When no local engine is installed the browser may
supply an on-device Web Speech transcript, and the typed fallback keeps the
viva usable.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from alita.config import settings

log = logging.getLogger(__name__)


@dataclass
class Transcript:
    text: str
    engine: str
    model: str
    language: str | None = None
    duration_s: float | None = None
    segments: list[dict[str, Any]] = field(default_factory=list)


class SpeechToText(Protocol):
    name: str
    model: str

    def transcribe(self, path: Path) -> Transcript: ...


class FasterWhisperSTT:
    name = "faster-whisper"

    def __init__(self, model: str, download_root: Path) -> None:
        self.model = model
        self._root = download_root
        self._impl: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._impl is None:
                from faster_whisper import WhisperModel

                self._root.mkdir(parents=True, exist_ok=True)
                log.info("loading local whisper model %s", self.model)
                self._impl = WhisperModel(
                    self.model,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(self._root),
                )
            return self._impl

    def transcribe(self, path: Path) -> Transcript:
        model = self._load()
        segments, info = model.transcribe(
            str(path),
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        segs = [
            {
                "start": round(float(s.start), 2),
                "end": round(float(s.end), 2),
                "text": s.text.strip(),
            }
            for s in segments
            if s.text.strip()
        ]
        return Transcript(
            text=" ".join(s["text"] for s in segs).strip(),
            engine=self.name,
            model=self.model,
            language=getattr(info, "language", None),
            duration_s=round(float(getattr(info, "duration", 0.0)), 2),
            segments=segs,
        )


_engine: SpeechToText | None = None
_resolved = False
_override: SpeechToText | None = None


def set_stt(engine: SpeechToText | None) -> None:
    """Test hook: force a specific engine (or ``None`` for 'unavailable')."""
    global _override, _resolved, _engine
    _override = engine
    _resolved = True
    _engine = engine


def get_stt() -> SpeechToText | None:
    global _engine, _resolved
    if _resolved:
        return _override if _override is not None else _engine
    _resolved = True
    choice = settings.stt_engine
    if choice in {"none", "off", "browser"}:
        _engine = None
    elif choice in {"auto", "faster-whisper", "whisper"}:
        if importlib.util.find_spec("faster_whisper") is not None:
            _engine = FasterWhisperSTT(
                settings.whisper_model, settings.model_dir / "whisper"
            )
        else:
            log.warning("faster-whisper not installed; server STT unavailable")
            _engine = None
    else:
        log.warning("unknown STT_ENGINE %r; server STT unavailable", choice)
        _engine = None
    return _engine


def describe() -> dict[str, Any]:
    stt = get_stt()
    if stt is None:
        return {
            "available": False,
            "engine": None,
            "model": None,
            "label": "No server speech-to-text installed",
        }
    return {
        "available": True,
        "engine": stt.name,
        "model": stt.model,
        "label": f"{stt.name} {stt.model} · runs locally on the Alita server",
    }
