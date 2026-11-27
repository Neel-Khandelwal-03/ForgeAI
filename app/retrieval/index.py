"""Knowledge index: BM25 lexical search + dense vector search, fused.

Scores are bounded in [0, 1] so thresholds mean something:

* dense score   = cosine similarity, clipped at 0
* lexical score = IDF-weighted fraction of the query's content terms found in the
                  chunk (ranked with BM25). Unlike raw BM25 it is not normalised
                  per query, so a weak best match stays weak.
* hybrid        = alpha * dense + (1 - alpha) * lexical
"""

from __future__ import annotations

import io
import json
import math
from abc import ABC, abstractmethod
from collections import Counter

import numpy as np

from app.core.config import get_settings
from app.core.logging import get_logger
from app.embeddings.providers import Embedder, get_embedder
from app.ingestion.chunking import index_text
from app.retrieval.text import tokenize
from app.schemas.agent import RetrievalConfig
from app.schemas.documents import Chunk, RetrievedChunk
from app.storage.objects import ObjectStore

log = get_logger(__name__)


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = docs
        self.tf = [Counter(d) for d in docs]
        self.lengths = [len(d) for d in docs]
        self.avgdl = (sum(self.lengths) / len(docs)) if docs else 0.0
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.n = n

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(self.n, dtype=np.float32)
        for i, tf in enumerate(self.tf):
            dl = self.lengths[i] or 1
            s = 0.0
            for t in query:
                f = tf.get(t)
                if f:
                    s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
            out[i] = s
        return out

    def coverage(self, query: list[str]) -> np.ndarray:
        q = list(dict.fromkeys(query))
        if not q:
            return np.zeros(self.n, dtype=np.float32)
        weights = np.array([self.idf.get(t, math.log(1 + self.n + 0.5)) for t in q], dtype=np.float32)
        total = float(weights.sum()) or 1.0
        out = np.zeros(self.n, dtype=np.float32)
        for i, tf in enumerate(self.tf):
            out[i] = sum(w for t, w in zip(q, weights) if t in tf) / total
        return out


class DenseBackend(ABC):
    @abstractmethod
    def search(self, vector: np.ndarray, k: int) -> list[tuple[int, float]]: ...


class MemoryDense(DenseBackend):
    def __init__(self, matrix: np.ndarray):
        self.matrix = matrix

    def search(self, vector, k):
        if self.matrix.size == 0:
            return []
        sims = self.matrix @ vector
        idx = np.argsort(-sims)[:k]
        return [(int(i), float(sims[i])) for i in idx]


class ChromaDense(DenseBackend):  # pragma: no cover - optional dependency
    def __init__(self, kb_id: str, matrix: np.ndarray, persist_dir: str):
        import chromadb

        client = chromadb.PersistentClient(path=persist_dir)
        self.col = client.get_or_create_collection(f"kb_{kb_id}"[:63], metadata={"hnsw:space": "cosine"})
        if self.col.count() != len(matrix):
            existing = self.col.get()["ids"]
            if existing:
                self.col.delete(ids=existing)
            ids = [str(i) for i in range(len(matrix))]
            for s in range(0, len(ids), 500):
                self.col.add(ids=ids[s : s + 500], embeddings=matrix[s : s + 500].tolist())

    def search(self, vector, k):
        res = self.col.query(query_embeddings=[vector.tolist()], n_results=k)
        return [(int(i), 1.0 - float(d)) for i, d in zip(res["ids"][0], res["distances"][0])]


class PgVectorDense(DenseBackend):  # pragma: no cover - needs a Postgres server
    def __init__(self, kb_id: str, matrix: np.ndarray):
        from sqlalchemy import text

        from app.storage.db import get_engine

        self.kb_id = kb_id
        self.engine = get_engine()
        with self.engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.execute(text("CREATE TABLE IF NOT EXISTS kb_vectors (kb_id text, idx int, embedding vector, PRIMARY KEY (kb_id, idx))"))
            n = conn.execute(text("SELECT count(*) FROM kb_vectors WHERE kb_id=:k"), {"k": kb_id}).scalar()
            if n != len(matrix):
                conn.execute(text("DELETE FROM kb_vectors WHERE kb_id=:k"), {"k": kb_id})
                rows = [{"k": kb_id, "i": i, "e": "[" + ",".join(f"{x:.6f}" for x in v) + "]"} for i, v in enumerate(matrix)]
                if rows:
                    conn.execute(text("INSERT INTO kb_vectors (kb_id, idx, embedding) VALUES (:k, :i, CAST(:e AS vector))"), rows)

    def search(self, vector, k):
        from sqlalchemy import text

        vec = "[" + ",".join(f"{x:.6f}" for x in vector) + "]"
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("SELECT idx, 1 - (embedding <=> CAST(:v AS vector)) AS sim FROM kb_vectors WHERE kb_id=:k ORDER BY embedding <=> CAST(:v AS vector) LIMIT :n"),
                {"v": vec, "k": self.kb_id, "n": k},
            ).all()
        return [(int(r[0]), float(r[1])) for r in rows]


