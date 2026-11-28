"""Factory orchestrator: runs the stages of a factory run with persisted state.

Every stage reads its inputs from, and writes its outputs to, storage, so a run
can be resumed stage-by-stage (the API exposes each stage) and survives restarts.
Used identically by the REST API (in background workers) and the CLI.
"""

from __future__ import annotations

import traceback
from typing import Callable

from app.core.config import Settings, get_settings
from app.core.errors import ForgeError, ValidationFailed
from app.core.llm.base import LLMClient, UsageMeter
from app.core.llm.providers import build_client
from app.core.logging import get_logger
from app.evaluation.evaluator import run_evaluation
from app.evaluation.generator import generate_eval_set
from app.evaluation.judge import Judge
from app.generator.generator import generate_agent
from app.groundability.guard import run_groundability
from app.ingestion.extract import extract, profile
from app.interviewer.interviewer import build_requirements, collect_answers, draft_questions, requirements_artifacts
from app.interviewer.render import groundability_markdown
from app.optimizer.diagnose import classify_failure
from app.optimizer.optimizer import Optimizer
from app.pipeline.context import FactoryContext
from app.reporting.report import build_report, report_markdown, scorecard_markdown
from app.retrieval.kb import build_or_load_index
from app.schemas.agent import AgentDefinition, DocumentRef
from app.schemas.evaluation import EvalCase, EvalDataset, Scorecard
from app.schemas.groundability import GroundabilityReport
from app.schemas.optimization import IterationLog, OptimizationHistory
from app.schemas.requirements import ClarifyingQuestion, InterviewDraft, RequirementsDocument
from app.storage.repository import Repository

log = get_logger(__name__)

STAGES = ["inspect", "interview", "requirements", "groundability", "generate", "eval_generate", "evaluate", "optimize", "report"]


