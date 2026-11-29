"""Module 8 - Generic runnable agent.

``AgentRuntime`` turns ANY valid ``AgentDefinition`` into a working agent:
it loads the knowledge base, attaches only the configured tools, applies the
generated system prompt, retrieves evidence, runs a bounded JSON tool loop,
and returns an answer with validated citations. Nothing here is specific to
the HR or procurement demos.
"""

from __future__ import annotations

import json
import re
import time

from pydantic import BaseModel, Field, field_validator

from app.schemas.coerce import as_list, as_str

from app.core.errors import AgentConfigError, ForgeError
from app.core.llm.base import LLMClient, Message
from app.core.llm.structured import extract_json, generate_structured
from app.core.prompts import render
from app.core.logging import get_logger
from app.retrieval.kb import build_or_load_index, load_extracted
from app.schemas.agent import AgentDefinition
from app.storage.objects import ObjectStore
from app.tools.registry import ToolContext, get_tool

log = get_logger(__name__)

REFUSAL_PATTERNS = re.compile(
    r"(can(?:no|')t (?:answer|help|provide|find)|cannot (?:answer|help|provide|find)|unable to (?:answer|help|provide|find)|"
    r"(?:don't|do not|doesn't|does not) (?:have|contain|include|cover|mention|specify|state|provide)[^.]{0,60}(?:information|details|documents|data|that)|"
    r"not (?:covered|addressed|mentioned|specified|stated|included|available) in (?:the|my|our)|outside (?:my|the|of my) (?:scope|remit)|"
    r"no (?:information|details|data) (?:about|on|regarding)|i(?:'m| am) not able to|beyond (?:my|the) scope|not something i can)",
    re.IGNORECASE,
)
GAP_PATTERNS = re.compile(
    r"(do(?:es)?n['\u2019]?t (?:set|specify|state|mention|provide|include|cover|say|define|list|give|impose|place|establish|contain|name|identify|require)|"
    r"do(?:es)? not (?:set|specify|state|mention|provide|include|cover|say|define|list|give|impose|place|establish|contain|name|identify|require)|"
    r"(?:is|are)n['\u2019]?t (?:specified|stated|mentioned|covered|defined|listed)|(?:is|are) not (?:specified|stated|mentioned|covered|defined|listed)|"
    r"no (?:specific|explicit|stated|fixed) (?:limit|number|rule|figure|amount|date|information|provision)|not (?:specified|stated|mentioned|covered) in)",
    re.IGNORECASE,
)
CLARIFY_PATTERNS = re.compile(r"(could you (?:clarify|specify|tell me)|do you mean|which (?:one|type|kind|policy|part|item)|can you (?:clarify|specify)|please (?:clarify|specify))", re.IGNORECASE)


class ToolCall(BaseModel):
    name: str
    args: dict = Field(default_factory=dict)
    ok: bool = True
    output: str = ""


class RetrievedInfo(BaseModel):
    chunk_id: str
    doc_name: str
    score: float
    preview: str


class AgentResponse(BaseModel):
    answer: str
    citations: list[str] = Field(default_factory=list)
    invalid_citations: list[str] = Field(default_factory=list)
    refused: bool = False
    refusal_reason: str | None = None
    clarification: bool = False
    tools_used: list[ToolCall] = Field(default_factory=list)
    retrieved: list[RetrievedInfo] = Field(default_factory=list)
    context_text: str = ""
    evidence_gate: str = "passed"
    parse_ok: bool = True
    latency_s: float = 0.0


class _Expansions(BaseModel):
    queries: list[str] = Field(default_factory=list)

    @field_validator("queries", mode="before")
    @classmethod
    def _coerce(cls, v):
        return [as_str(x) for x in as_list(v)]


def acknowledges_gap(text: str) -> bool:
    """The answer says the documents do not specify what was asked."""
    return bool(GAP_PATTERNS.search(text or ""))


