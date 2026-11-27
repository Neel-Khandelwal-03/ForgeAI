from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.coerce import as_str, enum_token

FailureCategory = Literal["retrieval_miss", "prompt_defect", "hallucination", "wrong_refusal", "citation_failure"]
FAILURE_CATEGORIES: tuple[str, ...] = (
    "retrieval_miss", "prompt_defect", "hallucination", "wrong_refusal", "citation_failure"
)


class FailureDiagnosis(BaseModel):
    test_id: str
    category: FailureCategory
    subtype: str = ""
    root_cause: str
    evidence: dict = Field(default_factory=dict)


class AppliedChange(BaseModel):
    target: str
    before: Any = None
    after: Any = None
    reason: str
    addresses_categories: list[str] = Field(default_factory=list)
    addresses_tests: list[str] = Field(default_factory=list)


class IterationLog(BaseModel):
    iteration: int
    agent_version_before: int
    agent_version_after: int
    failed_test_ids: list[str]
    failures: list[FailureDiagnosis]
    category_counts: dict[str, int]
    root_cause_summary: str
    changes: list[AppliedChange]
    score_before: float
    score_after: float | None = None
    dev_before: float | None = None
    dev_after: float | None = None
    holdout_before: float | None = None
    holdout_after: float | None = None
    kept: bool = True
    decision: str = ""
    tokens_used: int = 0


class OptimizationHistory(BaseModel):
    iterations: list[IterationLog] = Field(default_factory=list)
    stopped_reason: str = ""
    best_version: int = 1
    acceptance_pass_rate: float = 0.85


class CriticPatch(BaseModel):
    """LLM output: one targeted prompt rule edit."""

    section: Literal["grounding_rules", "refusal_rules", "citation_rules", "format_rules", "tool_rules", "extra_rules"]
    rule: str
    rationale: str = ""

    @field_validator("section", mode="before")
    @classmethod
    def _section(cls, v):
        return enum_token(v, ("grounding_rules", "refusal_rules", "citation_rules", "format_rules", "tool_rules", "extra_rules"), "extra_rules")

    @field_validator("rule", "rationale", mode="before")
    @classmethod
    def _strs(cls, v):
        return as_str(v)
