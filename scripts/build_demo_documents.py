"""Render the synthetic demo source texts (demos/*/sources/*.md) into the document
formats the factory ingests (PDF and DOCX), so the demos exercise real parsers.

    python scripts/build_demo_documents.py

The texts themselves were LLM-synthesised; the prompts are in demos/*/SYNTHESIS_PROMPTS.md.
Requires the dev dependency ``reportlab`` (and python-docx, already a runtime dependency).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TARGETS = {
    "hr_assistant": {"leave_policy.md": "pdf", "attendance_and_working_hours.md": "docx", "benefits_and_conduct.md": "pdf"},
    "procurement_assistant": {"supplier_directory.md": "pdf", "procurement_policy.md": "pdf"},
}


def parse_md(text: str):
    """Yield (kind, text) with kind in {h1, h2, bullet, para}."""
    para: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            if para:
                yield "para", " ".join(para)
                para = []
            continue
        if s.startswith("# "):
            yield "h1", s[2:]
        elif s.startswith("## "):
            if para:
                yield "para", " ".join(para)
                para = []
            yield "h2", s[3:]
        elif s.startswith("- "):
            if para:
                yield "para", " ".join(para)
                para = []
            yield "bullet", s[2:]
        else:
            para.append(s)
    if para:
        yield "para", " ".join(para)


def to_pdf(md: str, out: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    story = []
    for kind, text in parse_md(md):
        safe = re.sub(r"&(?!amp;)", "&amp;", text).replace("<", "&lt;")
        if kind == "h1":
            story += [Paragraph(safe, styles["Title"]), Spacer(1, 0.3 * cm)]
        elif kind == "h2":
            story += [Spacer(1, 0.2 * cm), Paragraph(safe, styles["Heading2"])]
        elif kind == "bullet":
            story.append(Paragraph("• " + safe, styles["BodyText"]))
        else:
            story += [Paragraph(safe, styles["BodyText"]), Spacer(1, 0.15 * cm)]
    SimpleDocTemplate(str(out), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                      title=out.stem.replace("_", " ").title(), author="ForgeAI synthetic demo").build(story)


def to_docx(md: str, out: Path) -> None:
    import docx

    d = docx.Document()
    for kind, text in parse_md(md):
        if kind == "h1":
            d.add_heading(text, level=0)
        elif kind == "h2":
            d.add_heading(text, level=1)
        elif kind == "bullet":
            d.add_paragraph(text, style="List Bullet")
        else:
            d.add_paragraph(text)
    d.save(str(out))


def main() -> int:
    for demo, files in TARGETS.items():
        src_dir = ROOT / "demos" / demo / "sources"
        out_dir = ROOT / "demos" / demo / "documents"
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, fmt in files.items():
            md = (src_dir / name).read_text(encoding="utf-8")
            out = out_dir / (Path(name).stem + "." + fmt)
            (to_pdf if fmt == "pdf" else to_docx)(md, out)
            print(f"wrote {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
