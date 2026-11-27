"""Declarative agent definition: the product the factory ships.

A definition is pure data. The generic runner (``app.runner``) turns any valid
definition into a working agent; nothing about a specific demo is hard-coded.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

REGISTERED_TOOLS = ("csv_lookup", "calculator", "weather", "current_datetime")
SCHEMA_VERSION = "1.0"


class DocumentRef(BaseModel):
    doc_id: str
    filename: str
    file_type: str
    sha256: str
    storage_key: str = ""


class ChunkingConfig(BaseModel):
    strategy: Literal["recursive", "fixed", "sentence"] = "recursive"
    chunk_size: int = Field(default=900, ge=200, le=4000)
    chunk_overlap: int = Field(default=150, ge=0, le=1000)
    csv_rows_per_chunk: int = Field(default=5, ge=1, le=100)

    @model_validator(mode="after")
    def _overlap_smaller(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self


class EmbeddingConfig(BaseModel):
    provider: str
    model: str


class KnowledgeBaseConfig(BaseModel):
    kb_id: str
    documents: list[DocumentRef]
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    embedding: EmbeddingConfig

    @field_validator("documents")
    @classmethod
    def _non_empty(cls, v):
        if not v:
            raise ValueError("knowledge base must reference at least one document")
        return v


class RetrievalConfig(BaseModel):
    strategy: Literal["dense", "bm25", "hybrid"] = "hybrid"
    top_k: int = Field(default=5, ge=1, le=20)
    similarity_threshold: float = Field(default=0.2, ge=0.0, le=1.0)
    hybrid_alpha: float = Field(default=0.5, ge=0.0, le=1.0)
    query_expansion: bool = False
    max_context_chars: int = Field(default=7000, ge=1000, le=40000)


class ToolBinding(BaseModel):
    name: str
    reason: str
    serves_topics: list[str] = Field(default_factory=list)
    config: dict = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _registered(cls, v):
        if v not in REGISTERED_TOOLS:
            raise ValueError(f"unknown tool '{v}'; registry has {REGISTERED_TOOLS}")
        return v


class OutputContract(BaseModel):
    format: Literal["json"] = "json"
    fields: dict[str, str] = Field(
        default_factory=lambda: {
            "answer": "string - the reply shown to the user",
            "citations": "list of source document file names the answer relies on",
            "refused": "boolean - true when the question is declined",
            "refusal_reason": "string or null",
        }
    )
    max_answer_words: int = Field(default=180, ge=20, le=1000)
    style: str = "Plain language. Bullet points for lists."


class CitationPolicy(BaseModel):
    required: bool = True
    min_citations: int = Field(default=1, ge=0, le=5)
    style: str = "Cite the source document file name in square brackets, e.g. [leave_policy.pdf]."
    only_retrieved_sources: bool = True


class RefusalPolicy(BaseModel):
    refuse_when_no_evidence: bool = True
    min_evidence_score: float = Field(default=0.15, ge=0.0, le=1.0)
    refuse_topics: list[str] = Field(default_factory=list)
    refusal_message: str = (
        "I can't answer that from the documents I have been given. Please contact the responsible team."
    )


class GenerationConfig(BaseModel):
    temperature: float = Field(default=0.0, ge=0.0, le=1.5)
    max_tokens: int = Field(default=700, ge=64, le=4096)
    max_tool_steps: int = Field(default=3, ge=0, le=6)


class PromptSections(BaseModel):
    """The system prompt is assembled from sections so fixes can be targeted."""

    role: str
    audience_and_tone: str
    scope: str
    grounding_rules: list[str]
    refusal_rules: list[str]
    citation_rules: list[str]
    format_rules: list[str]
    tool_rules: list[str] = Field(default_factory=list)
    extra_rules: list[str] = Field(default_factory=list)


class AgentDefinition(BaseModel):
    schema_version: str = SCHEMA_VERSION
    agent_id: str
    version: int = 1
    name: str
    description: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    factory_run_id: str | None = None
    prompt_sections: PromptSections
    system_prompt: str = ""
    in_scope_topics: list[str] = Field(default_factory=list)
    out_of_scope_topics: list[str] = Field(default_factory=list)
    knowledge_base: KnowledgeBaseConfig
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    tools: list[ToolBinding] = Field(default_factory=list)
    output_contract: OutputContract = Field(default_factory=OutputContract)
    citation_policy: CitationPolicy = Field(default_factory=CitationPolicy)
    refusal_policy: RefusalPolicy = Field(default_factory=RefusalPolicy)
    generation: GenerationConfig = Field(default_factory=GenerationConfig)
    groundability_warnings: list[str] = Field(default_factory=list)
    changelog: list[str] = Field(default_factory=list)

    @field_validator("tools")
    @classmethod
    def _unique_tools(cls, v):
        names = [t.name for t in v]
        if len(names) != len(set(names)):
            raise ValueError("duplicate tool bindings")
        return v

    @model_validator(mode="after")
    def _assemble_prompt(self):
        if not self.system_prompt:
            self.system_prompt = assemble_system_prompt(self)
        return self

    @property
    def tool_names(self) -> list[str]:
        return [t.name for t in self.tools]

    def rebuild_prompt(self) -> None:
        self.system_prompt = assemble_system_prompt(self)


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items if i.strip())


def assemble_system_prompt(d: AgentDefinition) -> str:
    s = d.prompt_sections
    doc_names = ", ".join(x.filename for x in d.knowledge_base.documents)
    parts = [
        f"# Role\n{s.role}",
        f"# Audience and tone\n{s.audience_and_tone}",
        f"# Scope\n{s.scope}",
    ]
    if d.in_scope_topics:
        parts.append("# Topics you answer\n" + _bullets(d.in_scope_topics))
    if d.out_of_scope_topics or d.refusal_policy.refuse_topics:
        topics = list(dict.fromkeys(d.out_of_scope_topics + d.refusal_policy.refuse_topics))
        parts.append("# Topics you must decline\n" + _bullets(topics))
    parts.append(f"# Knowledge sources\nYour only knowledge sources are these documents: {doc_names}.")
    parts.append("# Grounding rules\n" + _bullets(s.grounding_rules))
    parts.append("# Refusal rules\n" + _bullets(s.refusal_rules + [f'When you decline, say: "{d.refusal_policy.refusal_message}"']))
    parts.append("# Citation rules\n" + _bullets(s.citation_rules + [d.citation_policy.style]))
    if d.tools:
        parts.append("# Tools\n" + _bullets(s.tool_rules or ["Use a tool only when the passages cannot answer directly."]))
    if s.extra_rules:
        parts.append("# Additional rules\n" + _bullets(s.extra_rules))
    parts.append("# Output format\n" + _bullets(s.format_rules + [f"Keep the answer under {d.output_contract.max_answer_words} words."]))
    return "\n\n".join(parts)
