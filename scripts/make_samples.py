"""Generate demo upload files (DOCX + PPTX) from the fictional sample report.

Run: python scripts/make_samples.py  (requires the API dev environment)
"""

import re
from pathlib import Path

import docx
from pptx import Presentation
from pptx.util import Inches, Pt

from alita.demo.samples import STRONG_REPORT

OUT = Path(__file__).resolve().parent.parent / "samples"
OUT.mkdir(exist_ok=True)

report = STRONG_REPORT.replace("Millet Mornings", "Kulhad Co.").replace(
    "millet snack", "ready-to-drink chai"
).replace("Millet Snack", "Ready-to-drink Chai")

sections: list[tuple[str, list[str]]] = []
for block in re.split(r"\n(?=#)", report.strip()):
    lines = block.strip().splitlines()
    heading = lines[0].lstrip("# ").strip()
    body = " ".join(line.strip() for line in lines[1:])
    paragraphs = [p.strip() for p in re.split(r"\s{2,}", body) if p.strip()]
    sections.append((heading, paragraphs or [body]))

document = docx.Document()
document.add_heading(sections[0][0], level=0)
for heading, paragraphs in sections[1:]:
    document.add_heading(heading, level=1)
    for p in paragraphs:
        document.add_paragraph(p)
document.save(OUT / "term-project-kulhad.docx")

deck = Presentation()
deck.slide_width, deck.slide_height = Inches(13.33), Inches(7.5)
for heading, paragraphs in sections:
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = heading
    frame = slide.placeholders[1].text_frame
    frame.text = paragraphs[0][:600]
    for para in frame.paragraphs:
        for run in para.runs:
            run.font.size = Pt(16)
deck.save(OUT / "term-project-kulhad.pptx")
print("wrote", sorted(p.name for p in OUT.iterdir()))
