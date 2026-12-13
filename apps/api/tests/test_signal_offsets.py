"""Where in the clip a viva signal points: the longest silent stretch, the
longest stretch with no face and the longest still stretch, worked out from
per-second and per-frame values (no PyAV or OpenCV needed), and carried
into the faculty review flags as a start and end time."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from alita.media import signals
from alita.media.signals import (
    MAX_FACE_SAMPLES,
    face_sample_cap,
    longest_absence,
    longest_silence,
    longest_still,
    silence_raised_flag,
    speech_per_second,
    video_length,
)
from alita.models import InterviewTurn
from alita.viva_review import interview_flags

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _answer(media: dict[str, Any], seq: int = 2) -> InterviewTurn:
    return InterviewTurn(
        sequence=seq,
        speaker="student",
        content="x",
        meta={"media": media},
        created_at=T0,
    )


def test_speech_per_second_groups_energy_windows() -> None:
    # 0.25 s windows: second 0 has two voiced windows, second 1 none, and
    # the clip ends partway through second 2.
    voiced = [True, False, True, False, False, False, False, False, True]
    assert speech_per_second(voiced, window_s=0.25) == [0.5, 0.0, 0.25]
    assert speech_per_second([]) == []


def test_longest_silence_finds_the_longest_quiet_run() -> None:
    per_second = [1.0, 0.0, 0.0, 0.9, 0.1, 0.0, 0.05, 0.0, 0.8]
    # Seconds 4 to 7 are quiet (under 0.2 s of speech each): 4.0 to 8.0.
    assert longest_silence(per_second) == (4.0, 8.0)
    # A quiet run up to the end stops at the measured clip length.
    assert longest_silence([1.0, 0.0, 0.0, 0.0], duration=3.4) == (1.0, 3.4)
    # Whole clip silent.
    assert longest_silence([0.0] * 5, duration=4.6) == (0.0, 4.6)


def test_short_pauses_and_steady_speech_give_no_stretch() -> None:
    assert longest_silence([0.9, 0.0, 0.8, 0.0, 0.7]) is None
    assert longest_silence([0.6] * 10) is None
    assert longest_silence([]) is None


def test_longest_absence_gives_start_and_end() -> None:
    seen = [(0.0, True), (1.0, False), (2.0, True), (3.0, False), (4.0, False)]
    # The run from 3 s reaches the last sample: it ends one step later,
    # capped at the clip length.
    assert longest_absence(seen) == (3.0, 5.0)
    assert longest_absence(seen, duration=4.5) == (3.0, 4.5)
    middle = [(0.0, True), (1.0, False), (2.0, False), (3.0, False), (4.0, True)]
    assert longest_absence(middle) == (1.0, 4.0)
    assert longest_absence([(0.0, True), (1.0, True)]) is None
    assert longest_absence([]) is None


def test_longest_still_needs_frames_that_barely_change() -> None:
    times = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    changes = [3.1, 0.1, 0.2, 0.05, 2.5, 0.1]  # between consecutive samples
    assert longest_still(times, changes) == (1.0, 4.0)
    # A still run up to the last sample ends at that sample.
    assert longest_still([0.0, 1.0, 2.0, 3.0], [2.0, 0.1, 0.1]) == (1.0, 3.0)
    # One still pair (about a second) is an ordinary pause, not a stretch.
    assert longest_still(times, [3.0, 0.1, 3.0, 3.0, 3.0, 3.0]) is None
    assert longest_still([], []) is None


def test_a_run_open_when_sampling_stopped_has_no_end() -> None:
    # Sampling hit its cap at 239 s with the face still missing since 200 s:
    # where that stretch really ends was never looked at.
    seen = [(float(t), t < 200) for t in range(240)]
    assert longest_absence(seen, duration=300.0, cut_short=True) == (200.0, None)
    # Sampled to the end of the clip: it ends a step after the last sample.
    assert longest_absence(seen, duration=300.0) == (200.0, 240.0)
    # A gap that closed before the cap keeps its end.
    closed = [(0.0, True), (1.0, False), (2.0, False), (3.0, True), (4.0, True)]
    assert longest_absence(closed, cut_short=True) == (1.0, 3.0)

    times = [float(t) for t in range(240)]
    changes = [3.0] * 100 + [0.1] * 139  # still from 100 s to the cap
    assert longest_still(times, changes, cut_short=True) == (100.0, None)
    assert longest_still(times, changes) == (100.0, 239.0)


def test_face_sampling_covers_the_longest_allowed_answer() -> None:
    assert face_sample_cap(None) == MAX_FACE_SAMPLES
    assert face_sample_cap(180) == MAX_FACE_SAMPLES
    # Twice a 180 s cap (the largest extra-time accommodation): one sample a
    # second for all 360 s plus a little slack.
    assert face_sample_cap(360) >= 361


def test_face_and_still_ends_are_capped_at_the_video_not_the_audio() -> None:
    # The video stream's own length wins over the container and the audio.
    assert video_length(30.0, 31.0, 29.0, 12.0) == 30.0
    assert video_length(None, 31.0, 29.0, 12.0) == 31.0
    # No stream or container length: the last decoded frame, then audio.
    assert video_length(None, None, 29.0, 12.0) == 29.0
    assert video_length(None, None, None, 12.0) == 12.0
    assert video_length(None, None, None, None) is None
    # A length shorter than the start never gives an end before the start.
    seen = [(0.0, True), (10.0, False), (11.0, False)]
    assert longest_absence(seen, duration=5.0) == (10.0, None)
    assert longest_absence(seen, duration=10.0) == (10.0, None)
    assert longest_absence(seen, duration=11.5) == (10.0, 11.5)


def test_without_media_libraries_nothing_is_guessed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(signals, "_has", lambda module: False)
    clip = tmp_path / "a.webm"
    clip.write_bytes(b"\x1a\x45\xdf\xa3" + b"\0" * 64)
    out = signals.analyse_recording(clip)
    assert "not analysed" in out["note"]
    for key in ("silence_from_s", "silence_to_s", "static_from_s", "static_to_s"):
        assert out[key] is None
    assert out.get("face_missing_from_s") is None


def test_review_flags_carry_the_measured_stretch() -> None:
    media = {
        "mode": "video",
        "storage_key": "k.webm",
        "flags": ["no_speech_detected", "face_not_visible", "video_static"],
        "signals": {
            "speech_seconds": 0.4,
            "silence_from_s": 42.0,
            "silence_to_s": 70.0,
            "face_missing_from_s": 3.0,
            "face_missing_to_s": 9.5,
            "static_from_s": 12.0,
            "static_to_s": 30.0,
        },
    }
    flags = interview_flags([_answer(media)])
    assert [(f["code"], f["offset_s"], f["offset_end_s"]) for f in flags] == [
        ("no_speech_detected", 42.0, 70.0),
        ("face_not_visible", 3.0, 9.5),
        ("video_static", 12.0, 30.0),
    ]


def test_no_words_in_a_clip_with_sound_gives_no_silence_range() -> None:
    # Speech-to-text heard no words, but the clip had 40 s of sound: the
    # longest pause is not what "no speech" is about.
    signals_heard = {
        "speech_seconds": 40.0,
        "silence_from_s": 12.0,
        "silence_to_s": 15.0,
    }
    media = {
        "mode": "video",
        "storage_key": "k.webm",
        "flags": ["no_speech_detected"],
        "signals": signals_heard,
    }
    flag = interview_flags([_answer(media)])[0]
    assert (flag["offset_s"], flag["offset_end_s"]) == (None, None)
    assert not silence_raised_flag(signals_heard)
    assert silence_raised_flag({"speech_seconds": 0.0})
    assert not silence_raised_flag({})
    assert not silence_raised_flag({"speech_seconds": True})


def test_old_answers_without_end_times_still_jump() -> None:
    # Analysed before end times were stored: start only, or nothing at all.
    old = {
        "mode": "video",
        "storage_key": "k.webm",
        "flags": ["no_speech_detected", "face_not_visible", "check_code_not_heard"],
        "signals": {"face_checked": True, "face_missing_from_s": 4.5},
    }
    flags = interview_flags([_answer(old)])
    assert [(f["code"], f["offset_s"], f["offset_end_s"]) for f in flags] == [
        ("no_speech_detected", None, None),
        ("face_not_visible", 4.5, None),
        ("check_code_not_heard", 0.0, None),
    ]


def test_no_clip_or_bad_values_give_no_moment() -> None:
    gone = {
        "mode": "video",
        "flags": ["no_speech_detected"],
        "signals": {"silence_from_s": 1.0, "silence_to_s": 5.0},
    }
    assert interview_flags([_answer(gone)])[0]["offset_s"] is None
    odd = {
        "mode": "video",
        "storage_key": "k.webm",
        "flags": ["no_speech_detected", "video_static"],
        "signals": {
            "silence_from_s": "soon",
            "silence_to_s": 5.0,
            "static_from_s": 8.0,
            "static_to_s": 8.0,  # not after the start: shown as a moment
        },
    }
    flags = interview_flags([_answer(odd)])
    assert [(f["offset_s"], f["offset_end_s"]) for f in flags] == [
        (None, None),
        (8.0, None),
    ]
