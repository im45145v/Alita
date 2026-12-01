"""Server-side anti-cheat helpers for the recorded video viva.

* A fresh, random spoken check code per question proves the answer was
  recorded *after* the question was shown (defeats pre-recorded clips and
  looped virtual-camera footage that cannot know the code).
* All decisions here produce measured flags for faculty; none changes marks.
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime

DIGIT_WORDS = {
    "one": "1",
    "won": "1",
    "two": "2",
    "to": "2",
    "too": "2",
    "three": "3",
    # common speech-to-text mishearings of "three" in a digit sequence
    "tree": "3",
    "free": "3",
    "pre": "3",
    "four": "4",
    "for": "4",
    "fore": "4",
    "five": "5",
    "six": "6",
    "sex": "6",
    "seven": "7",
    "eight": "8",
    "ate": "8",
    "nine": "9",
}
CODE_WINDOW_WORDS = 20
LONG_DELAY_SECONDS = 10 * 60
CLOCK_TOLERANCE_SECONDS = 3.0


def new_check_code() -> str:
    """Three distinct digits 2-9 (avoids 0/O and 1/I confusion)."""
    digits = list("23456789")
    out = []
    for _ in range(3):
        d = secrets.choice(digits)
        digits.remove(d)
        out.append(d)
    return "".join(out)


FILLER = {"check", "code", "is", "my", "the", "number", "and", "uh", "um"}


def _digit_stream(text: str, limit: int = CODE_WINDOW_WORDS) -> str:
    """Digits spoken consecutively; any other word breaks the run ('|')."""
    tokens = re.findall(r"[a-z]+|\d+", text.lower())[:limit]
    out = []
    for t in tokens:
        if t.isdigit():
            out.append(t)
        elif t in DIGIT_WORDS:
            out.append(DIGIT_WORDS[t])
        elif t not in FILLER:
            out.append("|")
    return "".join(out)


def code_heard(code: str, transcript: str) -> bool:
    return bool(code) and code in _digit_stream(transcript)


def strip_code(code: str, transcript: str) -> str:
    """Remove a leading 'check code 4 7 2' phrase before answer analysis."""
    if not code:
        return transcript
    spoken = r"[\s,.\-]*".join(
        "(?:" + "|".join([d] + [w for w, v in DIGIT_WORDS.items() if v == d]) + ")"
        for d in code
    )
    lead = r"^\W*(?:(?:my|the)\s+)?(?:check\s*)?(?:code\s*)?(?:is\s*)?[:,.]?\s*"
    pattern = rf"{lead}{spoken}[\s,.:;!\-]*"
    stripped = re.sub(pattern, "", transcript.strip(), count=1, flags=re.I)
    return stripped.strip() or transcript.strip()


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
