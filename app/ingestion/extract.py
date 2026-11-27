"""Safe text extraction for PDF, DOCX, TXT/MD and CSV documents."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import statistics
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from app.core.errors import DocumentError
from app.schemas.documents import DocumentProfile

ALLOWED_EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt", ".md": "md", ".csv": "csv"}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._\- ]+")


@dataclass
class ExtractedDocument:
    doc_id: str
    filename: str
    file_type: str
    pages: list[tuple[int | None, str]]  # (page number or None, text)
    headings: list[str] = field(default_factory=list)
    table: pd.DataFrame | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(t for _, t in self.pages)


def sanitize_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    base = _SAFE_NAME.sub("_", base).strip(" .")
    if not base:
        raise DocumentError("invalid file name")
    return base[:150]


def detect_file_type(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentError(f"unsupported file type '{ext or 'none'}'. Allowed: PDF, DOCX, TXT, MD, CSV")
    ftype = ALLOWED_EXTENSIONS[ext]
    if not data:
        raise DocumentError(f"{filename} is empty")
    # Magic-byte checks: the extension alone is not trusted.
    if ftype == "pdf" and not data.lstrip()[:5].startswith(b"%PDF"):
        raise DocumentError(f"{filename} does not look like a PDF")
    if ftype == "docx":
        if not data.startswith(b"PK"):
            raise DocumentError(f"{filename} does not look like a DOCX file")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" not in z.namelist():
                    raise DocumentError(f"{filename} is not a Word document")
                if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
                    raise DocumentError(f"{filename} expands to an unsafe size")
        except zipfile.BadZipFile as exc:
            raise DocumentError(f"{filename} is a corrupt DOCX file") from exc
    if ftype in ("txt", "md", "csv") and b"\x00" in data[:4096]:
        raise DocumentError(f"{filename} looks like a binary file, not text")
    return ftype


def extract(doc_id: str, filename: str, data: bytes) -> ExtractedDocument:
    ftype = detect_file_type(filename, data)
    try:
        if ftype == "pdf":
            doc = _extract_pdf(doc_id, filename, data)
        elif ftype == "docx":
            doc = _extract_docx(doc_id, filename, data)
        elif ftype == "csv":
            doc = _extract_csv(doc_id, filename, data)
        else:
            doc = _extract_text(doc_id, filename, data, ftype)
    except DocumentError:
        raise
    except Exception as exc:  # parser failures must not crash the pipeline
        raise DocumentError(f"could not read {filename}: {type(exc).__name__}") from exc
    if not doc.text.strip():
        raise DocumentError(f"{filename} contains no extractable text (scanned image PDF or empty file?)")
    return doc


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"-\n(\w)", r"\1", text)  # de-hyphenate line breaks
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_pdf(doc_id: str, filename: str, data: bytes) -> ExtractedDocument:
    import pymupdf

    pages: list[tuple[int | None, str]] = []
    headings: list[str] = []
    warnings: list[str] = []
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        if pdf.needs_pass:
            raise DocumentError(f"{filename} is password protected")
        sizes: list[float] = []
        page_spans: list[list[tuple[float, str, bool]]] = []
        for page in pdf:
            spans = []
            for block in page.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    line_text = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
                    if not line_text:
                        continue
                    size = max((s.get("size", 0) for s in line.get("spans", [])), default=0)
                    bold = any("bold" in s.get("font", "").lower() or (s.get("flags", 0) & 16) for s in line.get("spans", []))
                    spans.append((size, line_text, bold))
                    sizes.append(size)
            page_spans.append(spans)
        body = statistics.median(sizes) if sizes else 0
        for i, (page, spans) in enumerate(zip(pdf, page_spans), start=1):
            for size, line_text, bold in spans:
                if len(line_text) < 90 and (size > body * 1.12 or (bold and len(line_text) < 70)) and re.search(r"[A-Za-z]", line_text):
                    headings.append(line_text)
            pages.append((i, _clean(page.get_text("text"))))
    if sum(len(t) for _, t in pages) < 50 * max(1, len(pages)):
        warnings.append("very little text extracted; the PDF may be scanned images")
    return ExtractedDocument(doc_id, filename, "pdf", pages, _dedupe(headings)[:60], warnings=warnings)


def _extract_docx(doc_id: str, filename: str, data: bytes) -> ExtractedDocument:
    import docx

    d = docx.Document(io.BytesIO(data))
    lines: list[str] = []
    headings: list[str] = []
    for p in d.paragraphs:
        t = p.text.strip()
        if not t:
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading") or style == "title":
            headings.append(t)
            lines.append(f"\n## {t}\n")
        else:
            lines.append(t)
    for ti, table in enumerate(d.tables, start=1):
        rows = []
        for r in table.rows:
            cells = [c.text.strip() for c in r.cells]
            rows.append(" | ".join(cells))
        if rows:
            lines.append(f"\nTable {ti}:\n" + "\n".join(rows))
    return ExtractedDocument(doc_id, filename, "docx", [(None, _clean("\n".join(lines)))], _dedupe(headings))


def _extract_text(doc_id: str, filename: str, data: bytes, ftype: str) -> ExtractedDocument:
    text = _clean(_decode(data))
    headings = [m.group(2).strip() for m in re.finditer(r"^(#{1,4})\s+(.+)$", text, re.MULTILINE)]
    if not headings:
        headings = [ln.strip() for ln in text.splitlines() if 3 < len(ln.strip()) < 70 and (ln.strip().isupper() or re.match(r"^\d+(\.\d+)*\s+[A-Z]", ln.strip()))]
    return ExtractedDocument(doc_id, filename, ftype, [(None, text)], _dedupe(headings)[:60])


def _extract_csv(doc_id: str, filename: str, data: bytes) -> ExtractedDocument:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        sep = dialect.delimiter
    except csv.Error:
        sep = ","
    df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False, on_bad_lines="skip")
    df.columns = [str(c).strip() for c in df.columns]
    df = df.loc[:, [c for c in df.columns if c and not c.lower().startswith("unnamed")]]
    if df.empty:
        raise DocumentError(f"{filename} has no data rows")
    if len(df) > 50000:
        raise DocumentError(f"{filename} has too many rows ({len(df)}); limit is 50,000")
    rendered = "\n".join(render_row(df.columns, row) for row in df.itertuples(index=False))
    warnings = [] if len(df.columns) > 1 else ["CSV has a single column; delimiter detection may have failed"]
    return ExtractedDocument(doc_id, filename, "csv", [(None, rendered)], list(df.columns), table=df, warnings=warnings)


def render_row(columns, row) -> str:
    return "; ".join(f"{c}: {v}" for c, v in zip(columns, row) if str(v).strip())


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for i in items:
        k = i.lower()
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out


def profile(doc: ExtractedDocument, size_bytes: int, data: bytes) -> DocumentProfile:
    p = DocumentProfile(
        doc_id=doc.doc_id,
        filename=doc.filename,
        file_type=doc.file_type,  # type: ignore[arg-type]
        size_bytes=size_bytes,
        sha256=hashlib.sha256(data).hexdigest(),
        n_chars=len(doc.text),
        n_pages=len(doc.pages) if doc.file_type == "pdf" else None,
        headings=doc.headings[:40],
        preview=doc.text[:1200],
        warnings=doc.warnings,
    )
    if doc.table is not None:
        p.csv_columns = list(doc.table.columns)
        p.csv_rows = len(doc.table)
        p.csv_sample = doc.table.head(5).to_dict(orient="records")
    return p
