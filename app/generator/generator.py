"""Module 3 - Agent generator.

Produces a complete, Pydantic-validated declarative ``AgentDefinition``:

* persona, scope and domain rules written by the model;
* grounding / refusal / citation rules from fixed templates;
* chunking and retrieval parameters chosen from document statistics;
* tools chosen by a three-gate process - model proposal, a separate strict
  verifier call, and deterministic preconditions and keyword vetoes - so only
  the tools the brief actually needs are attached.
"""

from __future__ import annotations

import statistics

from pydantic import BaseModel, Field, field_validator

from app.schemas.coerce import as_list, as_str

from app.core.errors import ForgeError
from app.core.llm.structured import generate_structured
from app.core.prompts import pair
from app.embeddings.providers import get_embedder
from app.generator import templates
from app.pipeline.context import FactoryContext
from app.retrieval.kb import kb_fingerprint
from app.schemas.agent import (
    AgentDefinition, ChunkingConfig, CitationPolicy, EmbeddingConfig, KnowledgeBaseConfig, OutputContract,
    PromptSections, RefusalPolicy, RetrievalConfig, ToolBinding,
)
from app.schemas.groundability import GroundabilityReport
from app.schemas.requirements import RequirementsDocument
from app.storage.repository import new_id
from app.tools.registry import REGISTRY


class GeneratedSpec(BaseModel):
    name: str
    description: str = ""
    role: str
    audience_and_tone: str = ""
    scope: str = ""
    domain_rules: list[str] = Field(default_factory=list)
    format_rules: list[str] = Field(default_factory=list)
    tools: list[dict] = Field(default_factory=list)

    @field_validator("name", "description", "role", "audience_and_tone", "scope", mode="before")
    @classmethod
    def _strs(cls, v):
        return as_str(v)

    @field_validator("domain_rules", "format_rules", mode="before")
    @classmethod
    def _rules(cls, v):
        return [as_str(x) for x in as_list(v)]

    @field_validator("tools", mode="before")
    @classmethod
    def _tools(cls, v):
        if isinstance(v, dict):  # {"csv_lookup": "reason", ...}
            v = [{"name": k, "reason": as_str(r)} for k, r in v.items()]
        return [{"name": t, "reason": ""} if isinstance(t, str) else t for t in as_list(v)]


class ToolVerdict(BaseModel):
    required: bool
    topic: str = ""
    reason: str = ""


def choose_chunking(ctx: FactoryContext) -> ChunkingConfig:
    prose = [d for d in ctx.docs if d.table is None]
    if prose:
        paras = [len(p) for d in prose for p in d.text.split("\n\n") if p.strip()]
        median_para = statistics.median(paras) if paras else 400
        size = 700 if median_para < 350 else 900 if median_para < 800 else 1200
    else:
        size = 900
    tables = [d.table for d in ctx.docs if d.table is not None]
    max_cols = max((len(t.columns) for t in tables), default=0)
    rows_per_chunk = 3 if max_cols > 8 else 5
    return ChunkingConfig(strategy="recursive", chunk_size=size, chunk_overlap=int(size * 0.15), csv_rows_per_chunk=rows_per_chunk)


def choose_retrieval(ctx: FactoryContext, embedding_provider: str) -> RetrievalConfig:
    lexical_only = embedding_provider == "hashing"
    return RetrievalConfig(
        strategy="hybrid",
        top_k=6 if len(ctx.docs) >= 3 else 5,
        similarity_threshold=0.1,
        hybrid_alpha=0.3 if lexical_only else 0.55,
        query_expansion=False,
        max_context_chars=7000,
    )


def _registry_text() -> str:
    return "\n".join(f"- {t.name}: {t.description} Needed when: {t.when_needed}" for t in REGISTRY.values())


def _requirements_text(req: RequirementsDocument) -> str:
    return "\n".join([
        f"Objective: {req.objective}", f"Scope: {req.scope}", f"Audience: {req.target_audience}", f"Tone: {req.tone}",
        "Must-answer topics: " + "; ".join(req.must_answer_topics),
        "Must-refuse topics: " + "; ".join(req.must_refuse_topics),
        "Partially supported (answer with caveats): " + "; ".join(req.partially_supported_topics or ["none"]),
        "Functional requirements: " + "; ".join(req.functional_requirements),
        "Tool requirements: " + "; ".join(req.tool_requirements or ["none"]),
        f"Response format: {req.response_format}",
    ])


