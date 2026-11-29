# Deploying ForgeAI (free tiers)

Target architecture: **Streamlit Community Cloud** (frontend) -> **Render** (FastAPI backend, Docker)
-> **Supabase** (Postgres + private Storage bucket) + a **hosted OpenAI-compatible LLM** (Groq free
tier by default). Nothing here needs a credit card. Dashboards change over time; if a menu
name below differs, look for the equivalent setting.

> Deployment status: the configuration is complete and tested locally, but the services have
> not been created yet. Add the real URLs to the README only after the health check below passes.

## 1. Hosted LLM (Groq)

1. Create an account at console.groq.com and create an API key.
2. Defaults in `render.yaml`: agent and judge `openai/gpt-oss-120b`. The demo runs used a
   `openai/gpt-oss-20b` agent with a `gpt-oss-120b` judge (a different, larger judge reduces
   self-preference bias, and free-tier limits are per model); the live deployment serves chat with
   120b because the evaluation runs used up the 20b model's free daily quota. Groq retired the
   Llama 3.1 8B / 3.3 70B ids in August 2026; model ids change, so check console.groq.com/docs/models.
3. gpt-oss models are reasoning models: keep `LLM_REASONING_EFFORT=low` and
   `LLM_MIN_COMPLETION_TOKENS=1024` so hidden reasoning cannot truncate the JSON answer.
4. Free-tier limits are per model (late 2026: ~30 requests and 8K tokens per minute, 200K tokens per
   day). One evaluation round of ~24 cases costs the agent model ~55-60K tokens, so a run with the
   initial evaluation plus 3 optimisation iterations (~230K on the agent model) does not fit in one
   day's free quota: the factory then stops with an "incomplete evaluation" instead of mis-scoring.
   For complete demo runs use the Developer tier (adding a card raises limits ~10x; a run costs cents),
   or run the demos locally with Ollama. The client retries 429s with
   backoff and honours `Retry-After`; a run stopped by a quota can be resumed stage by stage.

Any OpenAI-compatible endpoint works (OpenRouter, Together, Hugging Face router, vLLM): set
`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`.

## 2. Supabase

1. Create a project.
2. **Database URL:** copy the *Session pooler* connection string (IPv4-compatible, which Render
   needs) and put your database password in it. Use it as `DATABASE_URL`
   (`postgresql://...`). Tables are created automatically on first start.
3. **Storage:** the backend creates a **private** bucket named `forgeai` on first start (or create
   it yourself; keep it private). Uploaded documents, knowledge-base indexes and all run artifacts
   are stored there, so they survive Render restarts and redeploys.
4. **Key:** copy the project URL (`SUPABASE_URL`) and the *service-role / secret* key
   (`SUPABASE_KEY`). This key stays on the backend only; the Streamlit app never sees it.
5. Optional pgvector: run `create extension if not exists vector;` in the SQL editor and set
   `VECTOR_BACKEND=pgvector`. The default `memory` backend (embeddings persisted in Storage and
   searched in-process) is simpler and plenty for per-agent knowledge bases of a few thousand chunks.

## 3. Render (backend)

1. Push the repository to GitHub.
2. Render dashboard -> **New -> Blueprint** -> select the repo. Render reads `render.yaml` and asks
   for the `sync: false` secrets: `LLM_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_KEY`,
   `ALLOWED_ORIGINS`, `FRONTEND_URL` (set the last two after step 4; a placeholder is fine first).
3. The Docker image binds to `0.0.0.0:$PORT`, and the health check is `/health`.
4. Verify: `curl https://<your-service>.onrender.com/health` should report `"status": "ok"`,
   `"storage": "supabase"` and your LLM model. `GET /health/llm` checks the provider.
5. Startup validation refuses unsafe production config (SQLite, local storage, `*` CORS, localhost
   Ollama, missing API key), so a misconfigured deploy fails loudly instead of losing data.

## 4. Streamlit Community Cloud (frontend)

1. share.streamlit.io -> **New app** -> pick the repo, branch `main`, main file
   `frontend/streamlit_app.py`. It installs `frontend/requirements.txt` (lightweight).
2. **Advanced settings -> Secrets:** `BACKEND_URL = "https://<your-service>.onrender.com"`.
3. Copy the app URL back into Render's `ALLOWED_ORIGINS` and `FRONTEND_URL`, then redeploy.

## 5. Demos on the hosted app

Committed demo artifacts (`demos/*/artifacts`) are imported into the public workspace at startup
(`AUTO_IMPORT_DEMOS=true`), so evaluators see both demo agents, scorecards and reports without
running anything. Produce those artifacts first with a real model:

```bash
python scripts/run_demos.py           # uses the LLM configured in .env
git add demos/*/artifacts && git commit -m "Demo artifacts" && git push
```

## Free-tier limitations (by design, documented)

| Limitation | Effect | Mitigation in ForgeAI |
|---|---|---|
| Render free instances sleep after ~15 min idle | first request takes ~1 min | UI shows a "waking up" message; health check |
| A sleeping/restarted instance kills in-progress background jobs | a long factory run can stop | runs are marked *interrupted*; every stage is resumable from stored artifacts |
| ~512 MB RAM | no torch / large local models | fastembed ONNX embeddings with `EMBEDDING_BATCH_SIZE=4`, `EMBEDDING_THREADS=1` (batch 32 ran out of memory on the first chat); lexical hashing fallback; LLM is hosted |
| LLM free-tier rate limits | runs take several minutes | bounded concurrency, retries with backoff, per-run token budget option |
| Single worker | jobs share one process | bounded job pool (`BACKGROUND_WORKERS`), one active job per run |
