"""Browser walk-through of the MVP happy path, capturing screenshots.

Requires a running stack (web on :5173) with the demo seed, plus
`pip install playwright` and a Chrome/Chromium binary.

The video viva runs for real in the browser (getUserMedia + MediaRecorder,
upload, server-side local speech-to-text). Because CI boxes have no camera
or microphone, the run uses honest fixtures:

* video: Chrome's built-in synthetic camera (``--use-fake-device-for-media-stream``),
  so there is no real face and the face-presence check will say so;
* audio: answers pre-synthesised by a local Piper voice
  (``python e2e/make_voice_fixtures.py``), mixed into the microphone track.

    python e2e/make_voice_fixtures.py --voice /path/en_US-lessac-medium.onnx
    python e2e/happy_path.py --base http://localhost:5173 --out ../alita-demo
"""

import argparse
import base64
import hashlib
import hmac
import struct
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright
from viva_script import ANSWERS

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "samples" / "term-project-kulhad.pdf"

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Replace the microphone with a WebAudio track we can feed fixture speech
# into; keep Chrome's synthetic camera as the video track.
MIC_SHIM = """
(() => {
  const md = navigator.mediaDevices;
  if (!md || !md.getUserMedia) return;
  const orig = md.getUserMedia.bind(md);
  md.getUserMedia = async (constraints) => {
    const cam = await orig({ video: constraints.video || false, audio: false });
    const ctx = new AudioContext();
    const dest = ctx.createMediaStreamDestination();
    window.__alitaSay = async (url) => {
      await ctx.resume();
      const data = await (await fetch(url)).arrayBuffer();
      const buf = await ctx.decodeAudioData(data);
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(dest);
      src.start();
      return buf.duration;
    };
    const track = dest.stream.getAudioTracks()[0];
    Object.defineProperty(track, "label", { value: "Fixture voice (Piper TTS)" });
    cam.addTrack(track);
    return cam;
  };
})();
"""



def say(page: Page, name: str) -> float:
    """Play a fixture clip into the fake microphone; returns its duration."""
    return float(page.evaluate(f"window.__alitaSay('/__fixtures/{name}.wav')"))


def shot(page: Page, out: Path, name: str, full: bool = True) -> None:
    page.wait_for_timeout(400)
    page.screenshot(path=str(out / f"{name}.png"), full_page=full)
    print("screenshot", name)


