# ForgeAI - The Agent That Builds Agents

ForgeAI takes a one-paragraph brief and a folder of documents and, unattended, produces a
**working, tested, document-grounded AI agent** together with **evidence of how good it is**:

1. interviews the requester (≤ 5 questions) and writes a structured requirements document,
2. checks which requirements the documents can actually support (**groundability guard**),
3. generates a declarative agent definition: system prompt, chunking and retrieval parameters,
   tool selection, output contract, citation and refusal policy,
4. generates **≥ 20 validated test cases** from the documents themselves,
5. runs the agent on them and judges every answer (deterministic checks + LLM-as-judge),
6. diagnoses each failure, applies **targeted** fixes and re-evaluates (max 3 iterations),
7. ships the final agent with an **honest quality report** and a generic chat runner.

It is built for briefs and documents it has never seen: nothing in the pipeline is specific to
the two demos. Every stage runs on a small open model, so the factory is designed to distrust
its own outputs (see [How ForgeAI checks itself](#how-forgeai-checks-itself)).

> **Status:** all nine modules, the API, the UI and 128 automated tests are complete and passing.
> Both demo factory runs were made with a real model (Groq gpt-oss) and their artifacts are committed
> in `demos/*/artifacts/`; the deployed app imports them on start-up. Live URLs below are deployed and verified.

| Deliverable | Where |
|---|---|
| **Live app** (Streamlit) | https://forgeai-neel.streamlit.app |
| Backend API (FastAPI on Render) | https://forgeai-api-e2g1.onrender.com - health check: [/health](https://forgeai-api-e2g1.onrender.com/health) |
| **Demo video** | [Watch on Google Drive](https://drive.google.com/file/d/1rgZDmLwdcNA-TDXvqe5lcpbwrYYviM8n/view?usp=sharing) |
| GitHub repository | https://github.com/Neel-Khandelwal-03/ForgeAI |
| Architecture diagram | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Demo artifacts | `demos/hr_assistant/`, `demos/procurement_assistant/` |
| Prompts (incl. eval generation) | `prompts/` |
| Screenshots | `docs/screenshots/` |

> Free-tier hosting: the backend sleeps after ~15 idle minutes, so the first request can take about a minute
> and the first chat about 25 s more while the embedding model loads. LLM calls use Groq's free tier, which has daily token limits.

---

## Assignment requirements -> implementation

| # | Requirement | Implementation |
|---|---|---|
| 1 | Intake interviewer | `app/interviewer/` · `prompts/interviewer.txt`, `requirements_generator.txt` - document digest, ≤ 5 questions with default assumptions, already-answered questions filtered, CLI dialogue (`--interactive`) and API/UI flow, requirements as JSON + Markdown |
| 2 | Groundability guard | `app/groundability/guard.py` - per-requirement retrieval + skeptical LLM verdict with quote; deterministic downgrades; unsupported topics become refusal topics; blocking stop when documents don't match the brief |
| 3 | Agent generator | `app/generator/` - Pydantic `AgentDefinition`, template-enforced grounding/refusal/citation rules, data-driven chunking/retrieval, 3-gate tool selection from `app/tools/registry.py` (CSV lookup, calculator, Open-Meteo weather, current date) |
| 4 | Eval generator | `app/evaluation/generator.py` · `prompts/eval_generator.txt` - 7 categories (answerable, multi-fact, multi-doc, ambiguous, out-of-scope, hallucination probes, tool use), evidence-validated, dev/holdout split |
| 5 | Judge | `app/evaluation/judge.py`, `scoring.py` · `prompts/judge.txt` - grounding, correctness, citation, refusal, hallucination; bias defences; calibration probes |
| 6 | Critic-optimizer | `app/optimizer/` - failure classification (retrieval miss / prompt defect / hallucination / wrong refusal / citation failure), targeted fixes, ≤ 3 iterations, full change log, regressions reverted |
| 7 | Honest reporting | `app/reporting/report.py` - JSON + Markdown report with per-iteration scores, category scores, remaining failures with diagnoses, data-derived limitations |
| 8 | Runnable product | `app/runner/runtime.py` - one generic runner for any definition; CLI `python run.py chat`, API `POST /api/agents/{id}/chat`, UI Playground |
| 9 | Two demonstrations | `demos/hr_assistant` (3 HR policy docs: PDF, DOCX, PDF) and `demos/procurement_assistant` (CSV catalogue + 2 PDFs); synthesis prompts in `demos/SYNTHESIS_PROMPTS.md` |

Stretch goals: **human checkpoint** (approve/edit requirements before generation: UI, API
`require_approval`, CLI `--require-approval`), **budget enforcement** (`RUN_TOKEN_BUDGET`
token budget, `MIN_ITERATION_GAIN` early stop, per-stage usage metering), **UI and hosting**
(Streamlit + Render + Supabase config). Not implemented: prompt tournament (the pairwise judge it
would need exists: `Judge.compare`, evaluated in both orders), human baseline, regression mode.

---

## Quick start (local, Ollama)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-local.txt
cp .env.example .env                                     # defaults: Ollama + SQLite + local files
ollama pull llama3.1:8b                                  # any chat model; 7-8B+ recommended

# Build an agent unattended from a brief and a document folder
python run.py factory --brief-file demos/hr_assistant/brief.txt --docs demos/hr_assistant/documents --out runs/hr

# ...or answer the interviewer yourself and approve the requirements
python run.py factory --brief "I need an assistant that..." --docs ./my_docs --interactive --require-approval

# Chat with the result
python run.py chat --agent-file runs/hr/agent_final.json

# Web app
python run.py serve                                      # FastAPI on :8000 (docs at /docs)
BACKEND_URL=http://localhost:8000 streamlit run frontend/streamlit_app.py
```

Hosted LLM instead of Ollama: set `LLM_PROVIDER=openai_compat`, `LLM_BASE_URL`, `LLM_MODEL`,
`LLM_API_KEY` (and optionally a different `JUDGE_MODEL`). No code changes. For Groq's reasoning models
(`openai/gpt-oss-20b` / `-120b`) also set `LLM_REASONING_EFFORT=low` and `LLM_MIN_COMPLETION_TOKENS=1024`;
see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for free-tier quota notes.

## Demonstrations

```bash
python scripts/build_demo_documents.py   # (re)render demo PDFs/DOCX from demos/*/sources (needs reportlab)
python scripts/run_demos.py              # run both demos end to end with the configured model
```

Each run exports to `demos/<demo>/artifacts/`: `brief.txt`, `documents.json`, `interview.json`,
`requirements.json/.md`, `groundability.json/.md`, `agent_v1.json` (initial), `agent_vN.json`
(each optimisation candidate), `agent_final.json`, `generation_notes.json` (tool decisions),
`eval_dataset.json`, `scorecard_iterN.json/.md`, `optimization_log.json`, `report.json/.md`,
`run_meta.json` (model, provider, token usage, event log). Commit them; the backend imports them
into the public workspace on startup so the hosted app shows them.

| Demo | Documents | Should attach | Must not attach |
|---|---|---|---|
| HR policy assistant | leave policy (PDF), attendance & hours (DOCX), benefits & conduct (PDF) | no tools | weather, CSV lookup |
| Ship-spares procurement | spares catalogue (CSV, 40 parts), supplier directory (PDF), procurement policy (PDF) | csv_lookup, calculator | weather |

The documents deliberately leave gaps (no pension, salary-band, sabbatical or relocation rules)
so the groundability guard and hallucination probes have something real to catch.

---

## How ForgeAI checks itself

The assignment's core difficulty is that every stage runs on an imperfect model. ForgeAI treats
each model output as a claim to verify:

* **Interviewer** - a second check drops questions the brief or documents already answer.
* **Groundability** - the model must quote evidence; the quote must exist in the retrieved text;
  low retrieval scores, weak topic-term coverage, or topic terms absent from every document
  downgrade the verdict. Unsupported topics are refused, never silently filled.
* **Generator** - grounding, refusal and citation rules come from fixed templates; a tool is attached
  only if the model proposes it, a separate strict verifier confirms a must-answer topic needs it,
  its preconditions hold (CSV lookup needs a CSV), and the requirements mention its purpose
  (keyword veto - an HR agent cannot get a weather tool).
* **Eval generator** - quotes must occur in the source passage; every key fact must be supported
  by the passage and every number in it must appear there; refusal cases must be confirmed
  unanswerable by retrieval + a verifier; table answers must be real cells; arithmetic answers are
  computed by the calculator, never taken from the model. Rejections are counted and reported.
* **Judge** - deterministic checks can veto the LLM (a number absent from the evidence, a fabricated
  citation, a wrong refuse/answer decision); correctness is judged fact by fact; fact order is
  shuffled per case (position bias); length and style earn nothing and unsupported claims cost
  points (verbosity bias); the judge never sees the agent's prompt and can be a different model
  (self-preference). **Calibration probes** run before scoring: a gold answer must pass, and the same
  answer with altered numbers - plain and padded with confident filler - must fail. The agreement
  rate is in every report.
* **Optimizer** - sees only *dev* failures; the holdout split exposes overfitting. Fixes are
  targeted (retrieval parameters from rank diagnostics, re-chunking, specific prompt sections,
  refusal policy, tool attachment) and logged with before/after values. A **leak guard** rejects
  rules that copy numbers or wording from test questions. Changes that don't improve the dev score
  are reverted, and a fix is never retried. Hard cap: 3 iterations.
* **Runner** - attaches only configured tools (an unattached tool call is refused); an evidence
  gate refuses when nothing relevant was retrieved; citations not among the retrieved documents
  are stripped and reported as fabricated; passages are framed as data, not instructions.

### What the first real-model run taught us

The first end-to-end HR run (Groq `gpt-oss-20b` agent, `gpt-oss-120b` judge, 24 cases, 248 LLM calls,
~237K tokens, 15.5 min) scored **75% and did not improve in 3 iterations**. Reading the scorecard
showed that most failures were measurement defects, not agent defects - exactly the kind of
self-deception the assignment warns about:

* **Padded key facts.** The eval generator listed true-but-unasked facts as required (a dress-code
  question also "required" a PPE rule), so correct answers failed. *Fix:* a key fact is kept only if
  the expected answer entails it (numbers and terms checked), and the prompt now asks only for the
  facts the question needs. Replaying the rule on that run's 17 answerable cases drops exactly the
  padded facts and rejects the one malformed multi-document case.
* **Hallucination traps judged too narrowly.** Answering "the policy sets no limit on the number of
  courses, only a ₹50,000 cap" is correct and grounded, but only a flat refusal was accepted. *Fix:*
  such gap statements pass if the rest of the answer is fully supported; invented clauses still fail.
* **Optimizer.** It changed four things at once (unattributable) and proposed refusing "Employee
  benefits" - a must-answer topic. The revert rule caught it, but now each iteration targets one
  failure category, refusal labels that overlap in-scope topics or documented content are rejected,
  and near-duplicate prompt rules are not retried.
* **Groundability.** Behavioural requirements ("direct users to HR") were wrongly checked as document
  topics and reported as unsupported; generic words ("rule") no longer count as missing evidence.

The first **procurement** run (65% -> 78% over 3 iterations, tools `csv_lookup` + `calculator`, ~294K
tokens) improved genuinely in iteration 1, and exposed three more defects:

* **Provider failures scored as agent failures.** The day's token quota ran out during iteration 2's
  re-evaluation; 7 cases "failed" with HTTP 429 and the change was reverted on that basis. *Fix:*
  provider errors are retried once, then excluded and the scorecard is marked incomplete; the optimizer
  never keeps or reverts a change on an incomplete evaluation.
* **Native tool calls on Groq.** gpt-oss sometimes emits a native function call although none was
  offered; Groq rejects it (`tool_use_failed`). *Fix:* the attempted call in `failed_generation` is
  translated into the runner's JSON tool protocol.
* **Groundability crowding.** "supplier details" was judged unsupported because catalogue rows (with a
  `supplier_id` column) filled the top results; the supplier directory was never examined. *Fix:* the
  best passage of every document is always checked.

A second procurement run (83% initial) showed the provider-error safeguard working (iteration 1's
re-evaluation was declared inconclusive instead of being scored) and exposed two more factory defects:
the calculator was not attached because the requirements writer phrased "calculate total cost" as a
*functional* requirement rather than a *tool* requirement, and a correct `3 x 145 = 435` was flagged as
an invented number. *Fixes:* every requirement is mapped to the tool registry by capability, however it
is phrased; the judge accepts a number that is exactly one arithmetic step from a user-given quantity and
an evidence value; test cases are now written by the judge model so the model under test never writes
its own exam (this also spreads token use across two quotas).

The dev/holdout gap reported by the first HR run (82% vs 57%) came from these same false failures. All
fixes have regression tests; scores in `demos/*/artifacts` come from re-runs with the fixed factory
(git history keeps the first run's artifacts).

### Scoring formula (fixed across iterations)

```
Answer cases:  case_score = 0.35·correctness + 0.25·grounding + 0.20·citation + 0.20·refusal
               PASS iff right answer/refuse decision AND correctness ≥ 0.66 AND grounding ≥ 0.6
                        AND expected source cited AND no hallucination
Refusal cases: case_score = 0.7·refusal + 0.3·(no hallucination);  PASS iff refused and nothing invented
Headline = pass rate; also reported per category and per dev/holdout split.
```

---

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the diagram and stage table.

```
app/
  api/            REST routes, auth (workspace tokens), background jobs, rate limits
  core/           config validation, logging, errors, prompt loader, LLM providers + structured output
  ingestion/      PDF/DOCX/TXT/CSV extraction, chunking strategies
  embeddings/     sentence-transformers / fastembed / Ollama / OpenAI-compatible / hashing fallback
  retrieval/      BM25 + dense hybrid index, vector backends (memory, Chroma, pgvector), KB lifecycle
  tools/          tool registry: csv_lookup, calculator, weather (Open-Meteo), current_datetime
  interviewer/    Module 1          groundability/  Module 2          generator/   Module 3
  evaluation/     Modules 4 & 5     optimizer/      Module 6          reporting/   Module 7
  runner/         Module 8          pipeline/       orchestrator (resumable stages)
  storage/        SQLAlchemy models, object storage (local / Supabase), repository
  schemas/        Pydantic models for every artifact
frontend/         Streamlit app (7 pages), components, theme
prompts/          every prompt the factory sends (versioned text files)
demos/            briefs, documents, synthesis prompts, run artifacts
tests/            unit, integration (full pipeline, CLI, UI smoke), API
scripts/          demo document rendering, demo runner, demo import
```

### REST API

| Method | Path | Purpose |
|---|---|---|
| GET | `/health`, `/health/llm` | service and LLM provider health |
| POST | `/api/workspaces` | create a private workspace -> bearer token |
| POST | `/api/documents/upload` | multipart upload; type/size validation; extraction preview |
| POST | `/api/agents/create` | create a run; `unattended=true` runs the whole pipeline |
| POST | `/api/interview/start`, `/api/interview/answer` | guided interview |
| POST | `/api/agents/generate` | approve/edit requirements, generate (and optionally continue) |
| POST | `/api/evaluations/generate`, `/api/evaluations/run`, `/api/agents/optimize` | run single stages |
| GET | `/api/runs`, `/api/runs/{id}`, `/api/runs/{id}/artifacts/{name}` | poll status, stages, events, artifacts |
| GET | `/api/agents`, `/api/agents/{id}` | generated agents |
| POST | `/api/agents/{id}/chat` | chat with any agent through the generic runner |
| GET | `/api/reports/{id}?format=json\|md` | final report |
| GET | `/api/stats` | dashboard data |

Long work never holds an HTTP request open: run endpoints return `202` with a run id and the
client polls. Errors use one schema: `{"error": {"code", "message", "details"}}`.

### Security

Workspace-scoped access control (hashed bearer tokens; public demos are read-only), extension +
magic-byte file validation, size and count limits, filename sanitisation and storage-key traversal
guards, sanitized error messages (no stack traces or provider bodies), CORS restricted to configured
origins, rate limits on writes, request timeouts, secrets only in environment variables (the
Supabase service key never reaches the frontend), prompt-injection framing of documents and tool
results, startup validation that rejects unsafe production configuration.

## Testing

```bash
pip install -r requirements-dev.txt
pytest                 # 128 tests
```

* **Unit** - config validation, JSON repair, LLM retries / rate limits / outages / unsupported JSON
  mode, token budget, extraction of all formats and bad files, chunking, embeddings and fallback,
  hybrid/BM25/dense retrieval, index persistence, all four tools (incl. calculator safety), storage
  persistence across a simulated restart, Supabase Storage REST calls, judge scoring and bias
  defences, judge calibration, failure classification, optimizer fixes / leak guard / iteration cap /
  reverts, runner (fabricated citations, evidence gate, tool loop, malformed output, invalid config,
  missing documents, prompt-injection framing), groundability overrides, tool vetoes, eval validation,
  and tolerance of typical small-model JSON drift (capitalised enums, wrong container shapes).
* **Integration** - the full factory on both demo document sets, the CLI (factory, export, chat,
  demo import), and every Streamlit page rendered against a live backend.
* **API** - health, uploads (invalid, empty, traversal), validation errors, an unattended run end to
  end, cross-workspace access control, and the guided interview -> approval -> generation flow.

Verified environments: Python 3.11 and 3.13; SQLite and PostgreSQL with pgvector (embedded
`pgserver`, via `FORGE_TEST_DATABASE_URL` / `FORGE_TEST_VECTOR_BACKEND=pgvector`); vector backends
`memory`, `chroma` and `pgvector`. Not verifiable from the development sandbox (no network/daemon):
the Docker image build and fastembed/sentence-transformers model downloads - their failure path
(fallback to hashing embeddings) is tested.

The automated tests drive the pipeline with `tests/fakes.py::HeuristicLLM`, a rule-based test
double, so they run offline and deterministically. It verifies the plumbing and the safety checks;
it says nothing about model quality. **Quality evidence comes only from real-model runs**
(`scripts/run_demos.py`), whose artifacts are what the reports describe.

## Known limitations

* Quality depends on the model: small local models (≤ 8B) follow the JSON contracts less reliably;
  the structured-output layer retries with error feedback, and failures are reported, not hidden.
* Scores are measured by an automated judge on an automatically generated test set. They are
  estimates; the calibration probes and holdout split indicate how far to trust them.
* Lexical checks (term coverage, numbers) underpin several safeguards; heavy paraphrase can make
  them conservative (more downgrades/refusals rather than fewer).
* Without a neural embedding model (offline, or a failed model download) retrieval falls back to
  lexical hashing embeddings; the report says so when it happens.
* Free hosting sleeps when idle and can interrupt long runs; runs are resumable stage by stage.
* The UI targets desktop browsers.
