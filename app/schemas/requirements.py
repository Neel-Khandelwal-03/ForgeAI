from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MAX_QUESTIONS = 5


class ClarifyingQuestion(BaseModel):
    id: str = ""
    question: str
    why: str = ""
    category: str = "other"
    default_assumption: str = ""
    answer: str | None = None
    answer_source: Literal["user", "assumed"] | None = None


class InterviewDraft(BaseModel):
    """LLM output of the interviewer's first pass."""

    understood_purpose: str = ""
    already_known: list[str] = Field(default_factory=list)
    questions: list[ClarifyingQuestion] = Field(default_factory=list)


class RequirementsDraft(BaseModel):
    """LLM output for the requirements document (validated, then enriched)."""

    agent_name: str
    objective: str
    scope: str
    target_audience: str
    tone: str
    must_answer_topics: list[str] = Field(default_factory=list)
    must_refuse_topics: list[str] = Field(default_factory=list)
    functional_requirements: list[str] = Field(default_factory=list)
    response_format: str = "Concise answer in plain language followed by source citations."
    tool_requirements: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)

    @field_validator("must_answer_topics", "must_refuse_topics", "functional_requirements", "tool_requirements", "assumptions", mode="before")
    @classmethod
    def _coerce_list(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            return [p.strip(" -•") for p in v.replace(";", "\n").splitlines() if p.strip(" -•")]
        return [str(x.get("name") or x.get("topic") or x) if isinstance(x, dict) else str(x) for x in v]


class RequirementsDocument(RequirementsDraft):
    brief: str
    knowledge_sources: list[str] = Field(default_factory=list)
    clarifications: list[ClarifyingQuestion] = Field(default_factory=list)
    unsupported_topics: list[str] = Field(default_factory=list)
    partially_supported_topics: list[str] = Field(default_factory=list)
    approved_by_user: bool = False
