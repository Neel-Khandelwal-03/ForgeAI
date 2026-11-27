"""Knowledge-base lifecycle: load documents, chunk, embed, persist, cache."""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict

from app.core.errors import AgentConfigError, NotFound
from app.core.logging import get_logger
from app.embeddings.providers import get_embedder
from app.ingestion.chunking import chunk_document
from app.ingestion.extract import ExtractedDocument, extract
from app.retrieval.index import KnowledgeIndex
from app.schemas.agent import ChunkingConfig, KnowledgeBaseConfig
from app.storage.objects import ObjectStore

log = get_logger(__name__)

_index_cache: "OrderedDict[str, KnowledgeIndex]" = OrderedDict()
_doc_cache: "OrderedDict[str, ExtractedDocument]" = OrderedDict()
_lock = threading.Lock()
_MAX_INDEXES = 6
_MAX_DOCS = 64


def kb_fingerprint(doc_shas: list[str], chunking: ChunkingConfig, provider: str, model: str) -> str:
    blob = json.dumps({"docs": sorted(doc_shas), "chunking": chunking.model_dump(), "emb": [provider, model]}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def load_extracted(store: ObjectStore, doc_ref: dict) -> ExtractedDocument:
    """Load and extract a stored document (cached by content hash)."""
    key = doc_ref["sha256"] + ":" + doc_ref["filename"]
    with _lock:
        if key in _doc_cache:
            _doc_cache.move_to_end(key)
            return _doc_cache[key]
    try:
        data = store.get_bytes(doc_ref["storage_key"])
    except NotFound as exc:
        raise AgentConfigError(f"source document {doc_ref['filename']} is missing from storage") from exc
    doc = extract(doc_ref["doc_id"], doc_ref["filename"], data)
    with _lock:
        _doc_cache[key] = doc
        while len(_doc_cache) > _MAX_DOCS:
            _doc_cache.popitem(last=False)
    return doc


def build_or_load_index(store: ObjectStore, kb: KnowledgeBaseConfig, *, docs: list[ExtractedDocument] | None = None) -> KnowledgeIndex:
    """Return the index for ``kb``; build and persist it if it does not exist yet."""
    with _lock:
        if kb.kb_id in _index_cache:
            _index_cache.move_to_end(kb.kb_id)
            return _index_cache[kb.kb_id]
    if store.exists(f"kb/{kb.kb_id}/meta.json"):
        try:
            idx = KnowledgeIndex.load(store, kb.kb_id, provider=kb.embedding.provider, model=kb.embedding.model)
            _remember(idx)
            return idx
        except Exception as exc:  # corrupted or model unavailable: rebuild
            log.warning("could not load index %s (%s); rebuilding", kb.kb_id, type(exc).__name__)
    if docs is None:
        docs = [load_extracted(store, d.model_dump()) for d in kb.documents]
    chunks = []
    for d in docs:
        for c in chunk_document(d, kb.chunking):
            chunks.append(c)
    if not chunks:
        raise AgentConfigError("knowledge base produced no chunks")
    embedder = get_embedder(kb.embedding.provider, kb.embedding.model)
    idx = KnowledgeIndex(kb.kb_id, chunks, embedder)
    if (embedder.provider, embedder.model) != (kb.embedding.provider, kb.embedding.model):
        log.warning("kb %s built with fallback embedder %s", kb.kb_id, embedder.provider)
    idx.save(store)
    _remember(idx)
    return idx


def _remember(idx: KnowledgeIndex) -> None:
    with _lock:
        _index_cache[idx.kb_id] = idx
        while len(_index_cache) > _MAX_INDEXES:
            _index_cache.popitem(last=False)


def clear_caches() -> None:
    with _lock:
        _index_cache.clear()
        _doc_cache.clear()
