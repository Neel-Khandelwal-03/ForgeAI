"""Request/response models for the REST API."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from app.core.config import get_settings


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody


class WorkspaceCreate(BaseModel):
    name: str = Field(default="workspace", max_length=120)


class WorkspaceCreated(BaseModel):
    workspace_id: str
    token: str
    note: str = "Keep this token: it is the only way to access this workspace's documents, agents and reports."


class _BriefMixin(BaseModel):
    brief: str = Field(min_length=20)
    document_ids: list[str] = Field(min_length=1, max_length=50)

    @field_validator("brief")
    @classmethod
    def _brief_len(cls, v: str) -> str:
        v = v.strip()
        if len(v) > get_settings().MAX_BRIEF_CHARS:
            raise ValueError(f"brief is longer than {get_settings().MAX_BRIEF_CHARS} characters")
        return v


class CreateAgentRequest(_BriefMixin):
    unattended: bool = True
    require_approval: bool = False
    answers: dict[str, str] | None = None


class InterviewStartRequest(_BriefMixin):
    require_approval: bool = True


class InterviewAnswerRequest(BaseModel):
    run_id: str
    answers: dict[str, str] = Field(default_factory=dict)
    auto_continue: bool = False


class GenerateRequest(BaseModel):
    run_id: str
    requirements_edits: dict | None = None
    force: bool = False
    auto_continue: bool = True


class RunStageRequest(BaseModel):
    run_id: str


class ChatTurn(BaseModel):
    role: str
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class RunAccepted(BaseModel):
    run_id: str
    status: str
    poll: str
