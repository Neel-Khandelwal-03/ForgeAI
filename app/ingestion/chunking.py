"""Chunking strategies. Parameters come from the agent definition, so the
optimizer can re-chunk a knowledge base as a targeted retrieval fix."""

from __future__ import annotations

import re

from app.ingestion.extract import ExtractedDocument, render_row
from app.schemas.agent import ChunkingConfig
from app.schemas.documents import Chunk

_SENT_SPLIT = re.compile(r"(?<=\w\w[.!?])\s+(?=[A-Z0-9(\"'])|\n+")
_HEADING_LINE = re.compile(r"^(#{1,4}\s+.+|\d+(\.\d+)*\.?\s+[A-Z][^\n]{2,80}|[A-Z][A-Z &/\-]{3,60})$")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "doc"


def chunk_document(doc: ExtractedDocument, cfg: ChunkingConfig) -> list[Chunk]:
    if doc.table is not None:
        return _chunk_table(doc, cfg)
    chunks: list[Chunk] = []
    heading_set = {h.strip().lower() for h in doc.headings}
    section: str | None = None
    for page_no, text in doc.pages:
        units, sections = _units(text, heading_set, section)
        if cfg.strategy == "fixed":
            pieces = _fixed(text, cfg.chunk_size, cfg.chunk_overlap)
            secs = [section] * len(pieces)
        else:
            pieces, secs = _pack(units, sections, cfg.chunk_size, cfg.chunk_overlap, by_sentence=cfg.strategy == "sentence")
        for piece, sec in zip(pieces, secs):
            if piece.strip():
                chunks.append(
                    Chunk(
                        chunk_id=f"{slug(doc.filename)}#{len(chunks)}", doc_id=doc.doc_id, doc_name=doc.filename,
                        text=piece.strip(), index=len(chunks), page=page_no, section=sec,
                    )
                )
        if sections:
            section = sections[-1]
    return chunks


def _is_heading(line: str, heading_set: set[str]) -> bool:
    clean = line.strip().lstrip("#").strip()
    if not clean or len(clean) > 90:
        return False
    return line.strip().startswith("#") or clean.lower() in heading_set or bool(_HEADING_LINE.match(line.strip()))


def _units(text: str, heading_set: set[str], section: str | None) -> tuple[list[str], list[str | None]]:
    """Split into paragraph units at blank lines and heading lines, tracking the section."""
    units: list[str] = []
    sections: list[str | None] = []
    buf: list[str] = []

    def flush():
        if buf and any(b.strip() for b in buf):
            units.append("\n".join(buf).strip())
            sections.append(section)
        buf.clear()

    for line in text.split("\n"):
        if not line.strip():
            flush()
            continue
        if _is_heading(line, heading_set):
            flush()
            section = line.strip().lstrip("#").strip()
        buf.append(line.strip())
    flush()
    return units, sections


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]


def _overlap_tail(text: str, overlap: int) -> str:
    if overlap <= 0:
        return ""
    tail: list[str] = []
    length = 0
    for sent in reversed(_sentences(text)):
        if length + len(sent) > overlap:
            break
        tail.insert(0, sent)
        length += len(sent) + 1
    return " ".join(tail)


def _pack(units: list[str], sections: list[str | None], size: int, overlap: int, by_sentence: bool) -> tuple[list[str], list[str | None]]:
    """Greedy packing of paragraphs/sentences into chunks of at most ``size`` chars.

    Chunks break at section boundaries (unless the current chunk is tiny) and
    carry up to ``overlap`` chars of trailing sentences into the next chunk.
    """
    joiner = " " if by_sentence else "\n"
    pieces: list[str] = []
    secs: list[str | None] = []
    cur: list[str] = []
    cur_len = 0
    cur_sec: str | None = None
    has_new = False

    def emit() -> None:
        text = joiner.join(cur).strip()
        if text and has_new:
            pieces.append(text)
            secs.append(cur_sec)

    for unit, sec in zip(units, sections):
        if cur and sec != cur_sec:
            if cur_len > size * 0.25:
                emit()
                cur, cur_len, has_new = [], 0, False
            else:
                cur_sec = sec  # tiny heading-only unit: merge forward under the newer section
        if not cur:
            cur_sec = sec
        parts = _sentences(unit) if (by_sentence or len(unit) > size) else [unit]
        for part in parts:
            for p in (_fixed(part, size, overlap) if len(part) > size else [part]):
                if cur and has_new and cur_len + len(p) > size:
                    emit()
                    tail = _overlap_tail(pieces[-1], overlap) if pieces else ""
                    cur = [tail] if tail else []
                    cur_len = len(tail)
                    has_new = False
                    cur_sec = sec
                cur.append(p)
                cur_len += len(p) + 1
                has_new = True
    if cur:
        emit()
    return pieces, secs


def _fixed(text: str, size: int, overlap: int) -> list[str]:
    step = max(1, size - overlap)
    out = []
    for start in range(0, len(text), step):
        seg = text[start : start + size]
        if seg.strip():
            out.append(seg)
        if start + size >= len(text):
            break
    return out


def _chunk_table(doc: ExtractedDocument, cfg: ChunkingConfig) -> list[Chunk]:
    df = doc.table
    assert df is not None
    n = cfg.csv_rows_per_chunk
    cols = list(df.columns)
    chunks: list[Chunk] = []
    for start in range(0, len(df), n):
        block = df.iloc[start : start + n]
        lines = [f"Row {start + i + 1}: " + render_row(cols, row) for i, row in enumerate(block.itertuples(index=False))]
        text = f"Table {doc.filename} (columns: {', '.join(cols)})\n" + "\n".join(lines)
        chunks.append(
            Chunk(
                chunk_id=f"{slug(doc.filename)}#{len(chunks)}", doc_id=doc.doc_id, doc_name=doc.filename, text=text,
                index=len(chunks), row_start=start + 1, row_end=start + len(block), section="table rows",
            )
        )
    return chunks


def index_text(chunk: Chunk) -> str:
    """Text used for indexing: adds document and section context to the chunk."""
    head = chunk.doc_name.rsplit(".", 1)[0].replace("_", " ")
    if chunk.section and chunk.section != "table rows":
        head += f" | {chunk.section}"
    return f"{head}\n{chunk.text}"
