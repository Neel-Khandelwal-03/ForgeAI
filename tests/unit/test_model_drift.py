"""Real models drift from the requested JSON shape; the schemas must absorb common drift."""

from __future__ import annotations

from app.core.llm.base import LLMClient
from app.core.llm.structured import generate_structured
from tests.unit.test_factory_units import FnLLM


def _parse(schema, raw):
    return generate_structured(LLMClient(FnLLM(lambda *a: raw)), system="s", user="u", schema=schema, retries=0)


def test_groundability_status_variants():
    from app.schemas.groundability import LLMGroundVerdict

    assert _parse(LLMGroundVerdict, '{"status": "Partially Supported", "quote": ["a", "b"]}').status == "partially_supported"
    assert _parse(LLMGroundVerdict, '{"status": "not supported"}').status == "unsupported"
    assert _parse(LLMGroundVerdict, '{"status": "SUPPORTED", "rationale": null}').status == "supported"


def test_eval_items_shapes():
    from app.schemas.evaluation import GeneratedNegativeList, GeneratedQAList

    single = _parse(GeneratedQAList, '{"question": "How many days?", "answer": 12, "key_facts": "12 days", "evidence_quote": "x"}')
    assert len(single.items) == 1 and single.items[0].key_facts == ["12 days"] and single.items[0].answer == "12"
    renamed = _parse(GeneratedQAList, '{"questions": [{"question": "A?"}, {"question": "B?"}]}')
    assert [i.question for i in renamed.items] == ["A?", "B?"]
    bare = _parse(GeneratedNegativeList, '["Which stocks should I buy?", "Who won the cup?"]')
    assert len(bare.items) == 2


def test_interview_and_requirements_drift():
    from app.schemas.requirements import InterviewDraft, RequirementsDraft

    d = _parse(InterviewDraft, '{"understood_purpose": ["HR", "answers"], "questions": ["Who is the audience?"]}')
    assert d.questions[0].question == "Who is the audience?" and d.understood_purpose == "HR; answers"
    r = _parse(RequirementsDraft, '{"agent_name": "HR Bot", "objective": ["a", "b"], "scope": "s", "target_audience": "staff", "tone": {"style": "plain"},'
                                  ' "must_answer_topics": "leave; benefits", "must_refuse_topics": [{"topic": "legal advice"}]}')
    assert r.must_answer_topics == ["leave", "benefits"] and r.must_refuse_topics == ["legal advice"] and r.tone == "style: plain"


def test_generator_spec_and_critic_drift():
    from app.generator.generator import GeneratedSpec
    from app.schemas.optimization import CriticPatch

    spec = _parse(GeneratedSpec, '{"name": "X", "role": "r", "domain_rules": "Rule one.", "tools": ["csv_lookup"]}')
    assert spec.tools == [{"name": "csv_lookup", "reason": ""}] and spec.domain_rules == ["Rule one."]
    spec2 = _parse(GeneratedSpec, '{"name": "X", "role": "r", "tools": {"calculator": "totals"}}')
    assert spec2.tools[0]["name"] == "calculator"
    assert _parse(CriticPatch, '{"section": "Refusal Rules", "rule": "Decline unknowns."}').section == "refusal_rules"
    assert _parse(CriticPatch, '{"section": "whatever", "rule": "x"}').section == "extra_rules"


def test_judge_handles_unnumbered_verdicts():
    from app.evaluation.judge import Judge
    from app.runner.runtime import AgentResponse
    from tests.unit.test_factory_units import CTX, _case

    def judge_llm(system, user, msgs):
        if "meticulous grader" in system:
            return {"verdicts": [{"verdict": "Present"}]}  # no "n", capitalised
        return {"claims": [{"claim": "12 days of paid sick leave", "support": "supported"}]}

    r = Judge(LLMClient(FnLLM(judge_llm))).judge(_case(), AgentResponse(answer="You get 12 days of paid sick leave [leave_policy.pdf].",
                                                                       citations=["leave_policy.pdf"], context_text=CTX))
    assert r.fact_verdicts[0].verdict == "present" and r.passed