class KnowledgeIndex:
    def __init__(self, kb_id: str, chunks: list[Chunk], embedder: Embedder, matrix: np.ndarray | None = None, backend: str | None = None):
        self.kb_id = kb_id
        self.chunks = chunks
        self.embedder = embedder
        texts = [index_text(c) for c in chunks]
        self.bm25 = BM25([tokenize(t) for t in texts])
        self.matrix = matrix if matrix is not None else embedder.embed(texts)
        backend = backend or get_settings().VECTOR_BACKEND
        self.dense = self._make_backend(backend)

    def _make_backend(self, backend: str) -> DenseBackend:
        try:
            if backend == "chroma":
                return ChromaDense(self.kb_id, self.matrix, str(get_settings().LOCAL_STORAGE_DIR) + "/chroma")
            if backend == "pgvector":
                return PgVectorDense(self.kb_id, self.matrix)
        except Exception as exc:
            log.warning("vector backend %s unavailable (%s); using in-memory vectors", backend, type(exc).__name__)
        return MemoryDense(self.matrix)

    @property
    def embedding_info(self) -> dict:
        return {"provider": self.embedder.provider, "model": self.embedder.model}

    # ---- search -------------------------------------------------------------------
    def search(self, queries: str | list[str], cfg: RetrievalConfig, *, top_k: int | None = None, apply_threshold: bool = True) -> list[RetrievedChunk]:
        if isinstance(queries, str):
            queries = [queries]
        k = top_k or cfg.top_k
        n = len(self.chunks)
        if n == 0:
            return []
        best = np.zeros(n, dtype=np.float32)
        dense_best = np.zeros(n, dtype=np.float32)
        lex_best = np.zeros(n, dtype=np.float32)
        for q in queries:
            toks = tokenize(q)
            lex = self.bm25.coverage(toks)
            bm = self.bm25.scores(toks)
            dense = np.zeros(n, dtype=np.float32)
            if cfg.strategy in ("dense", "hybrid"):
                qv = self.embedder.embed([q])[0]
                for i, sim in self.dense.search(qv, min(n, max(k * 4, 20))):
                    dense[i] = max(0.0, sim)
            if cfg.strategy == "dense":
                score = dense
            elif cfg.strategy == "bm25":
                # tie-break coverage with a tiny BM25 component for ranking only
                score = lex + 1e-4 * (bm / (bm.max() or 1.0))
            else:
                score = cfg.hybrid_alpha * dense + (1 - cfg.hybrid_alpha) * lex + 1e-4 * (bm / (bm.max() or 1.0))
            best = np.maximum(best, score)
            dense_best = np.maximum(dense_best, dense)
            lex_best = np.maximum(lex_best, lex)
        order = np.argsort(-best)
        out: list[RetrievedChunk] = []
        for rank, i in enumerate(order[:k], start=1):
            s = float(min(1.0, best[i]))
            if apply_threshold and s < cfg.similarity_threshold:
                continue
            out.append(RetrievedChunk(chunk=self.chunks[i], score=round(s, 4), rank=rank, dense_score=round(float(dense_best[i]), 4), lexical_score=round(float(lex_best[i]), 4)))
        return out

    def rank_of_doc(self, query: str, doc_name: str, cfg: RetrievalConfig, depth: int = 30) -> tuple[int | None, float]:
        """Diagnostics for the optimizer: where does the expected source first appear?"""
        res = self.search(query, cfg, top_k=depth, apply_threshold=False)
        for r in res:
            if r.chunk.doc_name == doc_name:
                return r.rank, r.score
        return None, 0.0

    # ---- persistence ------------------------------------------------------------------
    def save(self, store: ObjectStore) -> None:
        base = f"kb/{self.kb_id}"
        store.put_json(f"{base}/chunks.json", [c.model_dump() for c in self.chunks])
        buf = io.BytesIO()
        np.save(buf, self.matrix.astype(np.float32))
        store.put_bytes(f"{base}/embeddings.npy", buf.getvalue())
        store.put_json(f"{base}/meta.json", {**self.embedding_info, "n_chunks": len(self.chunks), "dim": int(self.matrix.shape[1]) if self.matrix.size else 0})

    @classmethod
    def load(cls, store: ObjectStore, kb_id: str, *, provider: str, model: str) -> "KnowledgeIndex":
        base = f"kb/{kb_id}"
        chunks = [Chunk.model_validate(c) for c in store.get_json(f"{base}/chunks.json")]
        meta = store.get_json(f"{base}/meta.json")
        matrix = np.load(io.BytesIO(store.get_bytes(f"{base}/embeddings.npy")))
        if (meta.get("provider"), meta.get("model")) != (provider, model):
            log.warning("index %s was built with %s/%s, definition says %s/%s", kb_id, meta.get("provider"), meta.get("model"), provider, model)
        embedder = get_embedder(meta.get("provider", provider), meta.get("model", model), allow_fallback=False)
        return cls(kb_id, chunks, embedder, matrix=matrix)

    def to_debug(self) -> str:
        return json.dumps({"kb_id": self.kb_id, "chunks": len(self.chunks), **self.embedding_info})
