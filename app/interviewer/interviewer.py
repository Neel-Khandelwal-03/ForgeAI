"""Module 1 - Intake interviewer.

1. Inspect the documents and build a compact digest the model can read.
2. Draft at most five clarifying questions (each with a default assumption).
3. Drop questions the brief or documents already answer (an LLM check over the
   brief plus retrieved excerpts) and near-duplicates.
4. Collect answers (interactive CLI, API, or unattended: defaults are used and
   marked ``assumed``).
5. Write the structured requirements document (JSON + Markdown).
"""

from __future__ import annotations

from typing import Callable

from pydantic import BaseModel, Field

from app.core.llm.structured import generate_structured
from app.core.prompts import pair
from app.interviewer.render import requirements_markdown
from app.pipeline.context import FactoryContext
from app.retrieval.text import tokenize
from app.schemas.requirements import MAX_QUESTIONS, ClarifyingQuestion, InterviewDraft, RequirementsDocument, RequirementsDraft

CATEGORY_PRIORITY = {"scope": 0, "refusal": 1, "audience": 2, "escalation": 3, "format": 4, "tone": 5, "other": 6}


class _Answered(BaseModel):
    answered: list[dict] = Field(default_factory=list)


def document_digest(ctx: FactoryContext, max_chars: int = 6500) -> str:
    per_doc = max(500, max_chars // max(1, len(ctx.profiles)))
    blocks = []
    for p in ctx.profiles:
        lines = [f"- {p.filename} ({p.file_type}, {p.n_chars} characters" + (f", {p.n_pages} pages" if p.n_pages else "") + ")"]
        if p.csv_columns:
            lines.append(f"  Table with {p.csv_rows} rows. Columns: {', '.join(p.csv_columns)}")
            for row in (p.csv_sample or [])[:3]:
                lines.append("  Example row: " + "; ".join(f"{k}={v}" for k, v in row.items()))
        else:
            if p.headings:
                lines.append("  Sections: " + " | ".join(p.headings[:18]))
            lines.append("  Opening text: " + " ".join(p.preview.split())[: per_doc - 200])
        blocks.append("\n".join(lines)[:per_doc])
    return "\n".join(blocks)[:max_chars]


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(tokenize(a)), set(tokenize(b))
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def draft_questions(ctx: FactoryContext) -> InterviewDraft:
    ctx.progress("Interviewer: reading brief and documents")
    system, user = pair("interviewer", brief=ctx.brief, digest=document_digest(ctx))
    draft = generate_structured(ctx.llm, system=system, user=user, schema=InterviewDraft, stage="interview", temperature=0.2)
    qs: list[ClarifyingQuestion] = []
    for q in draft.questions:
        text = q.question.strip()
        if len(text) < 8 or any(_jaccard(text, o.question) > 0.6 for o in qs):
            continue
        q.question = text if text.endswith("?") else text + "?"
        q.category = (q.category or "other").lower().split("|")[0].strip()
        if q.category not in CATEGORY_PRIORITY:
            q.category = "other"
        qs.append(q)
    qs = _drop_already_answered(ctx, qs)
    qs.sort(key=lambda q: CATEGORY_PRIORITY.get(q.category, 9))
    qs = qs[:MAX_QUESTIONS]
    for i, q in enumerate(qs, start=1):
        q.id = f"Q{i}"
        if not q.default_assumption:
            q.default_assumption = "Use the most conservative reasonable behaviour."
    draft.questions = qs
    return draft


def _drop_already_answered(ctx: FactoryContext, qs: list[ClarifyingQuestion]) -> list[ClarifyingQuestion]:
    if not qs:
        return qs
    excerpts = []
    for q in qs:
        for r in ctx.probe_search(q.question, k=2):
            excerpts.append(f"[{r.chunk.doc_name}] {r.chunk.text[:400]}")
    excerpts = list(dict.fromkeys(excerpts))[:8]
    numbered = "\n".join(f"{i}. {q.question}" for i, q in enumerate(qs, start=1))
    system, user = pair("interviewer", "dedupe_", brief=ctx.brief, excerpts="\n".join(excerpts) or "(none)", questions=numbered)
    try:
        res = generate_structured(ctx.llm, system=system, user=user, schema=_Answered, stage="interview", role="judge")
    except Exception:
        return qs  # if the check fails we keep the questions rather than silently dropping them
    answered = {int(a.get("n", 0)) for a in res.answered if str(a.get("answered")).lower() in ("true", "yes", "1")}
    return [q for i, q in enumerate(qs, start=1) if i not in answered]


def collect_answers(questions: list[ClarifyingQuestion], answers: dict[str, str] | None = None,
                    ask: Callable[[ClarifyingQuestion], str] | None = None) -> list[ClarifyingQuestion]:
    """Fill answers from a dict (API), an interactive callback (CLI) or defaults (unattended)."""
    out = []
    for q in questions:
        q = q.model_copy()
        given = None
        if answers:
            given = answers.get(q.id) or answers.get(q.question)
        elif ask is not None:
            given = ask(q)
        if given and str(given).strip():
            q.answer, q.answer_source = str(given).strip()[:1000], "user"
        else:
            q.answer, q.answer_source = q.default_assumption, "assumed"
        out.append(q)
    return out


def build_requirements(ctx: FactoryContext, clarifications: list[ClarifyingQuestion]) -> RequirementsDocument:
    ctx.progress("Interviewer: writing requirements document")
    clar_text = "\n".join(f"- {c.question} -> {c.answer} ({c.answer_source})" for c in clarifications) or "(no questions were needed)"
    system, user = pair("requirements_generator", brief=ctx.brief, clarifications=clar_text, digest=document_digest(ctx))
    draft = generate_structured(ctx.llm, system=system, user=user, schema=RequirementsDraft, stage="requirements", max_tokens=2500)
    req = RequirementsDocument(
        **draft.model_dump(), brief=ctx.brief, knowledge_sources=ctx.doc_names, clarifications=clarifications
    )
    req.must_answer_topics = _clean_topics(req.must_answer_topics, 14)
    req.must_refuse_topics = _clean_topics(req.must_refuse_topics, 10)
    if not req.must_refuse_topics:
        req.must_refuse_topics = ["Requests unrelated to the assistant's documents and purpose"]
        req.assumptions.append("No refusal topics were specified; defaulted to declining unrelated requests.")
    if not req.must_answer_topics:
        req.must_answer_topics = [h for p in ctx.profiles for h in p.headings[:3]][:6] or ["Questions answered by the supplied documents"]
        req.assumptions.append("No answer topics were extracted; derived them from document section headings.")
    for c in clarifications:
        if c.answer_source == "assumed":
            note = f"Assumed for '{c.question}': {c.answer}"
            if note not in req.assumptions:
                req.assumptions.append(note)
    return req


def _clean_topics(topics: list[str], limit: int) -> list[str]:
    out: list[str] = []
    for t in topics:
        t = " ".join(str(t).split()).strip(" .;-")
        if 2 < len(t) < 160 and not any(_jaccard(t, o) > 0.8 for o in out):
            out.append(t)
    return out[:limit]


def requirements_artifacts(req: RequirementsDocument) -> tuple[dict, str]:
    return req.model_dump(), requirements_markdown(req)
