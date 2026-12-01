"""Build small PDFs with chosen text styles, without extra dependencies."""

import io

from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(runs: list[tuple[str, str]], background: bool = False) -> bytes:
    """runs: (style, text). style: normal | white | tiny | invisible | scaled.

    background=True paints a dark box first, so white text on it is visible.
    """
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): writer._add_object(font)}
            )
        }
    )
    ops = []
    if background:
        ops.append("0.1 0.1 0.3 rg 0 0 612 792 re f")
    y = 760
    for style, text in runs:
        for line in [text[i : i + 90] for i in range(0, len(text), 90)]:
            color = "1 1 1 rg" if style == "white" else "0 0 0 rg"
            size = 1 if style == "tiny" else 10
            mode = 3 if style == "invisible" else 0
            ops.append("q")
            if style == "scaled":  # 10 pt font shrunk to 1 pt by the matrix
                ops.append("0.1 0 0 0.1 0 0 cm")
                ops.append(f"BT /F1 10 Tf {mode} Tr {color} 400 {y * 10} Td")
            else:
                ops.append(f"BT /F1 {size} Tf {mode} Tr {color} 40 {y} Td")
            ops.append(f"({_esc(line)}) Tj ET Q")
            y -= 12
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
