"""Measurable signals from a recorded viva answer.

Only things we can actually measure locally are reported:

* ``speech_seconds`` – audio energy above the noise floor (no ML).
* ``face_visible_ratio`` – share of sampled frames (≈1 per second) in which
  OpenCV's bundled Haar frontal-face detector finds a face. This is a coarse
  presence check, *not* identity verification or proctoring, and it is only
  reported when OpenCV is installed (``face_checked``).

Everything is best-effort: a missing optional library yields ``None`` values
rather than invented numbers.
"""

from __future__ import annotations

import importlib.util
import logging
import math
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

WINDOW_S = 0.03
MIN_SPEECH_SECONDS = 1.0
FACE_SAMPLE_EVERY_S = 1.0
MAX_FACE_SAMPLES = 240
# Mean absolute change (0-255 grey levels, 64x48 thumbnails) between frames
# sampled ~1 s apart. Real webcams sit well above 1.0 from noise + movement.
STATIC_FRAME_CHANGE = 0.4


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def analyse_recording(path: Path) -> dict[str, Any]:
    out: dict[str, Any] = {
        "duration_s": None,
        "has_audio": None,
        "has_video": None,
        "speech_seconds": None,
        "peak_dbfs": None,
        "face_checked": False,
        "face_visible_ratio": None,
        "frames_sampled": 0,
        "multiple_faces_frames": 0,
        "motion_checked": False,
        "median_frame_change": None,
    }
    if not (_has("av") and _has("numpy")):
        out["note"] = "PyAV/numpy not installed; recording not analysed"
        return out
    try:
        _audio(path, out)
    except Exception as exc:  # pragma: no cover - codec edge cases
        log.warning("audio analysis failed: %s", exc)
    if _has("cv2"):
        try:
            _faces(path, out)
        except Exception as exc:  # pragma: no cover - codec edge cases
            log.warning("face analysis failed: %s", exc)
    return out


def _audio(path: Path, out: dict[str, Any]) -> None:
    import av
    import numpy as np

    with av.open(str(path)) as container:
        out["has_video"] = bool(container.streams.video)
        if not container.streams.audio:
            out["has_audio"] = False
            return
        out["has_audio"] = True
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        chunks: list[Any] = []
        last_t = 0.0
        for frame in container.decode(audio=0):
            if frame.time is not None:
                last_t = max(last_t, float(frame.time))
            for rs in resampler.resample(frame):
                chunks.append(rs.to_ndarray().reshape(-1))
        if not chunks:
            out["speech_seconds"] = 0.0
            return
        samples = np.concatenate(chunks).astype("float32")
    win = int(16000 * WINDOW_S)
    n = len(samples) // win
    out["duration_s"] = round(max(last_t, len(samples) / 16000), 2)
    if n == 0:
        out["speech_seconds"] = 0.0
        return
    frames = samples[: n * win].reshape(n, win)
    rms = np.sqrt((frames.astype("float64") ** 2).mean(axis=1)) + 1e-9
    db = 20 * np.log10(rms)
    floor = float(np.percentile(db, 10))
    threshold = max(-50.0, floor + 12.0)
    voiced = int((db > threshold).sum())
    out["speech_seconds"] = round(voiced * WINDOW_S, 2)
    peak = float(db.max())
    out["peak_dbfs"] = round(peak, 1) if math.isfinite(peak) else None


def _faces(path: Path, out: dict[str, Any]) -> None:
    import importlib

    import av

    cv2: Any = importlib.import_module("cv2")

    cascade = cv2.CascadeClassifier(
        str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
    )
    if cascade.empty():
        return
    import numpy as np

    sampled = with_face = multi = 0
    presence: list[tuple[float, bool]] = []
    next_t = 0.0
    prev: Any = None
    changes: list[float] = []
    with av.open(str(path)) as container:
        if not container.streams.video:
            return
        for frame in container.decode(video=0):
            t = float(frame.time or 0.0)
            if t + 1e-6 < next_t:
                continue
            next_t = t + FACE_SAMPLE_EVERY_S
            gray = frame.to_ndarray(format="gray")
            h, w = gray.shape[:2]
            if w > 480:
                scale = 480 / w
                gray = cv2.resize(gray, (480, int(h * scale)))
            small = cv2.resize(gray, (64, 48)).astype("float32")
            if prev is not None:
                changes.append(float(np.abs(small - prev).mean()))
            prev = small
            gray = cv2.equalizeHist(gray)
            faces = cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=6, minSize=(48, 48)
            )
            sampled += 1
            presence.append((t, len(faces) >= 1))
            if len(faces) >= 1:
                with_face += 1
            if len(faces) >= 2:
                multi += 1
            if sampled >= MAX_FACE_SAMPLES:
                break
    if sampled:
        out["face_checked"] = True
        out["frames_sampled"] = sampled
        out["face_visible_ratio"] = round(with_face / sampled, 2)
        out["multiple_faces_frames"] = multi
        out["face_missing_from_s"] = longest_absence_start(presence)
    if len(changes) >= 2:
        out["motion_checked"] = True
        out["median_frame_change"] = round(float(np.median(changes)), 3)


def longest_absence_start(presence: list[tuple[float, bool]]) -> float | None:
    """Start time of the longest run of sampled frames with no face, so a
    reviewer can jump to it. None when a face was found in every sample."""
    best_start: float | None = None
    best_len = run_len = 0
    run_start = 0.0
    for t, seen in presence:
        if seen:
            run_len = 0
            continue
        if run_len == 0:
            run_start = t
        run_len += 1
        if run_len > best_len:
            best_len, best_start = run_len, run_start
    return round(best_start, 2) if best_start is not None else None


def media_flags(
    signals: dict[str, Any], words: int, transcribed: bool = True
) -> list[str]:
    """Integrity flags we can justify from measured signals only.

    With a speech-to-text result, "no speech" means no intelligible words;
    without one we fall back to the audio-energy measurement.
    """
    flags: list[str] = []
    speech = signals.get("speech_seconds")
    quiet = speech is None or speech < MIN_SPEECH_SECONDS
    if words < 2 and (transcribed or quiet):
        flags.append("no_speech_detected")
    if signals.get("face_checked") and signals.get("face_visible_ratio") is not None:
        if float(signals["face_visible_ratio"]) < 0.5:
            flags.append("face_not_visible")
    if signals.get("has_video") is False:
        flags.append("no_video_track")
    # A live camera never produces pixel-identical frames for seconds on end
    # (sensor noise alone moves the mean). A still photo or frozen feed does.
    if signals.get("motion_checked") and signals.get("median_frame_change") is not None:
        if float(signals["median_frame_change"]) < STATIC_FRAME_CHANGE:
            flags.append("video_static")
    return flags
