from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Isolated local configuration: temp SQLite DB, temp object store, hashing embeddings."""
    monkeypatch.setenv("APP_ENV", "test")
    # FORGE_TEST_DATABASE_URL lets the suite run against PostgreSQL (e.g. with pgvector).
    monkeypatch.setenv("DATABASE_URL", os.getenv("FORGE_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "hashing")
    monkeypatch.setenv("VECTOR_BACKEND", os.getenv("FORGE_TEST_VECTOR_BACKEND", "memory"))
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("EVAL_CONCURRENCY", "2")
    monkeypatch.setenv("TARGET_EVAL_CASES", "24")
    monkeypatch.setenv("MIN_EVAL_CASES", "20")
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:8501")
    from app.core.config import reset_settings_cache
    from app.retrieval import kb
    from app.storage import db, objects

    reset_settings_cache()
    objects.set_object_store(None)
    db._engine = None
    db._Session = None
    kb.clear_caches()
    db.init_db()
    yield tmp_path
    reset_settings_cache()
    objects.set_object_store(None)
    kb.clear_caches()


@pytest.fixture()
def heuristic_client(env):
    from app.core.llm.base import LLMClient
    from tests.fakes import HeuristicLLM

    return LLMClient(HeuristicLLM(), max_concurrency=4)


def upload_demo(repo, workspace_id: str, demo: str) -> list[str]:
    from app.ingestion.extract import detect_file_type, extract, profile

    ids = []
    for p in sorted((ROOT / "demos" / demo / "documents").iterdir()):
        data = p.read_bytes()
        ftype = detect_file_type(p.name, data)
        ext = extract("tmp", p.name, data)
        rec = repo.save_document(workspace_id, p.name, ftype, data, profile(ext, len(data), data).model_dump())
        ids.append(rec["doc_id"])
    return ids
