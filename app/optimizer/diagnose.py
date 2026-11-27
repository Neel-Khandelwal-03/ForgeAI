"""Failure classification for the critic-optimizer loop (deterministic).

Categories (assignment): retrieval miss / prompt defect / hallucination / wrong refusal,
plus citation failure. The classifier looks at *where* the pipeline broke, using the
retrieval diagnostics recorded by the judge, so the fix can be targeted.
"""

from __future__ import annotations

from app.retrieval.index import KnowledgeIndex
from app.schemas.agent import AgentDefinition
from app.schemas.evaluation import CaseResult, EvalCase
from app.schemas.optimization import FailureDiagnosis


def classify_failure(result: CaseResult, case: EvalCase, definition: AgentDefinition, index: KnowledgeIndex | None = None) -> FailureDiagnosis:
    dbg = result.retrieval_debug or {}
    facts_in_ctx = dbg.get("facts_in_context") or []
    evidence_present = bool(facts_in_ctx) and any(facts_in_ctx)
    expected_rank = dbg.get("expected_source_rank")
    gate = str(dbg.get("evidence_gate", ""))
    diag_rank = None
    diag_score = None
    if index is not None and case.expected_sources and not evidence_present:
        diag_rank, diag_score = index.rank_of_doc(case.question, case.expected_sources[0], definition.retrieval)
    ev = {"expected_source_rank": expected_rank, "facts_in_context": facts_in_ctx, "evidence_gate": gate,
          "rank_in_top30": diag_rank, "score_at_rank": diag_score, "top_k": definition.retrieval.top_k,
          "threshold": definition.retrieval.similarity_threshold}

    def d(cat, sub, cause):
        return FailureDiagnosis(test_id=result.test_id, category=cat, subtype=sub, root_cause=cause, evidence=ev)

    if result.error and "agent" in (result.failure_reasons[0] if result.failure_reasons else ""):
        return d("prompt_defect", "runtime_error", f"agent failed to produce an answer ({result.error[:80]})")

    if case.expect_refusal:
        if not result.refused:
            return d("wrong_refusal", "under_refusal", "answered a question the documents cannot support instead of declining")
        return d("hallucination", "fabricated_citation", "declined but attached fabricated citations")

    tool_needed = case.expected_tool and case.expected_tool not in result.tools_used
    if result.refused and not (case.expected_behavior == "clarify_or_answer" and "clarif" in result.explanation.lower()):
        if gate.startswith("refused"):
            return d("retrieval_miss", "evidence_gate", f"deterministic evidence gate refused ({gate})")
        if not evidence_present and case.key_facts:
            return d("retrieval_miss", "refused_missing_evidence", "the needed passage was not retrieved, so the agent (correctly) had nothing to answer from")
        if tool_needed and case.expected_tool not in definition.tool_names:
            return d("prompt_defect", "tool_missing", f"answer needs the {case.expected_tool} tool which is not attached")
        if tool_needed:
            return d("prompt_defect", "tool_not_used", f"refused instead of calling {case.expected_tool}")
        return d("wrong_refusal", "over_refusal", "refused although the retrieved passages contained the answer")

    if not evidence_present and case.key_facts and result.correctness_score < 0.66 and not case.expected_tool:
        cause = "expected source not in retrieved passages" if expected_rank is None else "expected source retrieved but the passage with the key facts was not"
        return d("retrieval_miss", "missing_evidence", cause + (" (model then answered anyway)" if result.hallucination else ""))
    if tool_needed and result.correctness_score < 0.66:
        if case.expected_tool not in definition.tool_names:
            return d("prompt_defect", "tool_missing", f"answer needs the {case.expected_tool} tool which is not attached")
        return d("prompt_defect", "tool_not_used", f"did not call {case.expected_tool} although the answer requires it")
    if result.hallucination:
        if any("fabricated citation" in r for r in result.hallucination_reasons) and len(result.hallucination_reasons) == 1:
            return d("citation_failure", "fabricated_citation", "cited a document it did not receive")
        return d("hallucination", "unsupported_content", "; ".join(result.hallucination_reasons)[:200] or "content not supported by evidence")
    if result.correctness_score >= 0.66 and result.grounding_score >= 0.6 and result.citation_score < 0.5:
        return d("citation_failure", "missing_or_wrong_citation", "correct answer but expected source not cited")
    if not dbg.get("parse_ok", True):
        return d("prompt_defect", "output_contract", "reply did not follow the JSON output contract")
    return d("prompt_defect", "incomplete_answer", "evidence was retrieved but the answer omitted or garbled expected facts")