class Factory:
    def __init__(self, repo: Repository, *, settings: Settings | None = None, llm_factory: Callable[[], LLMClient] | None = None):
        self.repo = repo
        self.settings = settings or get_settings()
        self.llm_factory = llm_factory or (lambda: build_client(self.settings))
        self._clients: dict[str, LLMClient] = {}
        self._partial_logs: dict[str, list] = {}

    # ---- helpers ---------------------------------------------------------------------------
    def _llm(self, run_id: str) -> LLMClient:
        if run_id not in self._clients:
            client = self.llm_factory()
            run = self.repo.get_run(run_id, check_access=False)
            usage = (run.get("state") or {}).get("usage") or {}
            if usage:
                meter = UsageMeter(calls=usage.get("calls", 0), prompt_tokens=usage.get("prompt_tokens", 0),
                                   completion_tokens=usage.get("completion_tokens", 0), latency_s=usage.get("latency_s", 0.0),
                                   by_stage=usage.get("by_stage", {}))
                client.meter = meter
            self._clients[run_id] = client
        return self._clients[run_id]

    def _progress(self, run_id: str) -> Callable[[str], None]:
        def p(msg: str) -> None:
            log.info("[%s] %s", run_id, msg)
            try:
                self.repo.update_run(run_id, event=msg)
            except Exception:  # progress must never break a stage
                pass
        return p

    def _stage(self, run_id: str, name: str, status: str, detail: str = "") -> None:
        patch = {"usage": self._llm(run_id).meter.snapshot()} if run_id in self._clients else None
        self.repo.update_run(run_id, stage=name, stage_status=(name, status, detail), state_patch=patch, status="running" if status == "running" else None)

    def context(self, run_id: str) -> FactoryContext:
        run = self.repo.get_run(run_id, check_access=False)
        docs, refs, profiles = [], [], []
        for doc_id in run["document_ids"]:
            d = self.repo.get_document(doc_id, run["workspace_id"])
            data = self.repo.load_document_bytes(d)
            ext = extract(d["doc_id"], d["filename"], data)
            docs.append(ext)
            refs.append(DocumentRef(doc_id=d["doc_id"], filename=d["filename"], file_type=d["file_type"], sha256=d["sha256"], storage_key=d["storage_key"]))
            profiles.append(profile(ext, d["size_bytes"], data))
        if not docs:
            raise ValidationFailed("the run has no documents")
        return FactoryContext(run_id=run_id, brief=run["brief"], llm=self._llm(run_id), docs=docs, doc_refs=refs, profiles=profiles,
                              settings=self.settings, progress=self._progress(run_id), seed=sum(map(ord, run_id)) % 10_000)

    def _guard(self, run_id: str, stage: str, fn: Callable[[], object]):
        try:
            self._stage(run_id, stage, "running")
            out = fn()
            self._stage(run_id, stage, "completed")
            return out
        except ForgeError as exc:
            self._fail(run_id, stage, f"{exc.code}: {exc.message}")
            raise
        except Exception as exc:  # unexpected: log full trace, store a sanitized message
            log.error("stage %s failed for %s:\n%s", stage, run_id, traceback.format_exc())
            self._fail(run_id, stage, f"internal error in stage '{stage}' ({type(exc).__name__})")
            raise

    def _fail(self, run_id: str, stage: str, message: str) -> None:
        self.repo.update_run(run_id, status="failed", error=message, stage_status=(stage, "failed", message), event=f"FAILED at {stage}: {message}",
                             state_patch={"usage": self._llm(run_id).meter.snapshot()} if run_id in self._clients else None)

    # ---- stages ------------------------------------------------------------------------------
    def stage_interview(self, run_id: str) -> InterviewDraft:
        def go():
            ctx = self.context(run_id)
            self.repo.save_artifact(run_id, "documents.json", [p.model_dump() for p in ctx.profiles])
            self._stage(run_id, "inspect", "completed", f"{len(ctx.docs)} documents inspected")
            draft = draft_questions(ctx)
            self.repo.save_artifact(run_id, "interview.json", draft.model_dump())
            return draft
        draft = self._guard(run_id, "interview", go)
        self.repo.update_run(run_id, status="awaiting_input", state_patch={"questions": [q.model_dump() for q in draft.questions], "understood_purpose": draft.understood_purpose},
                             event=f"Interviewer asked {len(draft.questions)} question(s)")
        return draft

    def stage_requirements(self, run_id: str, answers: dict[str, str] | None = None, ask=None) -> tuple[RequirementsDocument, GroundabilityReport]:
        def go():
            ctx = self.context(run_id)
            draft = InterviewDraft.model_validate(self.repo.load_artifact(run_id, "interview.json"))
            clar = collect_answers(draft.questions, answers, ask)
            req = build_requirements(ctx, clar)
            self._stage(run_id, "requirements", "completed")
            self._stage(run_id, "groundability", "running")
            ground, req = run_groundability(ctx, req)
            self.repo.save_artifact(run_id, "requirements.json", req.model_dump())
            self.repo.save_artifact(run_id, "requirements.md", requirements_artifacts(req)[1], text=True)
            self.repo.save_artifact(run_id, "groundability.json", ground.model_dump())
            self.repo.save_artifact(run_id, "groundability.md", groundability_markdown(ground), text=True)
            self._stage(run_id, "groundability", "completed", f"coverage {ground.coverage:.0%}, {len(ground.unsupported)} unsupported")
            return req, ground
        req, ground = self._guard(run_id, "requirements", go)
        run = self.repo.get_run(run_id, check_access=False)
        needs_approval = bool(run["options"].get("require_approval"))
        status = "awaiting_approval" if (needs_approval or ground.blocking) else "paused"
        self.repo.update_run(run_id, status=status, state_patch={"groundability_summary": {"coverage": ground.coverage, "unsupported": ground.unsupported,
                             "partially_supported": ground.partially_supported, "blocking": ground.blocking, "warnings": ground.warnings[:10]},
                             "agent_name": req.agent_name}, event="Requirements and groundability report ready" + (" - BLOCKING: documents do not match the brief" if ground.blocking else ""))
        return req, ground

    def approve_requirements(self, run_id: str, edits: dict | None) -> RequirementsDocument:
        req = RequirementsDocument.model_validate(self.repo.load_artifact(run_id, "requirements.json"))
        if edits:
            allowed = {"agent_name", "objective", "scope", "target_audience", "tone", "must_answer_topics", "must_refuse_topics", "functional_requirements", "response_format", "tool_requirements"}
            data = req.model_dump()
            for k, v in edits.items():
                if k in allowed:
                    data[k] = v
            req = RequirementsDocument.model_validate(data)
        req.approved_by_user = True
        self.repo.save_artifact(run_id, "requirements.json", req.model_dump())
        self.repo.save_artifact(run_id, "requirements.md", requirements_artifacts(req)[1], text=True)
        return req

    def stage_generate(self, run_id: str, *, force: bool = False) -> AgentDefinition:
        def go():
            ctx = self.context(run_id)
            req = RequirementsDocument.model_validate(self.repo.load_artifact(run_id, "requirements.json"))
            ground = GroundabilityReport.model_validate(self.repo.load_artifact(run_id, "groundability.json"))
            if ground.blocking and not force:
                raise ValidationFailed("Groundability guard: the documents do not support any must-answer topic. Upload matching documents or pass force=true.")
            definition, notes = generate_agent(ctx, req, ground)
            ctx.progress("Generator: building knowledge base index")
            build_or_load_index(self.repo.store, definition.knowledge_base, docs=ctx.docs)
            self.repo.save_artifact(run_id, "agent_v1.json", definition.model_dump())
            self.repo.save_artifact(run_id, "generation_notes.json", notes)
            run = self.repo.get_run(run_id, check_access=False)
            self.repo.save_agent(run["workspace_id"], definition.model_dump(), run_id=run_id, status="generated")
            return definition
        d = self._guard(run_id, "generate", go)
        self.repo.update_run(run_id, status="paused", agent_id=d.agent_id, state_patch={"agent_name": d.name, "tools": d.tool_names}, event=f"Agent '{d.name}' generated with tools {d.tool_names or 'none'}")
        return d

    def stage_eval_generate(self, run_id: str) -> EvalDataset:
        def go():
            ctx = self.context(run_id)
            req = RequirementsDocument.model_validate(self.repo.load_artifact(run_id, "requirements.json"))
            ds = generate_eval_set(ctx, req)
            self.repo.save_artifact(run_id, "eval_dataset.json", ds.model_dump())
            return ds
        ds = self._guard(run_id, "eval_generate", go)
        self.repo.update_run(run_id, status="paused", state_patch={"eval_stats": ds.stats}, event=f"{len(ds.cases)} evaluation cases generated")
        return ds

    def _calibration_context(self, ctx: FactoryContext):
        chunks = {c.chunk_id: c for c in ctx.probe_index().chunks}

        def lookup(case: EvalCase) -> str:
            return "\n\n".join(f"(file: {e.doc_name}) {chunks[e.chunk_id].text if e.chunk_id in chunks else e.quote}" for e in case.evidence)
        return lookup

    def _evaluate(self, run_id: str, definition: AgentDefinition, ds: EvalDataset, iteration: int, label: str, ctx: FactoryContext | None = None) -> Scorecard:
        llm = self._llm(run_id)
        card = run_evaluation(definition, ds, llm, self.repo.store, iteration=iteration, label=label, concurrency=self.settings.EVAL_CONCURRENCY,
                              judge=Judge(llm, seed=13), calibration_context=self._calibration_context(ctx) if ctx else None, progress=self._progress(run_id))
        self.repo.save_artifact(run_id, f"scorecard_iter{iteration}.json", card.model_dump())
        self.repo.save_artifact(run_id, f"scorecard_iter{iteration}.md", scorecard_markdown(card), text=True)
        return card

    def stage_evaluate(self, run_id: str) -> Scorecard:
        def go():
            ctx = self.context(run_id)
            d = AgentDefinition.model_validate(self.repo.load_artifact(run_id, "agent_v1.json"))
            ds = EvalDataset.model_validate(self.repo.load_artifact(run_id, "eval_dataset.json"))
            return self._evaluate(run_id, d, ds, 0, "initial", ctx)
        card = self._guard(run_id, "evaluate", go)
        self.repo.update_run(run_id, status="paused", state_patch={"scores": [{"iteration": 0, "pass_rate": card.metrics["pass_rate"], "dev": card.by_split.get("dev", {}).get("pass_rate"), "holdout": card.by_split.get("holdout", {}).get("pass_rate")}],
                                                  "judge_sanity": card.judge_sanity}, event=f"Initial evaluation: pass rate {card.metrics['pass_rate']:.0%}")
        return card

    def stage_optimize(self, run_id: str) -> dict:
        def go():
            ctx = self.context(run_id)
            d1 = AgentDefinition.model_validate(self.repo.load_artifact(run_id, "agent_v1.json"))
            ds = EvalDataset.model_validate(self.repo.load_artifact(run_id, "eval_dataset.json"))
            initial = Scorecard.model_validate(self.repo.load_artifact(run_id, "scorecard_iter0.json"))
            req = RequirementsDocument.model_validate(self.repo.load_artifact(run_id, "requirements.json"))
            ground = GroundabilityReport.model_validate(self.repo.load_artifact(run_id, "groundability.json"))
            notes = self.repo.load_artifact(run_id, "generation_notes.json")
            cards = [initial]
            run = self.repo.get_run(run_id, check_access=False)
            ws = run["workspace_id"]

            def on_iteration(log_: IterationLog, card: Scorecard, cand: AgentDefinition):
                cards.append(card)
                self.repo.save_artifact(run_id, f"agent_v{cand.version}.json", cand.model_dump())
                scores = (self.repo.get_run(run_id, check_access=False)["state"].get("scores") or []) + [
                    {"iteration": log_.iteration, "pass_rate": log_.score_after, "dev": log_.dev_after, "holdout": log_.holdout_after, "kept": log_.kept}]
                self.repo.update_run(run_id, state_patch={"scores": scores, "usage": self._llm(run_id).meter.snapshot()},
                                     event=f"Iteration {log_.iteration}: {log_.decision}")
                partial = OptimizationHistory(iterations=(self._partial_logs.get(run_id, []) + [log_]))
                self._partial_logs[run_id] = partial.iterations
                self.repo.save_artifact(run_id, "optimization_log.json", partial.model_dump())

            self._partial_logs[run_id] = []
            opt = Optimizer(self._llm(run_id), self.repo.store, ds, lambda d, it: self._evaluate(run_id, d, ds, it, f"iteration {it}"),
                            max_iterations=self.settings.MAX_OPT_ITERATIONS, acceptance=self.settings.ACCEPTANCE_PASS_RATE,
                            min_gain=self.settings.MIN_ITERATION_GAIN, objective=req.objective, progress=self._progress(run_id), on_iteration=on_iteration)
            final_def, final_card, history = opt.run(d1, initial)
            self.repo.save_artifact(run_id, "optimization_log.json", history.model_dump())
            self.repo.save_artifact(run_id, "agent_final.json", final_def.model_dump())
            self._stage(run_id, "optimize", "completed", history.stopped_reason)
            self._stage(run_id, "report", "running")
            try:
                index = build_or_load_index(self.repo.store, final_def.knowledge_base)
            except Exception:
                index = None
            cases = {c.test_id: c for c in ds.cases}
            final_failures = [classify_failure(r, cases[r.test_id], final_def, index) for r in final_card.results if not r.passed and not r.infra_error]
            usage = self._llm(run_id).meter.snapshot()
            rep = build_report(run_id=run_id, brief=run["brief"], req=req, ground=ground, initial_def=d1, final_def=final_def, dataset=ds,
                               scorecards=cards, final_card=final_card, history=history, final_failures=final_failures,
                               tool_decisions=notes.get("tool_decisions", []), usage=usage,
                               extras={"final_scorecard_iteration": final_card.iteration})
            self.repo.save_artifact(run_id, "report.json", rep)
            self.repo.save_artifact(run_id, "report.md", report_markdown(rep, req, ground), text=True)
            self.repo.save_agent(ws, final_def.model_dump(), run_id=run_id, status="ready", final_score=final_card.metrics.get("pass_rate"))
            return rep
        rep = self._guard(run_id, "optimize", go)
        self._stage(run_id, "report", "completed")
        s = rep["scores"]
        self.repo.update_run(run_id, status="completed", final_score=s["final_pass_rate"], agent_id=rep["final_agent_definition"]["agent_id"],
                             state_patch={"summary": {"initial_pass_rate": s["initial_pass_rate"], "final_pass_rate": s["final_pass_rate"],
                                                      "iterations": len(rep["optimization_history"]["iterations"]), "stopped_reason": rep["optimization_history"]["stopped_reason"],
                                                      "agent_name": rep["final_agent_definition"]["name"], "tools": [t["name"] for t in rep["final_agent_definition"]["tools"]]},
                                          "usage": self._llm(run_id).meter.snapshot()},
                             event=f"Completed: final pass rate {s['final_pass_rate']:.0%}")
        return rep

    # ---- full unattended run ---------------------------------------------------------------
    def run_all(self, run_id: str, *, answers: dict[str, str] | None = None, ask=None, force: bool = False, start_at: str = "interview") -> dict:
        order = ["interview", "requirements", "generate", "eval_generate", "evaluate", "optimize"]
        for stage in order[order.index(start_at):]:
            if stage == "interview":
                self.stage_interview(run_id)
            elif stage == "requirements":
                _, ground = self.stage_requirements(run_id, answers, ask)
                if ground.blocking and not force:
                    self.repo.update_run(run_id, status="awaiting_approval", event="Stopped: the documents do not support the brief (groundability guard)")
                    return {"status": "blocked", "groundability": ground.model_dump()}
            elif stage == "generate":
                self.stage_generate(run_id, force=force)
            elif stage == "eval_generate":
                self.stage_eval_generate(run_id)
            elif stage == "evaluate":
                self.stage_evaluate(run_id)
            elif stage == "optimize":
                return self.stage_optimize(run_id)
        return {}
