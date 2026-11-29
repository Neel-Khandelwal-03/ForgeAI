"""Embedding providers with lazy loading, caching, batching and graceful fallback.

* ``sentence_transformers`` - default for local development (all-MiniLM-L6-v2).
* ``fastembed``             - ONNX, no torch; fits free-tier cloud instances.
* ``ollama``                - e.g. ``nomic-embed-text`` served by local Ollama.
* ``openai_compat``         - any hosted ``/embeddings`` endpoint.
* ``hashing``               - dependency-free feature hashing; used when no model is
                              available (offline, tiny instances). Lexical, not semantic.

If a configured provider cannot load, :func:`get_embedder` falls back to
``hashing`` and the knowledge base records the provider actually used, so the
runner always embeds queries with the same model as the index.
"""

from __future__ import annotations

import hashlib
import math
import threading
from abc import ABC, abstractmethod

import httpx
import numpy as np

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.retrieval.text import tokenize

log = get_logger(__name__)


class Embedder(ABC):
    provider: str = "abstract"

    def __init__(self, model: str, batch_size: int = 32):
        self.model = model
        self.batch_size = batch_size

    @abstractmethod
    def _embed_batch(self, texts: list[str]) -> np.ndarray: ...

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1), dtype=np.float32)
        out = [self._embed_batch(texts[i : i + self.batch_size]) for i in range(0, len(texts), self.batch_size)]
        mat = np.vstack(out).astype(np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return mat / norms


class HashingEmbedder(Embedder):
    provider = "hashing"

    def __init__(self, model: str = "hashing-1024", batch_size: int = 256, dim: int = 1024):
        super().__init__(model, batch_size)
        self.dim = dim

    def _bucket(self, feat: str) -> tuple[int, float]:
        h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
        return h % self.dim, (1.0 if (h >> 63) & 1 else -1.0)

    def _embed_batch(self, texts):
        mat = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            toks = tokenize(text)
            feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
            counts: dict[str, int] = {}
            for f in feats:
                counts[f] = counts.get(f, 0) + 1
            for f, c in counts.items():
                idx, sign = self._bucket(f)
                mat[row, idx] += sign * (1.0 + math.log(c))
        return mat


class SentenceTransformerEmbedder(Embedder):
    provider = "sentence_transformers"

    def __init__(self, model: str, batch_size: int = 32):
        super().__init__(model, batch_size)
        from sentence_transformers import SentenceTransformer  # lazy: heavy import

        self._model = SentenceTransformer(model, device="cpu")

    def _embed_batch(self, texts):
        return np.asarray(self._model.encode(texts, batch_size=self.batch_size, show_progress_bar=False, convert_to_numpy=True))


class FastEmbedEmbedder(Embedder):
    provider = "fastembed"

    def __init__(self, model: str, batch_size: int = 32, threads: int | None = None):
        super().__init__(model, batch_size)
        from fastembed import TextEmbedding  # lazy

        name = model.replace("sentence-transformers/", "") if "MiniLM" in model else model
        if name == "all-MiniLM-L6-v2":
            name = "sentence-transformers/all-MiniLM-L6-v2"
        # threads=1 keeps onnxruntime's per-thread memory arenas small on 512 MB hosts
        self._model = TextEmbedding(model_name=name, threads=threads) if threads else TextEmbedding(model_name=name)

    def _embed_batch(self, texts):
        return np.asarray(list(self._model.embed(texts, batch_size=self.batch_size)))


class OllamaEmbedder(Embedder):
    provider = "ollama"

    def __init__(self, model: str, base_url: str, batch_size: int = 32):
        super().__init__(model, batch_size)
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=120)
        self._embed_batch(["probe"])  # fail fast if the model is missing

    def _embed_batch(self, texts):
        r = self._client.post(f"{self.base_url}/api/embed", json={"model": self.model, "input": texts})
        r.raise_for_status()
        return np.asarray(r.json()["embeddings"], dtype=np.float32)


class OpenAICompatEmbedder(Embedder):
    provider = "openai_compat"

    def __init__(self, model: str, base_url: str, api_key: str, batch_size: int = 32):
        super().__init__(model, batch_size)
        self.base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(timeout=120)

    def _embed_batch(self, texts):
        r = self._client.post(f"{self.base_url}/embeddings", headers=self._headers, json={"model": self.model, "input": texts})
        r.raise_for_status()
        data = sorted(r.json()["data"], key=lambda d: d["index"])
        return np.asarray([d["embedding"] for d in data], dtype=np.float32)


_cache: dict[tuple[str, str], Embedder] = {}
_lock = threading.Lock()


def get_embedder(provider: str | None = None, model: str | None = None, *, settings: Settings | None = None, allow_fallback: bool = True) -> Embedder:
    s = settings or get_settings()
    provider = provider or s.EMBEDDING_PROVIDER
    model = model or (s.EMBEDDING_MODEL if provider != "hashing" else "hashing-1024")
    key = (provider, model)
    with _lock:
        if key in _cache:
            return _cache[key]
        try:
            emb = _build(provider, model, s)
        except Exception as exc:
            if not allow_fallback or provider == "hashing":
                raise
            log.warning("embedding provider %s/%s unavailable (%s); falling back to hashing embeddings", provider, model, type(exc).__name__)
            fb_key = ("hashing", "hashing-1024")
            emb = _cache.get(fb_key) or HashingEmbedder()
            _cache[fb_key] = emb
            return emb
        _cache[key] = emb
        return emb


def _build(provider: str, model: str, s: Settings) -> Embedder:
    bs = s.EMBEDDING_BATCH_SIZE
    if provider == "hashing":
        return HashingEmbedder()
    if provider == "sentence_transformers":
        return SentenceTransformerEmbedder(model, bs)
    if provider == "fastembed":
        return FastEmbedEmbedder(model, bs, s.EMBEDDING_THREADS or None)
    if provider == "ollama":
        return OllamaEmbedder(model, s.EMBEDDING_BASE_URL or s.OLLAMA_BASE_URL, bs)
    if provider == "openai_compat":
        return OpenAICompatEmbedder(model, s.EMBEDDING_BASE_URL or s.LLM_BASE_URL, s.EMBEDDING_API_KEY or s.LLM_API_KEY, bs)
    raise ValueError(f"unknown embedding provider {provider}")
