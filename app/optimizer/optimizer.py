"""Module 6 - Critic-optimizer loop.

run evals -> classify every dev-split failure -> apply targeted fixes (never a full
regeneration) -> re-run the SAME eval set -> keep the change only if the dev score
did not regress -> log everything. At most three iterations (hard cap).

The holdout split is never shown to the optimizer; its score is reported to
expose overfitting. Fixes that were already tried are not retried.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Callable

from pydantic import BaseModel, Field, field_validator

from app.schemas.coerce import as_list, as_str

from app.core.config import MAX_OPTIMIZATION_ITERATIONS
from app.core.errors import BudgetExceeded, ForgeError
from app.core.llm.base import LLMClient
from app.core.llm.structured import generate_structured
from app.core.prompts import render
from app.retrieval.kb import build_or_load_index, kb_fingerprint
from app.retrieval.text import numbers_in, tokenize
from app.schemas.agent import AgentDefinition
from app.schemas.evaluation import EvalDataset, Scorecard
from app.schemas.optimization import AppliedChange, CriticPatch, FailureDiagnosis, IterationLog, OptimizationHistory
from app.optimizer.diagnose import classify_failure
from app.storage.objects import ObjectStore
from app.schemas.agent import ToolBinding
from app.generator.templates import TOOL_RULES
from app.tools.registry import get_tool

FIX_RULES = {
    "over_refusal": ("refusal_rules", "If the CONTEXT contains information relevant to the question, answer with it (even partially) instead of declining; decline only when nothing in the CONTEXT or tools addresses the question."),
    "under_refusal": ("refusal_rules", "Before answering, check that the CONTEXT explicitly states the requested information. If it does not, decline - never fill the gap with general knowledge or typical practice."),
    "hallucination": ("grounding_rules", "Every number, name, date or code in your answer must appear in the CONTEXT or a TOOL RESULT. If a detail is not stated there, say the documents do not specify it."),
    "citation": ("citation_rules", "Put the exact file name of every passage you used in the \"citations\" list, copied from the 'file:' label of the passage (for example {example})."),
    "tool_not_used": ("tool_rules", "When a question asks about a specific record (by name, code or number) or needs arithmetic, call the matching tool first and base the answer on its TOOL RESULT."),
    "output_contract": ("format_rules", "Your entire reply must be a single JSON object with the keys answer, citations, refused and refusal_reason. Do not write anything outside the JSON."),
}


class _Topics(BaseModel):
    topics: list[str] = Field(default_factory=list)

    @field_validator("topics", mode="before")
    @classmethod
    def _coerce(cls, v):
        return [as_str(x) for x in as_list(v)]


def _score(card: Scorecard, split: str | None = None) -> float:
    if split:
        return float(card.by_split.get(split, {}).get("pass_rate", 0.0))
    return float(card.metrics.get("pass_rate", 0.0))


def _mean(card: Scorecard, split: str) -> float:
    return float(card.by_split.get(split, {}).get("mean_case_score", 0.0))


class Optimizer:
    def __init__(self, llm: LLMClient, store: ObjectStore, dataset: EvalDataset, evaluate: Callable[[AgentDefinition, int], Scorecard],
                 *, max_iterations: int = 3, acceptance: float = 0.85, min_gain: float = 0.0, objective: str = "",
                 progress: Callable[[str], None] = lambda m: None, on_iteration: Callable[[IterationLog, Scorecard, AgentDefinition], None] | None = None):
        self.llm = llm
        self.store = store
        self.dataset = dataset
        self.cases = {c.test_id: c for c in dataset.cases}
        self.evaluate = evaluate
        self.max_iterations = min(max_iterations, MAX_OPTIMIZATION_ITERATIONS)
        self.acceptance = acceptance
        self.min_gain = min_gain
        self.objective = objective
        self.progress = progress
        self.on_iteration = on_iteration
        self.tried: set[str] = set()
        self.tried_rules: list[str] = []
        self._llm_enabled = True
        self._probe_def: AgentDefinition | None = None
        self._probe_card: Scorecard | None = None
        self.index = None  # the current agent's knowledge index (set per iteration)
        self._eval_questions = [c.question for c in dataset.cases]
        self._eval_numbers = set().union(*[numbers_in(" ".join(c.key_facts)) for c in dataset.cases]) if dataset.cases else set()

    # ---- leak guard ----------------------------------------------------------------------
    def leaks_eval_content(self, text: str) -> bool:
        if numbers_in(text) & self._eval_numbers:
            return True
        toks = tokenize(text, keep_stopwords=True)
        grams = {" ".join(toks[i : i + 5]) for i in range(max(0, len(toks) - 4))}
        for q in self._eval_questions:
            qt = tokenize(q, keep_stopwords=True)
            if grams & {" ".join(qt[i : i + 5]) for i in range(max(0, len(qt) - 4))}:
                return True
        return False

    # ---- fixes -----------------------------------------------------------------------------
    def _add_rule(self, d: AgentDefinition, section: str, rule: str, reason: str, cats: list[str], tests: list[str], changes: list[AppliedChange]) -> None:
        key = f"rule:{section}:{rule[:60]}"
        current = list(getattr(d.prompt_sections, section))
        if key in self.tried or any(rule[:50].lower() in r.lower() for r in current) or self._similar_rule_tried(rule):
            return
        self.tried.add(key)
        self.tried_rules.append(rule)
        setattr(d.prompt_sections, section, current + [rule])
        changes.append(AppliedChange(target=f"prompt_sections.{section}", before=f"{len(current)} rules", after=f"+ {rule}", reason=reason, addresses_categories=cats, addresses_tests=tests))

    def _similar_rule_tried(self, rule: str, threshold: float = 0.5) -> bool:
        a = set(tokenize(rule))
        for r in self.tried_rules:
            b = set(tokenize(r))
            if a and b and len(a & b) / len(a | b) >= threshold:
                return True
        return False

    def _set(self, d: AgentDefinition, path: str, value, reason: str, cats: list[str], tests: list[str], changes: list[AppliedChange]) -> bool:
        obj_path, attr = path.rsplit(".", 1)
        obj = d
        for part in obj_path.split("."):
            obj = getattr(obj, part)
        before = getattr(obj, attr)
        key = f"set:{path}={value}"
        if before == value or key in self.tried:
            return False
        self.tried.add(key)
        setattr(obj, attr, value)
        changes.append(AppliedChange(target=path, before=before, after=value, reason=reason, addresses_categories=cats, addresses_tests=tests))
        return True

    def _retrieval_fixes(self, d: AgentDefinition, fails: list[FailureDiagnosis], changes: list[AppliedChange]) -> None:
        tests = [f.test_id for f in fails]
        r = d.retrieval
        gate = [f for f in fails if f.subtype == "evidence_gate"]
        if gate:
            self._set(d, "refusal_policy.min_evidence_score", round(max(0.02, d.refusal_policy.min_evidence_score * 0.5), 3),
                      "the deterministic evidence gate refused questions whose answers exist", ["retrieval_miss"], [f.test_id for f in gate], changes)
        ranks = [f.evidence.get("rank_in_top30") for f in fails]
        beyond = [x for x in ranks if x and x > r.top_k]
        within = [f for f in fails if f.evidence.get("rank_in_top30") and f.evidence["rank_in_top30"] <= r.top_k]
        absent = [f for f in fails if not f.evidence.get("rank_in_top30")]
        n_changes = 0
        if beyond:
            new_k = min(20, max(r.top_k + 3, sorted(beyond)[len(beyond) // 2]))
            n_changes += self._set(d, "retrieval.top_k", new_k, f"expected source ranked {sorted(beyond)} - beyond top_k={r.top_k}", ["retrieval_miss"], tests, changes)
        if within and r.similarity_threshold > 0.03:
            n_changes += self._set(d, "retrieval.similarity_threshold", round(r.similarity_threshold * 0.5, 3),
                                   "expected source was ranked within top_k but filtered out by the similarity threshold", ["retrieval_miss"], [f.test_id for f in within], changes)
        if absent and n_changes < 2:
            if not r.query_expansion and self._set(d, "retrieval.query_expansion", True, "expected source not found in the top 30: add query rephrasings", ["retrieval_miss"], [f.test_id for f in absent], changes):
                n_changes += 1
            elif d.knowledge_base.chunking.chunk_size > 500:
                c = d.knowledge_base.chunking
                new_size = max(400, int(c.chunk_size * 0.7))
                if self._set(d, "knowledge_base.chunking.chunk_size", new_size, "facts buried in long chunks: re-chunk smaller", ["retrieval_miss"], [f.test_id for f in absent], changes):
                    self._set(d, "knowledge_base.chunking.chunk_overlap", min(int(new_size * 0.2), new_size - 50), "keep overlap proportional to new chunk size", ["retrieval_miss"], [], changes)
                    n_changes += 1
            if n_changes < 2 and r.strategy == "hybrid":
                self._set(d, "retrieval.hybrid_alpha", round(max(0.2, r.hybrid_alpha - 0.15), 2), "weight lexical matching more for exact terms and codes", ["retrieval_miss"], [f.test_id for f in absent], changes)

    def _critic_rule(self, d: AgentDefinition, fails: list[FailureDiagnosis], card: Scorecard, changes: list[AppliedChange]) -> None:
        if not self._llm_enabled:
            if len(self.tried_rules) < 6:
                changes.append(AppliedChange(target="prompt_sections.extra_rules", reason="(dry run) critic rule", addresses_categories=["prompt_defect"]))
            return
        results = {r.test_id: r for r in card.results}
        examples = []
        for f in fails[:4]:
            r = results[f.test_id]
            examples.append(f"- Question: {r.question}\n  Answer given: {r.actual_answer[:300]}\n  Judge: {r.explanation[:200]}\n  Diagnosis: {f.root_cause}")
        section = "extra_rules"
        try:
            for attempt in range(2):
                patch = generate_structured(
                    self.llm, system=render("optimizer", "critic_system"),
                    user=render("optimizer", "critic_user", section=section, current_rules="\n".join(getattr(d.prompt_sections, section)) or "(none)", examples="\n".join(examples)),
                    schema=CriticPatch, stage="optimize", temperature=0.3 if attempt else 0.1, max_tokens=300,
                )
                rule = " ".join(patch.rule.split())[:300]
                if rule and not self.leaks_eval_content(rule):
                    self._add_rule(d, patch.section if patch.section in FIX_RULES_SECTIONS else section, rule, f"critic: {patch.rationale[:200]}", ["prompt_defect"], [f.test_id for f in fails], changes)
                    return
        except ForgeError:
            return

    def _is_in_scope(self, d: AgentDefinition, label: str) -> bool:
        """Reject a refusal label that names something the agent must answer or that its documents cover."""
        lt = set(tokenize(label))
        for topic in d.in_scope_topics:
            tt = set(tokenize(topic))
            if lt and tt and len(lt & tt) / min(len(lt), len(tt)) >= 0.5:
                return True
        if self.index is not None:
            hits = self.index.search(label, d.retrieval.model_copy(update={"similarity_threshold": 0.0}), top_k=1)
            if hits and (hits[0].lexical_score or 0) >= 0.67:
                return True
        return False

    def _refusal_topics(self, d: AgentDefinition, fails: list[FailureDiagnosis], card: Scorecard, changes: list[AppliedChange]) -> None:
        if not self._llm_enabled:
            return
        qs = [r.question for r in card.results if r.test_id in {f.test_id for f in fails}]
        try:
            out = generate_structured(self.llm, system=render("optimizer", "topics_system"),
                                      user=render("optimizer", "topics_user", objective=self.objective, questions="\n".join(f"- {q}" for q in qs[:6])),
                                      schema=_Topics, stage="optimize", max_tokens=200)
        except ForgeError:
            return
        new = [t.strip() for t in out.topics[:3] if t.strip() and not self.leaks_eval_content(t)]
        new = [t for t in new if t not in d.refusal_policy.refuse_topics and not self._is_in_scope(d, t)]
        if new and f"topics:{'|'.join(new)}" not in self.tried:
            self.tried.add(f"topics:{'|'.join(new)}")
            before = list(d.refusal_policy.refuse_topics)
            d.refusal_policy.refuse_topics = before + new
            changes.append(AppliedChange(target="refusal_policy.refuse_topics", before=before, after=d.refusal_policy.refuse_topics,
                                         reason="answered requests that should be declined; added abstracted topic labels (leak-guarded)", addresses_categories=["wrong_refusal"], addresses_tests=[f.test_id for f in fails]))

    PRIORITY = ("retrieval_miss", "hallucination", "wrong_refusal", "citation_failure", "prompt_defect")

    def focus(self, diagnoses: list[FailureDiagnosis]) -> list[FailureDiagnosis]:
        """Pick the failures of ONE category to fix this iteration: the most frequent category whose
        fixes have not all been tried (ties broken by PRIORITY). One category per iteration keeps
        before/after scores attributable to a single kind of change."""
        counts = Counter(f.category for f in diagnoses)
        order = sorted(counts, key=lambda c: (-counts[c], self.PRIORITY.index(c)))
        for cat in order:
            subset = [f for f in diagnoses if f.category == cat]
            probe = self.apply_fixes(self._probe_def, subset, self._probe_card, dry_run=True)[1]
            if probe:
                return subset
        return diagnoses

    def apply_fixes(self, current: AgentDefinition, diagnoses: list[FailureDiagnosis], card: Scorecard, dry_run: bool = False) -> tuple[AgentDefinition, list[AppliedChange]]:
        if dry_run:  # evaluate which changes WOULD apply without consuming "tried" state or LLM calls
            saved_tried, saved_rules = set(self.tried), list(self.tried_rules)
            saved_llm = self._llm_enabled
            self._llm_enabled = False
            try:
                return self.apply_fixes(current, diagnoses, card)
            finally:
                self.tried, self.tried_rules, self._llm_enabled = saved_tried, saved_rules, saved_llm
        d = current.model_copy(deep=True)
        changes: list[AppliedChange] = []
        by: dict[str, list[FailureDiagnosis]] = defaultdict(list)
        for f in diagnoses:
            by[f.category].append(f)
            by[f"sub:{f.subtype}"].append(f)

        if by["retrieval_miss"]:
            self._retrieval_fixes(d, by["retrieval_miss"], changes)
        if by["sub:over_refusal"]:
            sec, rule = FIX_RULES["over_refusal"]
            self._add_rule(d, sec, rule, "refused although evidence was retrieved", ["wrong_refusal"], [f.test_id for f in by["sub:over_refusal"]], changes)
            self._set(d, "refusal_policy.min_evidence_score", round(max(0.02, d.refusal_policy.min_evidence_score * 0.6), 3), "loosen the evidence gate after over-refusals", ["wrong_refusal"], [f.test_id for f in by["sub:over_refusal"]], changes)
        if by["sub:under_refusal"]:
            sec, rule = FIX_RULES["under_refusal"]
            self._add_rule(d, sec, rule, "answered questions the documents cannot support", ["wrong_refusal"], [f.test_id for f in by["sub:under_refusal"]], changes)
            self._refusal_topics(d, by["sub:under_refusal"], card, changes)
            if not by["sub:over_refusal"]:
                self._set(d, "refusal_policy.min_evidence_score", round(min(0.4, d.refusal_policy.min_evidence_score + 0.05), 3), "require stronger evidence before answering", ["wrong_refusal"], [f.test_id for f in by["sub:under_refusal"]], changes)
        if by["hallucination"]:
            sec, rule = FIX_RULES["hallucination"]
            self._add_rule(d, sec, rule, "answers contained content not supported by the evidence", ["hallucination"], [f.test_id for f in by["hallucination"]], changes)
            self._set(d, "generation.temperature", 0.0, "deterministic decoding reduces invented detail", ["hallucination"], [f.test_id for f in by["hallucination"]], changes)
            self._set(d, "output_contract.max_answer_words", max(80, int(d.output_contract.max_answer_words * 0.75)), "shorter answers leave less room for unsupported claims", ["hallucination"], [], changes)
        if by["citation_failure"]:
            sec, rule = FIX_RULES["citation"]
            example = "[" + d.knowledge_base.documents[0].filename + "]"
            self._add_rule(d, sec, rule.format(example=example), "correct answers were not attributed to the right source", ["citation_failure"], [f.test_id for f in by["citation_failure"]], changes)
        if by["sub:tool_missing"]:
            for f in by["sub:tool_missing"]:
                name = (self.cases[f.test_id].expected_tool or "")
                if name and name not in d.tool_names:
                    tool = get_tool(name)
                    ok, _ = tool.preconditions([x.file_type for x in d.knowledge_base.documents])
                    key = f"tool:{name}"
                    if ok and key not in self.tried:
                        self.tried.add(key)
                        cfg = {"tables": [x.filename for x in d.knowledge_base.documents if x.file_type == "csv"]} if name == "csv_lookup" else {}
                        d.tools = d.tools + [ToolBinding(name=name, reason=f"attached by optimizer: eval cases needed it ({f.test_id})", config=cfg)]
                        changes.append(AppliedChange(target="tools", before=current.tool_names, after=d.tool_names, reason=f"cases requiring {name} failed because the tool was not attached", addresses_categories=["prompt_defect"], addresses_tests=[f.test_id]))
            if d.tools and not d.prompt_sections.tool_rules:
                d.prompt_sections.tool_rules = list(TOOL_RULES)
        if by["sub:tool_not_used"]:
            sec, rule = FIX_RULES["tool_not_used"]
            self._add_rule(d, sec, rule, "tool-requiring questions were answered without the tool", ["prompt_defect"], [f.test_id for f in by["sub:tool_not_used"]], changes)
        if by["sub:output_contract"]:
            sec, rule = FIX_RULES["output_contract"]
            self._add_rule(d, sec, rule, "replies broke the JSON output contract", ["prompt_defect"], [f.test_id for f in by["sub:output_contract"]], changes)
        other_prompt = [f for f in by["prompt_defect"] if f.subtype in ("incomplete_answer", "runtime_error")]
        if other_prompt:
            self._critic_rule(d, other_prompt, card, changes)

        if changes:
            d.version = current.version + 1
            kb = d.knowledge_base
            if kb.chunking != current.knowledge_base.chunking:
                kb.kb_id = f"{d.agent_id}_{kb_fingerprint([x.sha256 for x in kb.documents], kb.chunking, kb.embedding.provider, kb.embedding.model)}"
            d.changelog = d.changelog + [f"v{d.version}: " + "; ".join(f"{c.target} ({', '.join(c.addresses_categories)})" for c in changes)]
            d.rebuild_prompt()
            AgentDefinition.model_validate(d.model_dump())
        return d, changes

    # ---- loop ---------------------------------------------------------------------------
    def run(self, definition: AgentDefinition, initial: Scorecard) -> tuple[AgentDefinition, Scorecard, OptimizationHistory]:
        history = OptimizationHistory(acceptance_pass_rate=self.acceptance, best_version=definition.version)
        current, card = definition, initial
        for it in range(1, self.max_iterations + 1):
            if _score(card) >= self.acceptance:
                history.stopped_reason = f"acceptance criterion met (pass rate {_score(card):.0%} >= {self.acceptance:.0%})"
                break
            dev_failed = [r for r in card.results if not r.passed and not r.infra_error and r.split == "dev"]
            if not dev_failed:
                history.stopped_reason = "no dev-split failures left to learn from (remaining failures are holdout only)"
                break
            try:
                index = build_or_load_index(self.store, current.knowledge_base)
            except Exception:
                index = None
            self.index = index
            diagnoses = [classify_failure(r, self.cases[r.test_id], current, index) for r in dev_failed]
            counts = Counter(f.category for f in diagnoses)
            self._probe_def, self._probe_card = current, card
            targeted = self.focus(diagnoses)
            self.progress(f"Optimizer iteration {it}: {len(dev_failed)} dev failures {dict(counts)}; fixing {targeted[0].category if targeted else '-'}")
            candidate, changes = self.apply_fixes(current, targeted, card)
            summary = "; ".join(f"{cat}: {n} ({Counter(f.subtype for f in diagnoses if f.category == cat).most_common(1)[0][0]})" for cat, n in counts.most_common())
            log = IterationLog(
                iteration=it, agent_version_before=current.version, agent_version_after=candidate.version,
                failed_test_ids=[r.test_id for r in card.results if not r.passed and not r.infra_error], failures=diagnoses, category_counts=dict(counts),
                root_cause_summary=summary + (f" | this iteration targets: {targeted[0].category}" if targeted else ""), changes=changes, score_before=_score(card), dev_before=_score(card, "dev"), holdout_before=_score(card, "holdout"),
            )
            if not changes:
                log.kept = False
                log.decision = "no untried targeted fix applies to these failures; stopping"
                history.iterations.append(log)
                history.stopped_reason = "no applicable fix left"
                break
            tokens_before = self.llm.meter.total_tokens
            try:
                new_card = self.evaluate(candidate, it)
            except BudgetExceeded:
                log.kept = False
                log.decision = "token budget exhausted during re-evaluation; change discarded"
                history.iterations.append(log)
                history.stopped_reason = "token budget exhausted"
                break
            log.tokens_used = self.llm.meter.total_tokens - tokens_before
            log.score_after = _score(new_card)
            if not new_card.metrics.get("complete", True):
                log.dev_after = _score(new_card, "dev")
                log.holdout_after = _score(new_card, "holdout")
                log.kept = False
                n = new_card.metrics.get("infra_errors")
                log.decision = f"inconclusive: {n} case(s) could not be evaluated (LLM provider errors); change not judged, previous version kept"
                history.iterations.append(log)
                if self.on_iteration:
                    self.on_iteration(log, new_card, candidate)
                history.stopped_reason = "stopped: LLM provider errors (rate limit / quota) made the re-evaluation incomplete"
                break
            log.dev_after = _score(new_card, "dev")
            log.holdout_after = _score(new_card, "holdout")
            improved = (log.dev_after > log.dev_before) or (log.dev_after == log.dev_before and _mean(new_card, "dev") > _mean(card, "dev"))
            if improved:
                log.kept = True
                log.decision = f"kept: dev pass rate {log.dev_before:.0%} -> {log.dev_after:.0%} (holdout {log.holdout_before:.0%} -> {log.holdout_after:.0%})"
                gain = log.dev_after - log.dev_before
                current, card = candidate, new_card
                history.best_version = current.version
            else:
                log.kept = False
                log.decision = f"reverted: dev pass rate {log.dev_before:.0%} -> {log.dev_after:.0%} did not improve"
                gain = 0.0
            history.iterations.append(log)
            if self.on_iteration:
                self.on_iteration(log, new_card, candidate)
            if self.min_gain and gain < self.min_gain and it < self.max_iterations:
                history.stopped_reason = f"early stop: iteration gain {gain:.0%} below budget threshold {self.min_gain:.0%}"
                break
        else:
            history.stopped_reason = history.stopped_reason or f"maximum of {self.max_iterations} iterations reached"
        if not history.stopped_reason:
            history.stopped_reason = f"maximum of {self.max_iterations} iterations reached"
        return current, card, history


FIX_RULES_SECTIONS = {"grounding_rules", "refusal_rules", "citation_rules", "format_rules", "tool_rules", "extra_rules"}
