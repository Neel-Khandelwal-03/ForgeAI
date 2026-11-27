from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.coerce import as_str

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

    @field_validator("questions", mode="before")
    @classmethod
    def _questions(cls, v):
        if isinstance(v, dict):
            v = [v]
        return [{"question": q} if isinstance(q, str) else q for q in (v or [])]

    @field_validator("already_known", mode="before")
    @classmethod
    def _known(cls, v):
        return [as_str(x) for x in (v if isinstance(v, list) else [v] if v else [])]

    @field_validator("understood_purpose", mode="before")
    @classmethod
    def _purpose(cls, v):
        return as_str(v)


class RequirementsDraft(BaseModel):
    """LLM output for the requirements document (validated, then enriched)."""

    @model_validator(mode="before")
    @classmethod
    def _stringify(cls, data):
        if isinstance(data, dict):
            for k in ("agent_name", "objective", "scope", "target_audience", "tone", "response_format"):
                if k in data and not isinstance(data[k], str):
                    data[k] = as_str(data[k])
        return data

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
