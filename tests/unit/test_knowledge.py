"""Document extraction, chunking, embeddings, retrieval, tools, storage persistence."""

from __future__ import annotations

import io

import pytest

from app.core.errors import DocumentError
from tests.conftest import ROOT


# ---- extraction ----------------------------------------------------------------------------
def test_extract_all_demo_formats():
    from app.ingestion.extract import extract

    for p in (ROOT / "demos").glob("*/documents/*"):
        d = extract("d", p.name, p.read_bytes())
        assert len(d.text) > 500, p.name
        if p.suffix == ".csv":
            assert d.table is not None and "part_no" in d.table.columns
        else:
            assert d.headings, p.name


@pytest.mark.parametrize("name,data,msg", [
    ("x.pdf", b"", "empty"),
    ("x.pdf", b"hello world", "does not look like a PDF"),
    ("x.docx", b"not a zip", "does not look like a DOCX"),
    ("x.exe", b"MZ", "unsupported file type"),
    ("x.txt", b"\x00\x01binary", "binary"),
    ("x.csv", b"a,b\n", "no data rows"),
])
def test_extract_rejects_bad_files(name, data, msg):
    from app.ingestion.extract import extract

    with pytest.raises(DocumentError) as e:
        extract("d", name, data)
    assert msg in e.value.message


def test_sanitize_filename_blocks_traversal():
    from app.ingestion.extract import sanitize_filename

    assert sanitize_filename("../../etc/passwd.txt") == "passwd.txt"
    assert sanitize_filename("C:\\Users\\x\\a b.pdf") == "a b.pdf"


def test_docx_tables_are_extracted():
    import docx

    from app.ingestion.extract import extract

    d = docx.Document()
    d.add_heading("Rates", level=1)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Grade", "Rate"
    t.cell(1, 0).text, t.cell(1, 1).text = "S1", "1.5x"
    buf = io.BytesIO()
    d.save(buf)
    out = extract("d", "t.docx", buf.getvalue())
    assert "S1 | 1.5x" in out.text and "Rates" in out.headings


