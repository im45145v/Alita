"""Measurable signals from a recorded viva answer.

Only things we can actually measure locally are reported:

* ``speech_seconds`` – audio energy above the noise floor (no ML).
* ``face_visible_ratio`` – share of sampled frames (≈1 per second) in which
  OpenCV's bundled Haar frontal-face detector finds a face. This is a coarse
  presence check, *not* identity verification or proctoring, and it is only
  reported when OpenCV is installed (``face_checked``).
* Where in the clip to look: ``silence_from_s``/``silence_to_s`` (longest
  stretch with almost no speech energy), ``face_missing_from_s``/
  ``face_missing_to_s`` (longest run of sampled frames with no face) and
  ``static_from_s``/``static_to_s`` (longest run of frames that barely
  change). Each pair is worked out by a pure function below from the
  per-second or per-frame values, so it can be tested without PyAV/OpenCV.
  Face and still stretches end no later than the video stream; when frame
  sampling stopped at its cap before the clip ended, a stretch still open
  at the cap is recorded with a start and no end (``None``), because where
  it really ends was never looked at.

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
# Fewest frames sampled per clip. Longer answers (per-student extra time)
# raise the cap to cover the answer's own time limit, see face_sample_cap.
MAX_FACE_SAMPLES = 240
# Frames sampled beyond the answer's time limit: a recording can run a
# little past the limit before the browser stops it.
FACE_SAMPLE_SLACK = 15
# Mean absolute change (0-255 grey levels, 64x48 thumbnails) between frames
# sampled ~1 s apart. Real webcams sit well above 1.0 from noise + movement.
STATIC_FRAME_CHANGE = 0.4
# A second with less speech energy than this counts as silent.
SILENT_SECOND_SPEECH_S = 0.2
# Shorter quiet or still stretches are ordinary pauses and are not recorded.
MIN_STRETCH_S = 2.0

# (start, end) in seconds. The end is None when the stretch was still open
# where analysis stopped looking, so its true end is unknown.
Stretch = tuple[float, float | None]


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def face_sample_cap(max_answer_seconds: float | None = None) -> int:
    """How many frames (about one per second) to sample: enough for the
    longest answer this student may record, never fewer than
    MAX_FACE_SAMPLES."""
    if not max_answer_seconds or max_answer_seconds <= 0:
        return MAX_FACE_SAMPLES
    wanted = math.ceil(max_answer_seconds / FACE_SAMPLE_EVERY_S) + FACE_SAMPLE_SLACK
    return max(MAX_FACE_SAMPLES, wanted)


def analyse_recording(
    path: Path, max_answer_seconds: float | None = None
) -> dict[str, Any]:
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
        "silence_from_s": None,
        "silence_to_s": None,
        "static_from_s": None,
        "static_to_s": None,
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
            _faces(path, out, face_sample_cap(max_answer_seconds))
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
    is_voiced = db > threshold
    voiced = int(is_voiced.sum())
    out["speech_seconds"] = round(voiced * WINDOW_S, 2)
    quiet = longest_silence(
        speech_per_second([bool(v) for v in is_voiced]), out["duration_s"]
    )
    if quiet is not None:
        out["silence_from_s"], out["silence_to_s"] = quiet
    peak = float(db.max())
    out["peak_dbfs"] = round(peak, 1) if math.isfinite(peak) else None


def _seconds_of(value: Any, unit: Any) -> float | None:
    """A PyAV duration (in ``unit`` seconds) as seconds, or None."""
    try:
        seconds = float(value * unit)
    except (TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def video_length(
    stream_s: float | None,
    container_s: float | None,
    last_frame_s: float | None,
    audio_s: float | None,
) -> float | None:
    """Best known length of the video, for capping where a face or still
    stretch ends: the video stream's own duration, else the container's,
    else the last decoded frame (only when every frame was decoded), else
    the audio length. None when nothing is known."""
    for value in (stream_s, container_s, last_frame_s, audio_s):
        if value is not None and value > 0:
            return float(value)
    return None


def _faces(path: Path, out: dict[str, Any], max_samples: int) -> None:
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
    times: list[float] = []
    next_t = 0.0
    prev: Any = None
    changes: list[float] = []
    cut_short = False
    last_frame = 0.0
    with av.open(str(path)) as container:
        if not container.streams.video:
            return
        stream = container.streams.video[0]
        stream_s = _seconds_of(stream.duration, stream.time_base)
        container_s = _seconds_of(container.duration, 1 / av.time_base)
        for frame in container.decode(video=0):
            t = float(frame.time or 0.0)
            last_frame = max(last_frame, t)
            if t + 1e-6 < next_t:
                continue
            if sampled >= max_samples:
                cut_short = True  # the clip goes on past the last sample
                break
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
            times.append(t)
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
    length = video_length(
        stream_s,
        container_s,
        None if cut_short else last_frame,
        out.get("duration_s"),
    )
    if sampled:
        out["face_checked"] = True
        out["frames_sampled"] = sampled
        out["face_visible_ratio"] = round(with_face / sampled, 2)
        out["multiple_faces_frames"] = multi
        gap = longest_absence(presence, length, cut_short=cut_short)
        out["face_missing_from_s"] = gap[0] if gap else None
        out["face_missing_to_s"] = gap[1] if gap else None
    if len(changes) >= 2:
        out["motion_checked"] = True
        out["median_frame_change"] = round(float(np.median(changes)), 3)
        still = longest_still(times, changes, cut_short=cut_short)
        if still is not None:
            out["static_from_s"], out["static_to_s"] = still


def _end(t: float, duration: float | None, start: float) -> float | None:
    """``t`` capped at the clip length, or None when that would not be
    after ``start`` (a length that disagrees with the samples)."""
    end = round(min(t, duration) if duration else t, 2)
    return end if end > start else None


def speech_per_second(voiced: list[bool], window_s: float = WINDOW_S) -> list[float]:
    """Seconds of speech energy in each whole or partial second of the clip,
    from the per-window voiced/unvoiced decisions of the energy check."""
    out: list[float] = []
    for i, v in enumerate(voiced):
        second = int(i * window_s + 1e-9)
        while len(out) <= second:
            out.append(0.0)
        if v:
            out[second] += window_s
    return [round(x, 3) for x in out]


def longest_silence(
    per_second: list[float],
    duration: float | None = None,
    min_speech_s: float = SILENT_SECOND_SPEECH_S,
    min_len_s: float = MIN_STRETCH_S,
) -> Stretch | None:
    """Start and end second of the longest run of seconds with (almost) no
    speech energy. None when no quiet run lasts ``min_len_s``."""
    best: Stretch | None = None
    start: int | None = None
    for i, speech in enumerate([*per_second, float("inf")]):
        if speech < min_speech_s:
            if start is None:
                start = i
            continue
        if start is not None:
            end = _end(float(i), duration, float(start))
            if end is not None and end - start >= min_len_s:
                if best is None or end - start > _length(best):
                    best = (float(start), end)
            start = None
    return best


def _length(span: Stretch) -> float:
    return (span[1] if span[1] is not None else span[0]) - span[0]


def longest_absence(
    presence: list[tuple[float, bool]],
    duration: float | None = None,
    step: float = FACE_SAMPLE_EVERY_S,
    cut_short: bool = False,
) -> Stretch | None:
    """Start and end time of the longest run of sampled frames with no face.
    The run ends at the next frame with a face, or one sampling step after
    its last frame (capped at the clip length ``duration``). When sampling
    stopped before the clip ended (``cut_short``), a run still open at the
    last sample has no known end (None). None when every sampled frame had
    a face."""
    best: Stretch | None = None
    best_len = 0
    start: int | None = None
    for i, (_, seen) in enumerate([*presence, (0.0, True)]):
        if not seen:
            if start is None:
                start = i
            continue
        if start is not None:
            if i - start > best_len:
                begin = round(presence[start][0], 2)
                end: float | None
                if i < len(presence):
                    end = _end(presence[i][0], duration, begin)
                elif cut_short:
                    end = None
                else:
                    end = _end(presence[-1][0] + step, duration, begin)
                best_len = i - start
                best = (begin, end)
            start = None
    return best


def longest_absence_start(presence: list[tuple[float, bool]]) -> float | None:
    """Start time of the longest run of sampled frames with no face, so a
    reviewer can jump to it. None when a face was found in every sample."""
    gap = longest_absence(presence)
    return gap[0] if gap else None


def longest_still(
    times: list[float],
    changes: list[float],
    threshold: float = STATIC_FRAME_CHANGE,
    min_len_s: float = MIN_STRETCH_S,
    cut_short: bool = False,
) -> Stretch | None:
    """Start and end time of the longest run of sampled frames that barely
    change. ``changes[i]`` is the change between the frames sampled at
    ``times[i]`` and ``times[i + 1]``. When sampling stopped before the clip
    ended (``cut_short``), a run still open at the last sample has no known
    end (None); its length so far still counts. None when no still run
    lasts ``min_len_s``."""
    best: Stretch | None = None
    start: int | None = None
    n = min(len(changes), len(times) - 1)
    for i in range(n + 1):
        still = i < n and changes[i] < threshold
        if still:
            if start is None:
                start = i
            continue
        if start is not None:
            begin, last = round(times[start], 2), round(times[i], 2)
            if last - begin >= min_len_s and (
                best is None or last - begin > _length(best)
            ):
                open_at_cap = cut_short and i == n
                best = (begin, None if open_at_cap else last)
            start = None
    return best


def silence_raised_flag(signals: dict[str, Any]) -> bool:
    """Whether the audio energy check (not only speech-to-text hearing no
    words) found almost no speech, so the longest silent stretch is what
    the "no speech" flag is about."""
    speech = signals.get("speech_seconds")
    if isinstance(speech, bool) or not isinstance(speech, int | float):
        return False
    return speech < MIN_SPEECH_SECONDS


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
