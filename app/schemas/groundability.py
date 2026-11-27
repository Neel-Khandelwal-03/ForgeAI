from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.coerce import as_str, enum_token

SupportStatus = Literal["supported", "partially_supported", "unsupported"]


class EvidenceRef(BaseModel):
    doc_name: str
    chunk_id: str
    quote: str = ""
    score: float = 0.0
    quote_verified: bool = False


class RequirementCheck(BaseModel):
    requirement: str
    kind: Literal["topic", "functional", "tool"] = "topic"
    status: SupportStatus
    llm_status: SupportStatus | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)
    supported_by_tool: str | None = None
    max_retrieval_score: float = 0.0
    rationale: str = ""
    action: Literal["answer", "answer_with_caveat", "refuse"] = "answer"
    downgraded: bool = False


class GroundabilityReport(BaseModel):
    checks: list[RequirementCheck] = Field(default_factory=list)
    supported: list[str] = Field(default_factory=list)
    partially_supported: list[str] = Field(default_factory=list)
    unsupported: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    blocking: bool = False
    coverage: float = 0.0


class LLMGroundVerdict(BaseModel):
    """LLM output for one requirement."""

    status: SupportStatus
    quote: str = ""
    rationale: str = ""

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, v):
        t = enum_token(v, ("supported", "partially_supported", "unsupported", "partial", "not_supported"))
        return {"partial": "partially_supported", "not_supported": "unsupported"}.get(t, t)

    @field_validator("quote", "rationale", mode="before")
    @classmethod
    def _strs(cls, v):
        return as_str(v)