# ---- chunking ---------------------------------------------------------------------------------
def test_chunking_respects_size_overlap_and_sections():
    from app.ingestion.chunking import chunk_document
    from app.ingestion.extract import extract
    from app.schemas.agent import ChunkingConfig

    d = extract("d", "leave_policy.pdf", (ROOT / "demos/hr_assistant/documents/leave_policy.pdf").read_bytes())
    chunks = chunk_document(d, ChunkingConfig(chunk_size=500, chunk_overlap=100))
    assert len(chunks) > 5
    assert all(len(c.text) <= 500 + 120 for c in chunks)
    assert any(c.section and "Sick" in c.section for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_chunking_config_validation():
    from app.schemas.agent import ChunkingConfig

    with pytest.raises(ValueError):
        ChunkingConfig(chunk_size=300, chunk_overlap=300)


def test_csv_chunks_keep_header_context():
    from app.ingestion.chunking import chunk_document
    from app.ingestion.extract import extract
    from app.schemas.agent import ChunkingConfig

    d = extract("d", "spares_catalogue.csv", (ROOT / "demos/procurement_assistant/documents/spares_catalogue.csv").read_bytes())
    chunks = chunk_document(d, ChunkingConfig(csv_rows_per_chunk=4))
    assert len(chunks) == 10
    assert "columns: part_no" in chunks[0].text and chunks[0].row_start == 1 and chunks[0].row_end == 4


# ---- embeddings & retrieval -----------------------------------------------------------------------
def test_hashing_embeddings_are_normalized_and_deterministic():
    import numpy as np

    from app.embeddings.providers import HashingEmbedder

    e = HashingEmbedder()
    a = e.embed(["annual leave days", "annual leave days", "pump seal"])
    assert np.allclose(np.linalg.norm(a, axis=1), 1.0)
    assert np.allclose(a[0], a[1]) and float(a[0] @ a[2]) < 0.3


def test_embedder_falls_back_when_model_unavailable(env, monkeypatch):
    from app.embeddings import providers

    providers._cache.clear()

    def boom(*a, **k):
        raise ImportError("no sentence_transformers")

    monkeypatch.setattr(providers, "SentenceTransformerEmbedder", boom)
    emb = providers.get_embedder("sentence_transformers", "all-MiniLM-L6-v2")
    assert emb.provider == "hashing"
    with pytest.raises(ImportError):
        providers._cache.clear()
        providers.get_embedder("sentence_transformers", "all-MiniLM-L6-v2", allow_fallback=False)


def _index(env):
    from app.embeddings.providers import get_embedder
    from app.ingestion.chunking import chunk_document
    from app.ingestion.extract import extract
    from app.retrieval.index import KnowledgeIndex
    from app.schemas.agent import ChunkingConfig

    chunks = []
    for p in (ROOT / "demos/procurement_assistant/documents").iterdir():
        chunks += chunk_document(extract(p.stem, p.name, p.read_bytes()), ChunkingConfig(csv_rows_per_chunk=3))
    return KnowledgeIndex("kb_t", chunks, get_embedder("hashing"))


@pytest.mark.parametrize("strategy", ["hybrid", "bm25", "dense"])
def test_retrieval_finds_expected_sources(env, strategy):
    from app.schemas.agent import RetrievalConfig

    idx = _index(env)
    cfg = RetrievalConfig(strategy=strategy, top_k=3, similarity_threshold=0.0)
    assert idx.search("approval limit for purchase orders above USD 50,000", cfg)[0].chunk.doc_name == "procurement_policy.pdf"
    assert any(r.chunk.doc_name == "spares_catalogue.csv" for r in idx.search("PU-4002 purifier major service kit", cfg))


def test_retrieval_threshold_filters_irrelevant(env):
    from app.schemas.agent import RetrievalConfig

    idx = _index(env)
    assert idx.search("best biryani recipe", RetrievalConfig(similarity_threshold=0.2)) == []
    rank, _ = idx.rank_of_doc("Nordsee Technik payment terms", "supplier_directory.pdf", RetrievalConfig())
    assert rank == 1


def test_multi_query_merges_results(env):
    from app.schemas.agent import RetrievalConfig

    idx = _index(env)
    res = idx.search(["urgent requisition approval", "SOLAS lifejacket stock"], RetrievalConfig(top_k=6, similarity_threshold=0))
    docs = {r.chunk.doc_name for r in res}
    assert {"procurement_policy.pdf", "spares_catalogue.csv"} <= docs


def test_index_persists_and_reloads(env):
    from app.retrieval.index import KnowledgeIndex
    from app.schemas.agent import RetrievalConfig
    from app.storage.objects import get_object_store

    idx = _index(env)
    store = get_object_store()
    idx.save(store)
    again = KnowledgeIndex.load(store, "kb_t", provider="hashing", model="hashing-1024")
    q = "warranty for electrical components"
    cfg = RetrievalConfig(similarity_threshold=0)
    assert [r.chunk.chunk_id for r in idx.search(q, cfg)] == [r.chunk.chunk_id for r in again.search(q, cfg)]


# ---- tools ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("expr,val", [("4 * 120.5", 482), ("(1450 + 315.5) * 2", 3531), ("round(10/3, 2)", 3.33), ("15% * 200", 30), ("2^3", 8)])
def test_calculator(expr, val):
    from app.tools.registry import safe_eval

    assert safe_eval(expr) == pytest.approx(val)


@pytest.mark.parametrize("bad", ["__import__('os').system('ls')", "open('x')", "9**999999", "a + 1", "[1,2]"])
def test_calculator_rejects_unsafe(bad):
    from app.tools.registry import CalculatorTool, ToolContext

    assert CalculatorTool().run({"expression": bad}, ToolContext()).ok is False


def test_csv_lookup_filters_and_search():
    import pandas as pd

    from app.tools.registry import CSVLookupTool, ToolContext

    df = pd.read_csv(ROOT / "demos/procurement_assistant/documents/spares_catalogue.csv", dtype=str)
    ctx = ToolContext(tables={"spares_catalogue.csv": df})
    t = CSVLookupTool()
    r = t.run({"filters": {"part no": "PU-4002"}}, ctx)
    assert r.ok and "unit_price_usd=1640.00" in r.output and "spares_catalogue.csv row" in r.output
    r = t.run({"query": "immersion suit"}, ctx)
    assert "SF-8002" in r.output.splitlines()[0]
    assert not t.run({"filters": {"colour": "red"}}, ctx).ok
    assert "No matching rows" in t.run({"filters": {"part_no": "ZZ-0000"}}, ctx).output
    assert t.preconditions(["pdf"])[0] is False and t.preconditions(["pdf", "csv"])[0] is True


def test_datetime_tool_and_bad_timezone():
    from app.tools.registry import DateTimeTool, ToolContext

    r = DateTimeTool().run({"timezone": "Asia/Kolkata"}, ToolContext())
    assert r.ok and "Asia/Kolkata" in r.output
    assert "UTC" in DateTimeTool().run({"timezone": "Mars/Base"}, ToolContext()).output


def test_weather_tool_with_mocked_api(monkeypatch):
    import httpx

    from app.tools import registry

    def handler(req):
        if "geocoding" in req.url.host:
            return httpx.Response(200, json={"results": [{"name": "Rotterdam", "country": "Netherlands", "latitude": 51.9, "longitude": 4.5}]})
        return httpx.Response(200, json={"current": {"temperature_2m": 9.1, "wind_speed_10m": 20},
                                         "daily": {"time": ["2026-11-27"], "temperature_2m_min": [5], "temperature_2m_max": [10],
                                                   "precipitation_sum": [1.2], "wind_speed_10m_max": [35]}})

    real = httpx.Client
    monkeypatch.setattr(registry.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    r = registry.WeatherTool().run({"location": "Rotterdam"}, registry.ToolContext())
    assert r.ok and "Rotterdam, Netherlands" in r.output and "9.1" in r.output


def test_tool_keyword_guards():
    from app.tools.registry import REGISTRY

    hr = "answer leave entitlement, attendance, benefits and code of conduct questions for shore staff"
    assert not REGISTRY["weather"].keyword_guard(hr)
    assert REGISTRY["weather"].keyword_guard("tell masters the wind speed and weather forecast at the next port")
    assert REGISTRY["calculator"].keyword_guard("work out order totals for a given quantity")


# ---- storage persistence ------------------------------------------------------------------------------------
def test_storage_survives_restart(env):
    from app.storage import db, objects
    from app.storage.repository import Repository

    repo = Repository()
    ws, token = repo.create_workspace("p")
    rec = repo.save_document(ws, "a.txt", "txt", b"Annual leave is 24 days.", {"x": 1})
    run_id = repo.create_run(ws, "brief text long enough", [rec["doc_id"]])
    repo.save_artifact(run_id, "report.json", {"score": 0.78})
    # simulate a process restart: drop every in-memory handle
    objects.set_object_store(None)
    db._engine = None
    db._Session = None
    repo2 = Repository()
    assert repo2.authenticate(ws, token)
    assert repo2.load_document_bytes(repo2.get_document(rec["doc_id"], ws)) == b"Annual leave is 24 days."
    assert repo2.load_artifact(run_id, "report.json") == {"score": 0.78}
    assert repo2.mark_interrupted_runs() == 1  # the queued run cannot finish after a restart
    assert repo2.get_run(run_id, ws)["status"] == "interrupted"


def test_object_store_rejects_traversal(env):
    from app.core.errors import ForgeError
    from app.storage.objects import LocalObjectStore

    s = LocalObjectStore(env / "store")
    with pytest.raises(ForgeError):
        s.put_bytes("../escape.txt", b"x")


def test_supabase_store_uses_private_bucket_rest(monkeypatch):
    import httpx

    from app.storage.objects import SupabaseObjectStore

    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path))
        if req.url.path.endswith("/bucket/forge"):
            return httpx.Response(404)
        if req.url.path.endswith("/bucket"):
            import json

            assert json.loads(req.read())["public"] is False
            return httpx.Response(200, json={})
        if req.method == "POST":
            assert req.headers["x-upsert"] == "true" and req.headers["apikey"] == "svc"
            return httpx.Response(200, json={})
        return httpx.Response(200, content=b"data")

    real = httpx.Client
    monkeypatch.setattr("app.storage.objects.httpx.Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    s = SupabaseObjectStore("https://p.supabase.co", "svc", "forge")
    s.put_bytes("runs/r1/report.json", b"{}")
    assert s.get_bytes("runs/r1/report.json") == b"data"
    assert ("POST", "/storage/v1/object/forge/runs/r1/report.json") in seen
