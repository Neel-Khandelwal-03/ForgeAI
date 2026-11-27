# ForgeAI architecture

## System overview

```mermaid
flowchart LR
    subgraph Client
        UI[Streamlit dashboard<br/>7 pages]
        CLI[CLI<br/>run.py factory / chat]
    end
    subgraph Backend["FastAPI backend (Render)"]
        API[REST API<br/>auth · CORS · rate limits · timeouts]
        JOBS[Background job runner<br/>bounded thread pool]
        FACT[Factory orchestrator<br/>resumable stages]
        RUN[Generic agent runner]
    end
    subgraph Factory stages
        INT[1 · Intake interviewer]
        GRD[2 · Groundability guard]
        GEN[3 · Agent generator<br/>+ tool registry]
        EVG[4 · Eval generator<br/>+ validation]
        JDG[5 · Judge<br/>deterministic + LLM]
        OPT[6 · Critic-optimizer<br/>≤ 3 iterations]
        REP[7 · Honest report]
    end
    subgraph Providers
        LLM[(LLM provider<br/>Ollama · OpenAI-compatible)]
        EMB[(Embeddings<br/>sentence-transformers · fastembed · hashing)]
        TOOLS[(Tools<br/>csv_lookup · calculator · weather · date)]
    end
    subgraph Persistence["Supabase"]
        PG[(PostgreSQL<br/>workspaces · documents · runs · agents)]
        ST[(Private Storage bucket<br/>documents · KB indexes · artifacts)]
    end
    UI -- HTTPS + workspace token --> API
    CLI --> FACT
    API --> JOBS --> FACT
    API --> RUN
    FACT --> INT --> GRD --> GEN --> EVG --> JDG --> OPT --> REP
    OPT -- targeted fixes --> JDG
    JDG --> RUN
    RUN --> LLM
    RUN --> TOOLS
    INT & GRD & GEN & EVG & JDG & OPT --> LLM
    RUN & GRD & EVG --> EMB
    FACT --> PG & ST
    RUN --> ST
```

## The factory pipeline

| Stage | Module | Inputs -> outputs | Key distrust mechanisms |
|---|---|---|---|
| Inspect | `app/ingestion` | files -> text, headings, tables, profiles | magic-byte type checks, size limits, scanned-PDF warnings |
| 1 Interview | `app/interviewer` | brief + document digest -> ≤ 5 questions -> requirements (JSON + MD) | questions already answered by brief/excerpts are dropped by a separate check; unanswered questions use recorded default assumptions |
| 2 Groundability | `app/groundability` | requirements + documents -> supported / partial / unsupported | model must quote evidence; quote is verified in source text; retrieval score, topic-term coverage and corpus-vocabulary checks downgrade overconfident verdicts; unsupported topics become refusal topics |
| 3 Generate | `app/generator` | requirements + groundability -> `AgentDefinition` (Pydantic) | grounding/refusal/citation rules come from fixed templates; tools need model proposal + strict verifier + preconditions + keyword veto |
| 4 Eval set | `app/evaluation/generator.py` | documents -> ≥ 20 cases in 7 categories, dev/holdout split | quotes must exist in source; key facts and their numbers must be in source; negatives verified unanswerable; calc answers computed, not generated |
| 5 Judge | `app/evaluation/judge.py` | answers -> per-case scores, scorecard | deterministic vetoes (numbers, citations, refusals); fact-level verdicts; shuffled fact order; judge never sees the system prompt; calibration probes |
| 6 Optimize | `app/optimizer` | failures -> diagnoses -> targeted patch -> re-eval | only dev failures are visible; leak guard rejects rules copying test content; regressions reverted; fixes never retried; hard cap of 3 |
| 7 Report | `app/reporting` | everything -> JSON + Markdown | limitations derived from data (remaining failures, gaps, judge trust, dev/holdout gap) |
| Run | `app/runner` | any definition -> answers with citations | only configured tools; evidence gate; citations checked against retrieved docs; passages framed as data |

## Agent definition

The product the factory ships is pure data (`app/schemas/agent.py`): prompt sections (assembled
into the system prompt), in/out-of-scope topics, knowledge base (documents, chunking, embedding),
retrieval (strategy, top-k, threshold, hybrid weight, query expansion), tool bindings with reasons,
output contract, citation policy, refusal policy (evidence gate), generation settings, groundability
warnings and a changelog. The optimizer edits these fields; it never regenerates the agent.

## Scoring

Fixed for every iteration (`app/evaluation/scoring.py`). Headline = pass rate. A case passes only
if the refuse/answer decision is right, ≥ 66 % of key facts are present, grounding ≥ 0.6, the
expected source is cited, and nothing is hallucinated (contradicted facts, numbers absent from the
evidence, fabricated citations, unsupported claims).

## Persistence and resilience

* Structured records: SQLAlchemy (SQLite locally, Supabase Postgres in production).
* Files, knowledge-base indexes (chunks + embedding matrix) and all artifacts: object storage
  (local folder or a private Supabase Storage bucket). Nothing permanent lives on the Render disk.
* Every stage reads inputs from storage and writes outputs back, so stages can be re-run
  individually; runs left running by a restart are marked *interrupted* and can be resumed from
  the Agent Generation page.
* Access control: each user gets a workspace token (hashed in the DB). Documents, runs, agents
  and reports are scoped to the workspace; public demos are read-only for everyone.
