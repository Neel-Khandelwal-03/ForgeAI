from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FileType = Literal["pdf", "docx", "txt", "md", "csv"]


class DocumentProfile(BaseModel):
    """What the interviewer and generator learn by inspecting a document."""

    doc_id: str
    filename: str
    file_type: FileType
    size_bytes: int
    sha256: str
    n_chars: int = 0
    n_pages: int | None = None
    headings: list[str] = Field(default_factory=list)
    preview: str = ""
    csv_columns: list[str] | None = None
    csv_rows: int | None = None
    csv_sample: list[dict] | None = None
    warnings: list[str] = Field(default_factory=list)


class Chunk(BaseModel):
    chunk_id: str
    doc_id: str
    doc_name: str
    text: str
    index: int
    page: int | None = None
    section: str | None = None
    row_start: int | None = None
    row_end: int | None = None


class RetrievedChunk(BaseModel):
    chunk: Chunk
    score: float
    rank: int
    dense_score: float | None = None
    lexical_score: float | None = None
