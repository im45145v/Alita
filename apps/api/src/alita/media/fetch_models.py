"""Download the free, open-weight models used by the video viva.

    python -m alita.media.fetch_models

* Whisper ``$WHISPER_MODEL`` (default base.en, ~145 MB, MIT) for speech-to-text
* Piper voice ``$PIPER_VOICE`` (default en_US-lessac-medium, ~63 MB) for the
  optional examiner voice

Both come from public Hugging Face repositories, are cached under
``$MODEL_DIR``, and run entirely on this machine afterwards. No API keys,
no paid services. Safe to run repeatedly.
"""

import importlib.util
import logging
import sys

from alita.config import settings

log = logging.getLogger("alita.fetch_models")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    root = settings.model_dir
    root.mkdir(parents=True, exist_ok=True)
    ok = True
    if importlib.util.find_spec("faster_whisper") is None:
        log.warning("faster-whisper not installed; skipping speech-to-text model")
    else:
        from faster_whisper import WhisperModel

        try:
            WhisperModel(
                settings.whisper_model,
                device="cpu",
                compute_type="int8",
                download_root=str(root / "whisper"),
            )
            log.info("whisper %s ready in %s", settings.whisper_model, root)
        except Exception as exc:  # network or disk problems
            ok = False
            log.error("could not fetch whisper model: %s", exc)
    if importlib.util.find_spec("piper") is None:
        log.warning("piper-tts not installed; skipping examiner voice")
    else:
        from piper.download_voices import download_voice

        target = root / "piper" / f"{settings.piper_voice}.onnx"
        if target.exists():
            log.info("piper voice %s already present", settings.piper_voice)
        else:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                download_voice(settings.piper_voice, target.parent)
                log.info("piper voice %s ready", settings.piper_voice)
            except Exception as exc:
                ok = False
                log.error("could not fetch piper voice: %s", exc)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
