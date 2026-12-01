"""Synthesise the spoken viva answers used by the browser e2e run.

The box running the e2e has no human and no microphone, so the "student" is
a free local Piper voice reading scripted answers. The video track is
Chrome's built-in synthetic camera (no real face). Requires:

    pip install piper-tts
    python -m alita.media.fetch_models   # or point --voice at a .onnx file

    python e2e/make_voice_fixtures.py --voice /path/en_US-lessac-medium.onnx
"""

import argparse
import re
import wave
from pathlib import Path

from piper import PiperVoice

from viva_script import ANSWERS, INTRO

OUT = Path(__file__).parent / "fixtures"


def speakable(text: str) -> str:
    text = re.sub(r"₹\s?([\d,.]+)\s*lakh", r"\1 lakh rupees", text)
    text = re.sub(r"₹\s?([\d,.]+)", r"\1 rupees", text)
    return text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", required=True)
    args = parser.parse_args()
    voice = PiperVoice.load(args.voice)
    OUT.mkdir(exist_ok=True)
    # Each viva question shows a random 3-digit check code (digits 2-9) that
    # must be said at the start of the answer; the run plays "check code"
    # followed by the three digit clips.
    digits = {"2": "two", "3": "three", "4": "four", "5": "five", "6": "six"}
    digits |= {"7": "seven", "8": "eight", "9": "nine"}
    clips = [("intro", INTRO), ("check_code", "Check code.")]
    clips += [(f"digit_{d}", f"{w}.") for d, w in digits.items()]
    clips += [(f"answer_{i}", a) for i, a in enumerate(ANSWERS)]
    for name, text in clips:
        path = OUT / f"{name}.wav"
        with wave.open(str(path), "wb") as wav:
            voice.synthesize_wav(speakable(text), wav)
        print("wrote", path)


if __name__ == "__main__":
    main()
