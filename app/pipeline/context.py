"""Shared state for one factory run, passed explicitly to every stage."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from app.core.config import Settings, get_settings
from app.core.llm.base import LLMClient
from app.embeddings.providers import get_embedder
from app.ingestion.chunking import chunk_document
from app.ingestion.extract import ExtractedDocument
from app.retrieval.index import KnowledgeIndex
from app.schemas.agent import ChunkingConfig, DocumentRef, RetrievalConfig
from app.schemas.documents import DocumentProfile

ProgressFn = Callable[[str], None]


@dataclass
class FactoryContext:
    run_id: str
    brief: str
    llm: LLMClient
    docs: list[ExtractedDocument]
    doc_refs: list[DocumentRef]
    profiles: list[DocumentProfile]
    settings: Settings = field(default_factory=get_settings)
    progress: ProgressFn = lambda msg: None  # noqa: E731
    seed: int = 7
    _probe: KnowledgeIndex | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def doc_names(self) -> list[str]:
        return [d.filename for d in self.docs]

    @property
    def doc_types(self) -> list[str]:
        return [d.file_type for d in self.docs]

    @property
    def tables(self):
        return {d.filename: d.table for d in self.docs if d.table is not None}

    def probe_index(self) -> KnowledgeIndex:
        """An index with default parameters, used by the factory itself (groundability
        checks and eval generation). It is independent of the agent's own index so the
        factory's tests are not shaped by the configuration being tested."""
        with self._lock:
            if self._probe is None:
                cfg = ChunkingConfig(chunk_size=800, chunk_overlap=120, csv_rows_per_chunk=3)
                chunks = [c for d in self.docs for c in chunk_document(d, cfg)]
                self._probe = KnowledgeIndex(f"probe_{self.run_id}", chunks, get_embedder(), backend="memory")
            return self._probe

    def probe_search(self, query: str, k: int = 4, doc_filter: set[str] | None = None):
        cfg = RetrievalConfig(strategy="hybrid", top_k=k if not doc_filter else k * 6, similarity_threshold=0.0)
        res = self.probe_index().search(query, cfg)
        if doc_filter is not None:
            res = [r for r in res if r.chunk.doc_name in doc_filter][:k]
        return res
