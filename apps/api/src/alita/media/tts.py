"""Optional examiner voice using a free, local text-to-speech engine (Piper).

If the voice model is not present the viva still works: questions are always
shown on screen, and the browser may read them with an on-device voice.
"""

from __future__ import annotations

import importlib.util
import io
import logging
import threading
import wave
from pathlib import Path
from typing import Any, Protocol

from alita.config import settings

log = logging.getLogger(__name__)


class TextToSpeech(Protocol):
    name: str
    voice: str

    def synthesize(self, text: str) -> bytes: ...


class PiperTTS:
    name = "piper"

    def __init__(self, voice: str, model_path: Path) -> None:
        self.voice = voice
        self._path = model_path
        self._impl: Any = None
        self._lock = threading.Lock()

    def synthesize(self, text: str) -> bytes:
        with self._lock:
            if self._impl is None:
                from piper import PiperVoice

                self._impl = PiperVoice.load(str(self._path))
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav:
                self._impl.synthesize_wav(text, wav)
            return buf.getvalue()


_engine: TextToSpeech | None = None
_resolved = False


def set_tts(engine: TextToSpeech | None) -> None:
    global _engine, _resolved
    _engine = engine
    _resolved = True


def voice_path() -> Path:
    return settings.model_dir / "piper" / f"{settings.piper_voice}.onnx"


def get_tts() -> TextToSpeech | None:
    global _engine, _resolved
    if _resolved:
        return _engine
    _resolved = True
    if settings.tts_engine in {"none", "off"}:
        return None
    path = voice_path()
    if importlib.util.find_spec("piper") is None or not path.exists():
        log.info("piper voice not available at %s; examiner voice off", path)
        return None
    _engine = PiperTTS(settings.piper_voice, path)
    return _engine


def describe() -> dict[str, Any]:
    tts = get_tts()
    if tts is None:
        return {
            "available": False,
            "engine": None,
            "voice": None,
            "label": "No server voice installed; questions are shown on screen",
        }
    return {
        "available": True,
        "engine": tts.name,
        "voice": tts.voice,
        "label": f"{tts.name} {tts.voice} · runs locally on the Alita server",
    }
