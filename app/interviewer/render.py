from __future__ import annotations

from app.schemas.groundability import GroundabilityReport
from app.schemas.requirements import RequirementsDocument


def _list(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items) if items else "- _(none)_"


def requirements_markdown(r: RequirementsDocument) -> str:
    clar = "\n".join(
        f"| {c.id} | {c.question} | {c.answer} | {c.answer_source} |" for c in r.clarifications
    ) or "| - | No clarifying questions were needed | - | - |"
    return f"""# Requirements: {r.agent_name}

**Brief:** {r.brief}

## Objective
{r.objective}

## Scope
{r.scope}

| Field | Value |
|---|---|
| Target audience | {r.target_audience} |
| Tone | {r.tone} |
| Response format | {r.response_format} |
| Knowledge sources | {", ".join(r.knowledge_sources)} |

## Must-answer topics
{_list(r.must_answer_topics)}

## Must-refuse topics
{_list(r.must_refuse_topics)}

## Unsupported by the documents (will be refused)
{_list(r.unsupported_topics)}

## Partially supported (answered with caveats)
{_list(r.partially_supported_topics)}

## Functional requirements
{_list(r.functional_requirements)}

## Tool requirements
{_list(r.tool_requirements)}

## Clarifying questions
| ID | Question | Answer | Source |
|---|---|---|---|
{clar}

## Assumptions
{_list(r.assumptions)}
"""


def groundability_markdown(g: GroundabilityReport) -> str:
    rows = []
    for c in g.checks:
        ev = "; ".join(f"{e.doc_name}{' ✓' if e.quote_verified else ''}" for e in c.evidence[:2]) or "-"
        tool = c.supported_by_tool or "-"
        note = " (downgraded by deterministic check)" if c.downgraded else ""
        rows.append(f"| {c.requirement} | {c.kind} | **{c.status}**{note} | {c.max_retrieval_score:.2f} | {ev} | {tool} | {c.action} | {c.rationale[:160]} |")
    warnings = _list(g.warnings)
    return f"""# Groundability report

Coverage: **{g.coverage:.0%}** of requirements are supported by the documents or tools.
Supported: {len(g.supported)} · Partially supported: {len(g.partially_supported)} · Unsupported: {len(g.unsupported)}
{"**BLOCKING:** the documents do not support the brief at all." if g.blocking else ""}

## Warnings
{warnings}

## Requirement checks
| Requirement | Kind | Status | Retrieval score | Evidence | Tool | Action | Rationale |
|---|---|---|---|---|---|---|---|
{chr(10).join(rows)}

Legend: ✓ = the quoted evidence was found verbatim (or near-verbatim) in the source text.
"""
