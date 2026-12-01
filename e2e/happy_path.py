"""Browser walk-through of the MVP happy path, capturing screenshots.

Requires a running stack (web on :5173) with the demo seed, plus
`pip install playwright` and a Chrome/Chromium binary.

    python e2e/happy_path.py --base http://localhost:5173 --out ../alita-demo
"""

import argparse
import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "samples" / "term-project-kulhad.pdf"

ANSWERS = [
    "Honestly it was a good topic.",  # deliberately thin -> triggers a follow-up probe
    "I chose it because during my summer internship the founders of a chai start-up "
    "were debating Tier-2 expansion. I interviewed 11 kirana owners in Ranchi and "
    "realised the real question was whether quick commerce economics work at a ₹349 "
    "order value, so I reframed the problem around break-even within 4 quarters.",
    "The 41% comes from our own survey of 212 respondents that I designed and ran at "
    "two malls and three office parks from 14 to 28 September. I removed 19 incomplete "
    "responses and validated switching intent with a regression on price premium (-0.38).",
    "Porter's Five Forces changed my recommendation: buyer power was high because "
    "switching costs are near zero, so I decided discounts would not build habit and "
    "we moved to subscription packs. It misses platform dependence, so I added the "
    "commission sensitivity.",
    "The strongest counter-argument is commission creep from 18% to 25%; contribution "
    "margin then falls to 14% and break-even rises to 15,200 orders. I would reverse "
    "the plan if repeat purchase stays below 32% after the 3-month pilot.",
    "If CAC rose 20% to about ₹216, payback moves from 2.6 to 3.1 orders; I computed "
    "this in my model and the plan holds, but Phase 3 slips by one quarter.",
    "I built the unit economics model and ran the survey myself; a classmate helped "
    "with PESTEL. I used an AI tool only to proof-read the summary. I would redo the "
    "sampling because malls over-represent higher-income buyers.",
    "The growth lead owns the first 90 days with a ₹38 lakh budget; the KPI is repeat "
    "rate above 32% by month 3, and an early warning is CAC above ₹220 for two weeks.",
]


def shot(page: Page, out: Path, name: str, full: bool = True) -> None:
    page.wait_for_timeout(400)
    page.screenshot(path=str(out / f"{name}.png"), full_page=full)
    print("screenshot", name)


def login(page: Page, base: str, who: str) -> None:
    page.goto(f"{base}/#/")
    page.get_by_role("button", name=who).click()
    expect(page.get_by_role("button", name="Sign out")).to_be_visible()


def logout(page: Page) -> None:
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()


def run(base: str, out: Path, chrome: str | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    title = "Capstone: Pricing strategy for a quick-commerce brand"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome) if chrome else p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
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
        expect(page.get_by_text("Your AI viva is ready")).to_be_visible(timeout=20000)
        shot(page, out, "06-student-submitted")
        page.get_by_role("button", name="Start viva").click()
        composer = page.get_by_placeholder("Type your answer…")
        for i, answer in enumerate(ANSWERS):
            if page.get_by_text("Viva complete.").is_visible():
                break
            expect(composer).to_be_enabled()
            composer.fill(answer)
            page.get_by_role("button", name="Send answer").click()
            page.wait_for_timeout(500)
            if i == 1:
                shot(page, out, "07-viva-adaptive-followup")
        expect(page.get_by_text("Viva complete.")).to_be_visible()
        shot(page, out, "08-viva-complete")
        logout(page)

        # Faculty reviews evidence, overrides one criterion and releases.
        login(page, base, "Prof. Ananya Rao")
        page.get_by_role("link", name=title).click()
        shot(page, out, "09-faculty-roster")
        page.get_by_role("link", name="Review").first.click()
        expect(page.get_by_text("AI recommendation, not a grade.")).to_be_visible()
        shot(page, out, "10-faculty-review")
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