def totp_now(secret: str) -> str:
    """RFC 6238 code (SHA-1, 6 digits, 30 s), as an authenticator app."""
    key = base64.b32decode(secret.replace(" ", "") + "=" * (-len(secret.replace(" ", "")) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 1_000_000).zfill(6)


def login(page: Page, base: str, who: str) -> None:
    page.goto(f"{base}/#/")
    page.get_by_role("button", name=who).click()
    setup = page.get_by_role("heading", name="Set up two-step sign-in")
    code_step = page.get_by_role("heading", name="Two-step sign-in", exact=True)
    expect(page.get_by_role("button", name="Sign out").or_(setup).or_(code_step)).to_be_visible()
    if code_step.is_visible():
        sys.exit("The demo admin already set up two-step sign-in; reseed the demo database")
    if setup.is_visible():
        # Admins must set up an authenticator app on their first sign-in.
        page.get_by_role("button", name="Start setup").click()
        secret = page.get_by_label("Setup key").inner_text()
        page.get_by_label("Enter the 6-digit code").fill(totp_now(secret))
        page.get_by_role("button", name="Turn on two-step sign-in").click()
        expect(page.get_by_label("Recovery codes")).to_be_visible()
        page.get_by_role("button", name="I have saved my codes").click()
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()


def logout(page: Page) -> None:
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()


def run(base: str, out: Path, chrome: str | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    title = "Capstone: Pricing strategy for a quick-commerce brand"
    with sync_playwright() as p:
        missing = [n for n in ["intro", "check_code", "digit_2", "answer_0"] if not (FIXTURES / f"{n}.wav").exists()]
        if missing:
            sys.exit("Run e2e/make_voice_fixtures.py first (missing voice fixtures)")
        args = [
            "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
        ]
        browser = (
            p.chromium.launch(executable_path=chrome, args=args)
            if chrome
            else p.chromium.launch(args=args)
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            permissions=["camera", "microphone"],
        )
        context.add_init_script(MIC_SHIM)
        context.route(
            "**/__fixtures/*.wav",
            lambda route: route.fulfill(
                path=str(FIXTURES / route.request.url.rsplit("/", 1)[-1]),
                content_type="audio/wav",
            ),
        )
        page = context.new_page()
        page.on("pageerror", lambda e: print("PAGE ERROR", e, file=sys.stderr))

        page.goto(f"{base}/#/")
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        shot(page, out, "01-login", full=False)

        # Faculty creates and publishes an MBA assessment.
        login(page, base, "Prof. Ananya Rao")
        expect(page.get_by_text("Ready for your review")).to_be_visible()
        shot(page, out, "02-faculty-dashboard")
        page.get_by_role("link", name="+ New assessment").first.click()
        page.get_by_label("Type").select_option("capstone")
        page.get_by_label("Title").fill(title)
        page.get_by_label("Brief for students").fill(
            "Recommend a pricing strategy for a quick-commerce consumer brand. Include "
            "an executive summary, frameworks, quantified analysis, sensitivity and a "
            "90-day plan. A 6-question AI viva follows submission."
        )
        shot(page, out, "03-create-assessment")
        page.get_by_role("button", name="Create & publish").click()
        expect(page.get_by_role("heading", name=title)).to_be_visible()
        page.get_by_role("tab", name="Rubric").click()
        shot(page, out, "04-assessment-rubric")
        logout(page)

        # Student submits a PDF and takes the adaptive viva.
        login(page, base, "Aarav Sharma")
        shot(page, out, "05-student-home")
        page.get_by_role("link", name=title).click()
        page.get_by_test_id("file-input").set_input_files(str(PDF))
        page.get_by_role("button", name="Submit", exact=True).click()
        expect(page.get_by_text("Your video viva is ready")).to_be_visible(timeout=20000)
        shot(page, out, "06-student-submitted")
        page.get_by_role("button", name="Start video viva").click()

        # Device check: camera, mic test, consent. Required; cannot be skipped.
        expect(page.get_by_text("Before you start")).to_be_visible()
        page.get_by_role("button", name="Turn on camera & mic").click()
        expect(page.get_by_text("Self-view · not recording")).to_be_visible()
        page.get_by_role("button", name="Test microphone").click()
        say(page, "intro")
        expect(page.get_by_role("button", name="Test again")).to_be_visible(timeout=8000)
        page.get_by_role("checkbox").check()
        page.get_by_role("button", name="Test microphone").or_(
            page.get_by_role("button", name="Test again")
        ).click()
        say(page, "intro")
        page.wait_for_timeout(1500)
        shot(page, out, "17-video-viva-setup", full=False)
        expect(page.get_by_role("button", name="Test again")).to_be_visible(timeout=8000)
        page.get_by_role("button", name="Start my viva").click()

        question = page.get_by_test_id("viva-question")
        for i, _ in enumerate(ANSWERS):
            if page.get_by_text("Viva complete.").is_visible():
                break
            expect(question).to_be_visible()
            prompt = question.inner_text()
            page.get_by_role("button", name="● Record answer").click()
            expect(page.get_by_text("REC", exact=False).first).to_be_visible()
            # Say the on-screen check code first, as the student is asked to.
            code = page.get_by_test_id("check-code").locator("strong").inner_text()
            for clip in ["check_code"] + [f"digit_{d}" for d in code.split()]:
                page.wait_for_timeout(int(say(page, clip) * 1000) + 150)
            duration = say(page, f"answer_{i}")
            if i == 1:
                page.wait_for_timeout(int(min(duration, 6) * 1000))
                shot(page, out, "18-video-viva-in-progress", full=False)
                page.wait_for_timeout(int(max(0.0, duration - 6) * 1000) + 900)
            else:
                page.wait_for_timeout(int(duration * 1000) + 900)
            page.get_by_role("button", name="Finish answer").click()
            started = time.time()
            page.wait_for_function(
                """(prev) => {
                    const q = document.querySelector('[data-testid=viva-question]');
                    return document.body.innerText.includes('Viva complete.')
                      || (q && q.innerText !== prev);
                }""",
                arg=prompt,
                timeout=120000,
            )
            print(f"answer {i}: uploaded + transcribed in {time.time() - started:.1f}s")
            if i == 1:
                page.wait_for_timeout(300)
                shot(page, out, "07-video-viva-adaptive-followup", full=False)
        expect(page.get_by_text("Viva complete.")).to_be_visible()
        shot(page, out, "08-video-viva-complete", full=False)
        logout(page)

        # Faculty reviews evidence, overrides one criterion and releases.
        login(page, base, "Prof. Ananya Rao")
        # Daily job: the review queue, then jump straight to a flagged answer.
        page.get_by_role("link", name="Review queue").first.click()
        expect(page.get_by_role("heading", name="Review queue")).to_be_visible()
        row = page.get_by_test_id("queue-row").filter(has_text="Aarav Sharma").filter(
            has_text=title
        )
        expect(row).to_be_visible()
        shot(page, out, "20-review-queue")
        row.locator("a.reason-link", has_text="answer #").first.click()
        expect(page.get_by_test_id("flag-nav")).to_be_visible()
        page.get_by_role("button", name="2×").click()
        page.wait_for_function(
            "() => { const v = document.querySelector('.hl video');"
            " return v && v.playbackRate === 2; }",
            timeout=20000,
        )
        page.wait_for_timeout(1500)
        shot(page, out, "21-review-jump-to-flag", full=False)
        page.get_by_role("button", name="1×").click()
        page.locator("nav").get_by_role("link", name="Assessments").click()
        page.get_by_role("link", name=title).click()
        shot(page, out, "09-faculty-roster")
        page.get_by_role("link", name="Review", exact=True).first.click()
        expect(page.get_by_text("AI recommendation, not a grade.")).to_be_visible()
        shot(page, out, "10-faculty-review")
        # Faculty plays the recording next to the transcript and evidence.
        first_video = page.locator("video[data-testid^=recording-]").first
        expect(first_video).to_be_visible()
        page.wait_for_function(
            "() => { const v = document.querySelector('video[data-testid^=recording-]');"
            " return v && v.readyState >= 1; }",
            timeout=20000,
        )
        page.evaluate(
            "() => { const vs = document.querySelectorAll('video[data-testid^=recording-]');"
            " const v = vs[Math.min(1, vs.length - 1)];"
            " v.closest('.turn').scrollIntoView({block: 'start'}); v.currentTime = 4; }"
        )
        page.wait_for_timeout(800)
        shot(page, out, "19-faculty-playback", full=False)
        first_marks = page.get_by_label("Final marks").first
        current = float(first_marks.input_value())
        first_marks.fill(str(max(0.0, current - 1)))
        page.get_by_label("Reason for override (required, audited)").first.fill(
            "Objective is clear but the decision question should name the target price band."
        )
        page.get_by_label("Feedback to student").fill(
            "Strong, well-evidenced project and a convincing viva. Sharpen the decision "
            "question and widen the survey sample beyond malls."
        )
        page.get_by_role("button", name="Release result").click()
        expect(page.get_by_text("Released · Grade")).to_be_visible()
        shot(page, out, "11-faculty-released")
        logout(page)

        # Student sees the official result (never the raw AI recommendation).
        login(page, base, "Aarav Sharma")
        page.get_by_role("link", name=title).click()
        expect(page.get_by_text("Your result")).to_be_visible()
        shot(page, out, "12-student-result")
        logout(page)

        # Institution admin: analytics + audit trail.
        login(page, base, "Dr. Kavita Nair")
        expect(page.get_by_text("Assessment quality overview")).to_be_visible()
        shot(page, out, "13-admin-overview")
        page.get_by_role("link", name="Audit trail").click()
        expect(page.get_by_text("result.released").first).to_be_visible()
        shot(page, out, "14-admin-audit", full=False)
        browser.close()
    print("HAPPY PATH OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:5173")
    parser.add_argument("--out", default=str(ROOT.parent / "alita-demo"))
    parser.add_argument("--chrome", default=None, help="Path to a Chrome binary")
    args = parser.parse_args()
    run(args.base, Path(args.out), args.chrome)
