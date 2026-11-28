from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.coerce import as_list, as_str, wrap_items

EvalCategory = Literal[
    "answerable", "multi_fact", "multi_doc", "ambiguous", "out_of_scope", "hallucination_probe", "tool_use"
]
ExpectedBehavior = Literal["answer", "refuse", "clarify_or_answer"]
REFUSAL_CATEGORIES = {"out_of_scope", "hallucination_probe"}


class EvidenceQuote(BaseModel):
    doc_name: str
    chunk_id: str = ""
    quote: str = ""


class CaseValidation(BaseModel):
    evidence_verified: bool = False
    fact_support: float = 0.0
    checks: list[str] = Field(default_factory=list)


class EvalCase(BaseModel):
    test_id: str
    question: str
    category: EvalCategory
    expected_behavior: ExpectedBehavior
    expect_refusal: bool
    expected_answer: str = ""
    key_facts: list[str] = Field(default_factory=list)
    expected_sources: list[str] = Field(default_factory=list)
    evidence: list[EvidenceQuote] = Field(default_factory=list)
    expected_tool: str | None = None
    split: Literal["dev", "holdout"] = "dev"
    validation: CaseValidation = Field(default_factory=CaseValidation)
    notes: str = ""


class EvalDataset(BaseModel):
    dataset_id: str
    run_id: str | None = None
    created_at: str
    cases: list[EvalCase]
    stats: dict = Field(default_factory=dict)


# ---- raw LLM output shapes used by the eval generator ---------------------------


class GeneratedQA(BaseModel):
    question: str
    answer: str = ""
    key_facts: list[str] = Field(default_factory=list)
    evidence_quote: str = ""

    @field_validator("key_facts", mode="before")
    @classmethod
    def _facts(cls, v):
        return [as_str(x) for x in as_list(v)]

    @field_validator("answer", "evidence_quote", "question", mode="before")
    @classmethod
    def _strs(cls, v):
        return as_str(v)


class _ItemList(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _wrap(cls, data):
        return wrap_items(data)


class GeneratedQAList(_ItemList):
    items: list[GeneratedQA] = Field(default_factory=list)


class GeneratedNegative(BaseModel):
    question: str
    why_unanswerable: str = ""

    @model_validator(mode="before")
    @classmethod
    def _from_str(cls, data):
        return {"question": data} if isinstance(data, str) else data


class GeneratedNegativeList(_ItemList):
    items: list[GeneratedNegative] = Field(default_factory=list)


class GeneratedCalc(BaseModel):
    question: str
    expression: str
    row_reference: str = ""
    answer_template: str = ""

    @field_validator("expression", "row_reference", "answer_template", mode="before")
    @classmethod
    def _strs(cls, v):
        return as_str(v)


class GeneratedCalcList(_ItemList):
    items: list[GeneratedCalc] = Field(default_factory=list)


# ---- judging ----------------------------------------------------------------------


class FactVerdict(BaseModel):
    fact: str
    verdict: Literal["present", "absent", "contradicted"]
    method: str = "llm"


class CaseResult(BaseModel):
    test_id: str
    category: EvalCategory
    split: str = "dev"
    question: str
    expected_behavior: ExpectedBehavior
    expect_refusal: bool
    expected_answer: str = ""
    expected_sources: list[str] = Field(default_factory=list)
    actual_answer: str
    refused: bool
    citations: list[str] = Field(default_factory=list)
    retrieved_sources: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    grounding_score: float = 0.0
    correctness_score: float = 0.0
    citation_score: float = 0.0
    refusal_score: float = 0.0
    hallucination: bool = False
    hallucination_reasons: list[str] = Field(default_factory=list)
    fact_verdicts: list[FactVerdict] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    case_score: float = 0.0
    passed: bool = False
    failure_reasons: list[str] = Field(default_factory=list)
    explanation: str = ""
    retrieval_debug: dict = Field(default_factory=dict)
    latency_s: float = 0.0
    error: str | None = None
    infra_error: bool = False  # provider failure (rate limit/outage): excluded from scores


class Scorecard(BaseModel):
    iteration: int
    agent_version: int
    label: str = ""
    results: list[CaseResult]
    metrics: dict[str, Any] = Field(default_factory=dict)
    by_category: dict[str, dict[str, Any]] = Field(default_factory=dict)
    by_split: dict[str, dict[str, Any]] = Field(default_factory=dict)
    judge_sanity: dict = Field(default_factory=dict)
    scoring_formula: str = ""


# ---- judge LLM output shapes --------------------------------------------------------


class LLMFactCheck(BaseModel):
    verdicts: list[dict] = Field(default_factory=list)


class LLMGroundingCheck(BaseModel):
    claims: list[dict] = Field(default_factory=list)