def select_tools(ctx: FactoryContext, req: RequirementsDocument, ground: GroundabilityReport, proposals: list[dict]) -> tuple[list[ToolBinding], list[dict]]:
    proposed = {str(p.get("name", "")).strip(): p for p in proposals if isinstance(p, dict)}
    req_text = " ".join([req.objective, req.scope, *req.must_answer_topics, *req.tool_requirements, *req.functional_requirements])
    csv_docs = {d.filename for d in ctx.docs if d.table is not None}
    bindings: list[ToolBinding] = []
    decisions: list[dict] = []
    for tool in REGISTRY.values():
        d = {"tool": tool.name, "proposed_by_model": tool.name in proposed}
        pre_ok, pre_reason = tool.preconditions(ctx.doc_types)
        d["preconditions"] = "ok" if pre_ok else pre_reason
        needed_by_check = any(c.supported_by_tool == tool.name for c in ground.checks)
        grounded_in_csv = tool.name == "csv_lookup" and any(
            c.status != "unsupported" and any(e.doc_name in csv_docs for e in c.evidence) for c in ground.checks if c.kind == "topic"
        )
        d["deterministic_signal"] = "tool requirement matched" if needed_by_check else "topics grounded in CSV" if grounded_in_csv else "none"
        candidate = pre_ok and (tool.name in proposed or needed_by_check or grounded_in_csv)
        mentions = tool.keyword_guard(req_text)
        d["keyword_guard"] = "pass" if mentions else "veto"
        if candidate and tool.relevance_keywords and not mentions:
            candidate = False
            d["final"] = False
            d["reason"] = "Vetoed: nothing in the requirements relates to this tool's purpose."
            decisions.append(d)
            continue
        if not candidate:
            d["final"] = False
            d["reason"] = "Not proposed and no requirement needs it." if pre_ok else f"Precondition failed: {pre_reason}."
            decisions.append(d)
            continue
        reason = str(proposed.get(tool.name, {}).get("reason") or d["deterministic_signal"])
        system, user = pair(
            "agent_generator", "tool_verify_", objective=req.objective, topics="; ".join(req.must_answer_topics),
            tool_requirements="; ".join(req.tool_requirements or ["none"]), documents=", ".join(ctx.doc_names),
            tool_name=tool.name, tool_description=tool.description, tool_when=tool.when_needed, reason=reason,
        )
        try:
            v = generate_structured(ctx.llm, system=system, user=user, schema=ToolVerdict, stage="generate", role="judge", max_tokens=300)
        except ForgeError:
            v = ToolVerdict(required=needed_by_check or grounded_in_csv, reason="verifier unavailable; used deterministic signal")
        d["verifier"] = {"required": v.required, "topic": v.topic, "reason": v.reason}
        keep = v.required or (needed_by_check and bool(req.tool_requirements))
        d["final"] = keep
        d["reason"] = (v.reason if v.required else "Kept: the requester stated a matching tool requirement." if keep else f"Rejected by verifier: {v.reason}")
        if keep:
            topics = list(proposed.get(tool.name, {}).get("serves_topics") or ([v.topic] if v.topic else []))
            config = {"tables": sorted(csv_docs)} if tool.name == "csv_lookup" else {}
            bindings.append(ToolBinding(name=tool.name, reason=d["reason"][:300], serves_topics=[str(t) for t in topics][:5], config=config))
        decisions.append(d)
    return bindings, decisions


def generate_agent(ctx: FactoryContext, req: RequirementsDocument, ground: GroundabilityReport, *, agent_id: str | None = None) -> tuple[AgentDefinition, dict]:
    ctx.progress("Generator: drafting agent persona and rules")
    system, user = pair("agent_generator", requirements=_requirements_text(req), documents=", ".join(ctx.doc_names), tools=_registry_text())
    spec = generate_structured(ctx.llm, system=system, user=user, schema=GeneratedSpec, stage="generate", temperature=0.2, max_tokens=2000)

    ctx.progress("Generator: selecting tools")
    tools, decisions = select_tools(ctx, req, ground, spec.tools)

    embedder = get_embedder()  # resolves fallbacks; record what is really used
    chunking = choose_chunking(ctx)
    retrieval = choose_retrieval(ctx, embedder.provider)
    agent_id = agent_id or new_id("agent")
    kb_id = f"{agent_id}_{kb_fingerprint([r.sha256 for r in ctx.doc_refs], chunking, embedder.provider, embedder.model)}"

    caveat_rules = []
    if req.partially_supported_topics:
        caveat_rules.append("For these partially documented topics, state only what the documents say and note the gap: " + "; ".join(req.partially_supported_topics[:6]) + ".")
    refuse_topics = list(dict.fromkeys(req.must_refuse_topics))
    sections = PromptSections(
        role=spec.role.strip() or f"You are {spec.name}, an assistant for {req.target_audience}.",
        audience_and_tone=spec.audience_and_tone.strip() or f"Audience: {req.target_audience}. Tone: {req.tone}.",
        scope=spec.scope.strip() or req.scope,
        grounding_rules=list(templates.GROUNDING_RULES),
        refusal_rules=list(templates.REFUSAL_RULES),
        citation_rules=list(templates.CITATION_RULES),
        format_rules=list(templates.FORMAT_RULES) + [r for r in spec.format_rules[:3] if r.strip()],
        tool_rules=list(templates.TOOL_RULES) if tools else [],
        extra_rules=[r for r in spec.domain_rules[:5] if r.strip()] + caveat_rules,
    )
    definition = AgentDefinition(
        agent_id=agent_id,
        version=1,
        name=(spec.name or req.agent_name).strip()[:80],
        description=(spec.description or req.objective).strip()[:300],
        factory_run_id=ctx.run_id,
        prompt_sections=sections,
        in_scope_topics=req.must_answer_topics,
        out_of_scope_topics=refuse_topics,
        knowledge_base=KnowledgeBaseConfig(
            kb_id=kb_id, documents=ctx.doc_refs, chunking=chunking,
            embedding=EmbeddingConfig(provider=embedder.provider, model=embedder.model),
        ),
        retrieval=retrieval,
        tools=tools,
        output_contract=OutputContract(),
        citation_policy=CitationPolicy(style="Cite the source file name in square brackets, e.g. [" + ctx.doc_names[0] + "]."),
        refusal_policy=RefusalPolicy(refuse_topics=[], min_evidence_score=0.12),
        groundability_warnings=ground.warnings[:20],
        changelog=["v1: generated by ForgeAI from requirements"],
    )
    AgentDefinition.model_validate(definition.model_dump())  # round-trip validation of the final JSON
    return definition, {"tool_decisions": decisions, "spec": spec.model_dump()}