def detect_refusal(text: str) -> bool:
    return bool(REFUSAL_PATTERNS.search(text or ""))


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class AgentRuntime:
    def __init__(self, definition: AgentDefinition | dict, llm: LLMClient, store: ObjectStore):
        try:
            self.definition = definition if isinstance(definition, AgentDefinition) else AgentDefinition.model_validate(definition)
        except Exception as exc:
            raise AgentConfigError(f"invalid agent definition: {str(exc)[:300]}") from exc
        self.llm = llm
        self.store = store
        d = self.definition
        self.index = build_or_load_index(store, d.knowledge_base)
        self.tools = {b.name: get_tool(b.name) for b in d.tools}  # ONLY configured tools
        tables = {}
        if "csv_lookup" in self.tools:
            for ref in d.knowledge_base.documents:
                if ref.file_type == "csv":
                    ext = load_extracted(store, ref.model_dump())
                    if ext.table is not None:
                        tables[ref.filename] = ext.table
        self.tool_ctx = ToolContext(tables=tables)
        self.doc_names = [r.filename for r in d.knowledge_base.documents]

    # ---------------------------------------------------------------------------------
    def _queries(self, question: str, history: list[dict] | None) -> list[str]:
        queries = [question]
        if history:
            prev = [h["content"] for h in history if h.get("role") == "user"][-1:]
            if prev and len(question.split()) < 8:
                queries.append(prev[0] + " " + question)
        if self.definition.retrieval.query_expansion:
            try:
                exp = generate_structured(
                    self.llm, system=render("runner", "expand_system"), user=render("runner", "expand_user", question=question),
                    schema=_Expansions, stage="agent", max_tokens=200, retries=1,
                )
                queries += [q for q in exp.queries[:2] if isinstance(q, str) and q.strip()]
            except ForgeError:
                pass
        return queries

    def _context(self, hits) -> str:
        budget = self.definition.retrieval.max_context_chars
        parts, used = [], 0
        for i, h in enumerate(hits, start=1):
            c = h.chunk
            loc = f", section: {c.section}" if c.section and c.section != "table rows" else ""
            loc += f", page {c.page}" if c.page else ""
            loc += f", rows {c.row_start}-{c.row_end}" if c.row_start else ""
            block = f"[{i}] (file: {c.doc_name}{loc})\n{c.text}"
            if used + len(block) > budget and parts:
                break
            parts.append(block)
            used += len(block)
        return "\n\n".join(parts)

    def _resolve_citation(self, cite: str, allowed: list[str]) -> str | None:
        n = _norm_name(cite)
        if not n:
            return None
        for a in allowed:
            na = _norm_name(a)
            stem = _norm_name(a.rsplit(".", 1)[0])
            if n == na or n == stem or (len(n) >= 5 and (n in na or na in n)):
                return a
        return None

    # ---------------------------------------------------------------------------------
    def ask(self, question: str, history: list[dict] | None = None) -> AgentResponse:
        started = time.perf_counter()
        d = self.definition
        question = " ".join(str(question).split())[:2000]
        if not question:
            return AgentResponse(answer="Please type a question.", refused=True, refusal_reason="empty question", evidence_gate="empty")
        hits = self.index.search(self._queries(question, history), d.retrieval)
        retrieved = [RetrievedInfo(chunk_id=h.chunk.chunk_id, doc_name=h.chunk.doc_name, score=h.score, preview=h.chunk.text[:240]) for h in hits]
        max_score = max((h.score for h in hits), default=0.0)

        if d.refusal_policy.refuse_when_no_evidence and max_score < d.refusal_policy.min_evidence_score and not self.tools:
            return AgentResponse(
                answer=d.refusal_policy.refusal_message, refused=True, refusal_reason="no relevant passages in the knowledge base",
                retrieved=retrieved, evidence_gate=f"refused: best evidence score {max_score:.2f} < {d.refusal_policy.min_evidence_score:.2f}",
                latency_s=round(time.perf_counter() - started, 3),
            )

        context = self._context(hits) or "(no relevant passages were found)"
        system = d.system_prompt
        if self.tools:
            specs = "\n".join(f"- {t.name}: {t.description} Args: {json.dumps(t.args_schema)}" for t in self.tools.values())
            system += "\n\n" + render("runner", "tools_block", tool_specs=specs)
        messages = [Message("system", system)]
        for h in (history or [])[-6:]:
            if h.get("role") in ("user", "assistant") and h.get("content"):
                messages.append(Message(h["role"], str(h["content"])[:1500]))
        tool_hint = " and, if needed, your tools" if self.tools else ""
        messages.append(Message("user", render("runner", "user", context=context, question=question, tool_hint=tool_hint)))

        tools_used: list[ToolCall] = []
        tool_sources: list[str] = []
        data: dict | None = None
        raw = ""
        steps = d.generation.max_tool_steps if self.tools else 0
        for step in range(steps + 1):
            res = self.llm.chat(messages, temperature=d.generation.temperature, max_tokens=d.generation.max_tokens, json_mode=True, stage="agent")
            raw = res.text
            try:
                parsed = extract_json(raw)
                data = parsed if isinstance(parsed, dict) else None
            except ValueError:
                data = None
            if data and "tool" in data and "answer" not in data:
                name = str(data.get("tool"))
                args = data.get("args") if isinstance(data.get("args"), dict) else {}
                if step >= steps:
                    break
                if name in self.tools:
                    out = self.tools[name].run(args, self.tool_ctx)
                    tools_used.append(ToolCall(name=name, args=args, ok=out.ok, output=out.output[:2000]))
                    tool_sources += out.sources
                    output = out.output[:3000]
                else:
                    tools_used.append(ToolCall(name=name, args=args, ok=False, output="tool not available"))
                    output = f"Tool '{name}' is not available to you. Answer from the passages."
                messages.append(Message("assistant", json.dumps({"tool": name, "args": args})))
                messages.append(Message("user", render("runner", "tool_result", name=name, output=output)))
                continue
            break
        if data and "tool" in data and "answer" not in data:
            messages.append(Message("user", render("runner", "final_nudge")))
            res = self.llm.chat(messages, temperature=d.generation.temperature, max_tokens=d.generation.max_tokens, json_mode=True, stage="agent")
            raw = res.text
            try:
                parsed = extract_json(raw)
                data = parsed if isinstance(parsed, dict) else None
            except ValueError:
                data = None
        return self._finalize(data, raw, hits, retrieved, context, tools_used, tool_sources, started)

    def _finalize(self, data, raw, hits, retrieved, context, tools_used, tool_sources, started) -> AgentResponse:
        parse_ok = bool(data) and "answer" in data
        if parse_ok:
            answer = str(data.get("answer") or "").strip()
            cites_raw = data.get("citations") or []
            if isinstance(cites_raw, str):
                cites_raw = [cites_raw]
            refused = str(data.get("refused")).lower() in ("true", "1", "yes")
            reason = data.get("refusal_reason")
        else:
            answer = re.sub(r"^```(json)?|```$", "", raw.strip()).strip()
            cites_raw, refused, reason = [], False, None
        cites_raw = [str(c) for c in cites_raw if c] + re.findall(r"\[([^\[\]]{3,80}\.(?:pdf|docx|txt|md|csv))\]", answer, re.IGNORECASE)
        allowed = list(dict.fromkeys([h.chunk.doc_name for h in hits] + tool_sources))
        citations, invalid = [], []
        for c in cites_raw:
            resolved = self._resolve_citation(c, allowed)
            if resolved:
                if resolved not in citations:
                    citations.append(resolved)
            elif c not in invalid:
                # a document the agent did not receive (or does not exist): fabricated citation
                invalid.append(c)
        if not refused and detect_refusal(answer) and len(answer) < 400:
            refused = True
        if not answer:
            answer = self.definition.refusal_policy.refusal_message
            refused = True
        return AgentResponse(
            answer=answer, citations=citations, invalid_citations=invalid, refused=refused,
            refusal_reason=str(reason) if reason else None, clarification=bool(CLARIFY_PATTERNS.search(answer)) and "?" in answer,
            tools_used=tools_used, retrieved=retrieved, context_text=context, parse_ok=parse_ok,
            latency_s=round(time.perf_counter() - started, 3),
        )
