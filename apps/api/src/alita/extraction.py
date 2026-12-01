"""Text extraction and chunking with provenance (page / slide / section)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from typing import Any

_OOXML = "application/vnd.openxmlformats-officedocument"
ALLOWED_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": f"{_OOXML}.wordprocessingml.document",
    ".pptx": f"{_OOXML}.presentationml.presentation",
    ".md": "text/markdown",
    ".txt": "text/plain",
}


class ExtractionError(Exception):
    pass


@dataclass(frozen=True)
class Segment:
    locator: str
    text: str


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    locator: str
    text: str
    char_start: int
    char_end: int


def suffix_of(filename: str) -> str:
    match = re.search(r"(\.[A-Za-z0-9]+)$", filename)
    return match.group(1).lower() if match else ""


def _check_magic(suffix: str, data: bytes) -> None:
    if suffix == ".pdf" and not data.startswith(b"%PDF"):
        raise ExtractionError("File content is not a PDF")
    if suffix in {".docx", ".pptx"} and not data.startswith(b"PK"):
        raise ExtractionError("File content is not an Office Open XML document")


def extract_segments(filename: str, data: bytes) -> list[Segment]:
    suffix = suffix_of(filename)
    if suffix not in ALLOWED_TYPES:
        raise ExtractionError(
            "Unsupported file type. Upload PDF, DOCX, PPTX, Markdown or text."
        )
    _check_magic(suffix, data)
    try:
        if suffix == ".pdf":
            return _pdf(data)
        if suffix == ".docx":
            return _docx(data)
        if suffix == ".pptx":
            return _pptx(data)
        return _markdown(data.decode("utf-8", errors="replace"))
    except ExtractionError:
        raise
    except Exception as exc:  # parser libraries raise many types
        raise ExtractionError(f"Could not read file: {type(exc).__name__}") from exc


def _pdf(data: bytes) -> list[Segment]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    segments = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if text.strip():
            segments.append(Segment(f"p. {index}", text))
    return segments


def _run_hidden(run: Any) -> bool:
    """Hidden, white, or microscopic text a human reader cannot see."""
    font = run.font
    if font.hidden:
        return True
    if font.size is not None and font.size.pt < 2:
        return True
    color = font.color
    try:
        rgb = color.rgb if color is not None and color.type is not None else None
    except (AttributeError, ValueError):
        rgb = None
    return rgb is not None and str(rgb).upper() in {"FFFFFF", "FEFEFE", "FDFDFD"}


def _visible_text(paragraph: Any) -> tuple[str, int]:
    visible: list[str] = []
    hidden = 0
    for run in paragraph.runs:
        if _run_hidden(run):
            hidden += len(run.text.strip())
        else:
            visible.append(run.text)
    if not paragraph.runs:
        return paragraph.text, 0
    return "".join(visible), hidden


def hidden_text_chars(filename: str, data: bytes) -> int:
    """Characters excluded from evaluation because a reader can't see them."""
    if suffix_of(filename) != ".docx":
        return 0
    try:
        import docx

        document = docx.Document(io.BytesIO(data))
        return sum(_visible_text(p)[1] for p in document.paragraphs)
    except Exception:
        return 0


def _docx(data: bytes) -> list[Segment]:
    import docx

    document = docx.Document(io.BytesIO(data))
    segments: list[Segment] = []
    heading = "Introduction"
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            segments.append(Segment(f"§ {heading}"[:120], "\n\n".join(buffer)))
            buffer.clear()

    for paragraph in document.paragraphs:
        text = _visible_text(paragraph)[0].strip()
        if not text:
            continue
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        if style.lower().startswith("heading") or style.lower() == "title":
            flush()
            heading = text
            buffer.append(text)
        else:
            buffer.append(text)
    flush()
    for t_index, table in enumerate(document.tables, start=1):
        rows = [
            " | ".join(cell.text.strip() for cell in row.cells) for row in table.rows
        ]
        if rows:
            segments.append(Segment(f"Table {t_index}", "\n".join(rows)))
    return segments


def _pptx(data: bytes) -> list[Segment]:
    from pptx import Presentation

    presentation = Presentation(io.BytesIO(data))
    segments = []
    for index, slide in enumerate(presentation.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text:
                parts.append(shape.text_frame.text)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text
            if notes.strip():
                parts.append(f"Speaker notes: {notes}")
        if parts:
            segments.append(Segment(f"Slide {index}", "\n".join(parts)))
    return segments


def _markdown(text: str) -> list[Segment]:
    segments: list[Segment] = []
    heading = "Introduction"
    buffer: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        if match:
            if "".join(buffer).strip():
                segments.append(Segment(f"§ {heading}"[:120], "\n".join(buffer)))
            heading = match.group(1).strip() or heading
            buffer = [heading]
        else:
            buffer.append(line)
    if "".join(buffer).strip():
        segments.append(Segment(f"§ {heading}"[:120], "\n".join(buffer)))
    return segments


def build_chunks(
    segments: list[Segment], target_chars: int = 900
) -> tuple[str, list[Chunk]]:
    """Join segments into one canonical text and split into cited chunks."""
    full_parts: list[str] = []
    chunks: list[Chunk] = []
    cursor = 0
    for segment in segments:
        paragraphs = [
            _normalise_paragraph(p) for p in re.split(r"\n\s*\n", segment.text)
        ]
        paragraphs = [
            piece for p in paragraphs if p for piece in _split_long(p, target_chars)
        ]
        current: list[str] = []
        for paragraph in paragraphs:
            if current and sum(len(c) for c in current) + len(paragraph) > target_chars:
                cursor = _emit(chunks, full_parts, segment.locator, current, cursor)
                current = []
            current.append(paragraph)
        if current:
            cursor = _emit(chunks, full_parts, segment.locator, current, cursor)
    return "".join(full_parts), chunks


def _split_long(paragraph: str, limit: int) -> list[str]:
    """Split oversized paragraphs (common in PDFs) on sentence boundaries."""
    if len(paragraph) <= limit:
        return [paragraph]
    pieces: list[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
        if current and len(current) + len(sentence) > limit:
            pieces.append(current.strip())
            current = ""
        current += sentence + " "
    if current.strip():
        pieces.append(current.strip())
    return pieces


def _heading_like(line: str) -> bool:
    words = line.split()
    if not words or len(words) > 9 or line.endswith((".", ",", ";", "?", "!")):
        return False
    caps = sum(1 for w in words if w[:1].isupper() or not w[:1].isalpha())
    return caps / len(words) >= 0.6


def _normalise_paragraph(text: str) -> str:
    """Re-flow hard-wrapped lines; keep headings, bullets and tables separate."""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    out: list[str] = []
    prev_raw = ""
    for line in lines:
        if not line:
            continue
        separate = (
            not out
            or bool(re.match(r"^([-*•]|\d+[.)]|\|)", line))
            or out[-1].endswith((":", "|"))
            or _heading_like(line)
            or _heading_like(prev_raw)
        )
        if separate:
            out.append(line)
        else:
            joiner = "" if out[-1].endswith("-") else " "
            out[-1] = f"{out[-1]}{joiner}{line}"
        prev_raw = line
    return "\n".join(out)


def _emit(
    chunks: list[Chunk],
    full_parts: list[str],
    locator: str,
    paragraphs: list[str],
    cursor: int,
) -> int:
    text = "\n\n".join(paragraphs)
    chunks.append(Chunk(len(chunks), locator, text, cursor, cursor + len(text)))
    full_parts.append(text + "\n\n")
    return cursor + len(text) + 2
