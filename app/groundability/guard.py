"""Module 2 - Groundability guard.

For every must-answer topic, functional requirement and tool requirement:

1. retrieve the best-matching chunks from the uploaded documents;
2. ask the model (skeptical auditor prompt) whether they support it, with an
   exact supporting quote;
3. verify deterministically: the quote must really occur in the retrieved text
   and retrieval must have found something; otherwise the verdict is downgraded;
4. tool requirements are matched against the tool registry instead.

Unsupported requirements are moved to the refusal list so the generated agent
declines them instead of hallucinating the gap away. Nothing is silently filled.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from app.core.errors import ForgeError
from app.core.llm.structured import generate_structured
from app.core.prompts import pair
from app.pipeline.context import FactoryContext
from app.retrieval.text import fuzzy_contains, term_coverage, tokenize
from app.schemas.groundability import EvidenceRef, GroundabilityReport, LLMGroundVerdict, RequirementCheck
from app.schemas.requirements import RequirementsDocument
from app.tools.registry import REGISTRY

MIN_RETRIEVAL_SCORE = 0.08  # below this nothing relevant was found
_BEHAVIOUR_MARKERS = (
    "refuse", "decline", "cite", "citation", "source", "tone", "polite", "concise", "format", "language", "respond",
    "escalat", "should not", "must not", "never", "only answer", "answer only", "only from", "only use", "state when",
    "clearly state", "say when", "not covered", "direct user", "direct employee", "direct them", "refer", "redirect",
    "point user", "point them", "contact hr", "inform user", "acknowledge", "admit", "clarif", "ask for", "follow-up",
    "friendly", "professional", "brief", "short", "bullet", "summar", "grounded", "hallucinat", "make up", "invent",
)
# generic words that requirements use but documents rarely contain (not evidence of a gap)
GENERIC_TERMS = {"rule", "polic", "policy", "detail", "information", "inform", "question", "process", "procedur", "guidelin",
                 "requirement", "topic", "matter", "issue", "general", "related", "overview", "basic", "common", "specific", "relevant",
                 # action words describing what users do, not what documents contain
                 "lookup", "look", "search", "find", "check", "list", "calcul", "calculat", "calculation", "comput", "estimat", "explain",
                 "describ", "answer", "help", "support", "guidanc", "query", "queri", "request"}


def _is_behavioural(fr: str) -> bool:
    """Functional requirements about how the assistant behaves ("must cite sources", "direct users to HR")
    need no document support; they are enforced by the agent's prompt and refusal policy instead."""
    low = fr.lower()
    return any(k in low for k in _BEHAVIOUR_MARKERS)


def _diverse_hits(ctx: FactoryContext, requirement: str, k: int = 4, per_doc: int = 2, extra: int = 5):
    """Global top-k plus the best passages of each document missing from it. Without this, a column name
    in a CSV (e.g. 'supplier_id') can crowd out the document that actually covers the topic."""
    hits = ctx.probe_search(requirement, k=k)
    seen = {h.chunk.doc_name for h in hits}
    have = {h.chunk.chunk_id for h in hits}
    for doc in ctx.doc_names:
        if doc in seen:
            continue
        for h in ctx.probe_search(requirement, k=per_doc, doc_filter={doc}):
            if extra > 0 and h.score > 0 and h.chunk.chunk_id not in have:
                hits.append(h)
                have.add(h.chunk.chunk_id)
                extra -= 1
    return hits


def check_requirement(ctx: FactoryContext, requirement: str, kind: str = "topic") -> RequirementCheck:
    hits = _diverse_hits(ctx, requirement)
    max_score = max((h.score for h in hits), default=0.0)
    excerpts = "\n\n".join(f"[{i + 1}] ({h.chunk.doc_name}) {h.chunk.text[:800]}" for i, h in enumerate(hits)) or "(no matching text found)"
    system, user = pair("groundability", requirement=requirement, excerpts=excerpts)
    try:
        verdict = generate_structured(ctx.llm, system=system, user=user, schema=LLMGroundVerdict, stage="groundability", role="judge", max_tokens=400)
    except ForgeError as exc:
        verdict = LLMGroundVerdict(status="partially_supported", rationale=f"automatic check failed ({exc.code}); needs review")
    status = verdict.status
    evidence: list[EvidenceRef] = []
    quote_ok = False
    if verdict.quote:
        for h in hits:
            if fuzzy_contains(verdict.quote, h.chunk.text, threshold=0.8):
                evidence.append(EvidenceRef(doc_name=h.chunk.doc_name, chunk_id=h.chunk.chunk_id, quote=verdict.quote[:300], score=h.score, quote_verified=True))
                quote_ok = True
                break
    if not evidence:
        evidence = [EvidenceRef(doc_name=h.chunk.doc_name, chunk_id=h.chunk.chunk_id, quote=h.chunk.text[:160], score=h.score) for h in hits[:2]]

    downgraded = False
    rationale = verdict.rationale
    # Deterministic distrust of the model's verdict:
    best_cov = max((term_coverage(requirement, h.chunk.text) for h in hits), default=0.0)
    vocab = ctx.probe_index().bm25.idf
    missing = [t for t in dict.fromkeys(tokenize(requirement))
               if len(t) >= 3 and not t.isdigit() and t not in vocab and t not in GENERIC_TERMS] if kind == "topic" else []
    if status != "unsupported" and max_score < MIN_RETRIEVAL_SCORE:
        status, downgraded = "unsupported", True
        rationale += " [Downgraded: retrieval found no relevant text.]"
    elif status != "unsupported" and not quote_ok:
        if missing or best_cov < 0.5:
            status, downgraded = "unsupported", True
            why = f"key term(s) {', '.join(missing[:3])} occur in no document" if missing else f"only {best_cov:.0%} of the topic's terms occur in the best passages"
            rationale += f" [Downgraded: no verifiable quote and {why}.]"
        elif status == "supported":
            status, downgraded = "partially_supported", True
            rationale += f" [Downgraded: supporting quote not found in source text; topic-term coverage {best_cov:.0%}.]"
    elif status == "supported" and missing:
        status, downgraded = "partially_supported", True
        rationale += f" [Downgraded: key term(s) {', '.join(missing[:3])} do not occur in any document.]"
    action = {"supported": "answer", "partially_supported": "answer_with_caveat", "unsupported": "refuse"}[status]
    return RequirementCheck(
        requirement=requirement, kind=kind, status=status, llm_status=verdict.status, evidence=evidence,
        max_retrieval_score=round(max_score, 3), rationale=rationale.strip(), action=action, downgraded=downgraded,
    )


def check_tool_requirement(ctx: FactoryContext, requirement: str) -> RequirementCheck:
    for tool in REGISTRY.values():
        ok_pre, _ = tool.preconditions(ctx.doc_types)
        if tool.relevance_keywords and tool.keyword_guard(requirement) and ok_pre:
            return RequirementCheck(requirement=requirement, kind="tool", status="supported", supported_by_tool=tool.name,
                                    rationale=f"Covered by the '{tool.name}' tool: {tool.when_needed}", action="answer")
    if ctx.tables and any(k in requirement.lower() for k in ("look up", "lookup", "catalog", "catalogue", "table", "row", "inventory", "stock", "record", "list", "search")):
        return RequirementCheck(requirement=requirement, kind="tool", status="supported", supported_by_tool="csv_lookup",
                                rationale="Covered by the 'csv_lookup' tool over the supplied CSV data.", action="answer")
    # Not a registry capability: maybe the documents themselves cover it.
    chk = check_requirement(ctx, requirement, kind="tool")
    if chk.status == "unsupported":
        chk.rationale = "No registered tool provides this capability and the documents do not cover it. " + chk.rationale
    return chk


def run_groundability(ctx: FactoryContext, req: RequirementsDocument) -> tuple[GroundabilityReport, RequirementsDocument]:
    ctx.progress("Groundability: checking requirements against the documents")
    items: list[tuple[str, str]] = [(t, "topic") for t in req.must_answer_topics]
    items += [(f, "functional") for f in req.functional_requirements if not _is_behavioural(f)][:6]
    tool_items = [(t, "tool") for t in req.tool_requirements][:6]

    workers = max(1, ctx.settings.EVAL_CONCURRENCY)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        checks = list(pool.map(lambda it: check_requirement(ctx, it[0], it[1]), items))
        checks += list(pool.map(lambda it: check_tool_requirement(ctx, it[0]), tool_items))
    # Requirements that need a capability (arithmetic, live data, row lookup) are covered by a tool
    # however they were phrased - as a topic, a functional requirement or a tool requirement.
    csv_docs = {d.filename for d in ctx.docs if d.table is not None}
    for c in checks:
        if c.supported_by_tool:
            continue
        for tool in REGISTRY.values():
            ok_pre, _ = tool.preconditions(ctx.doc_types)
            if not ok_pre or not tool.capability_matches(c.requirement):
                continue
            if tool.name == "csv_lookup" and not any(e.doc_name in csv_docs for e in c.evidence):
                continue
            c.supported_by_tool = tool.name
            if c.status != "supported":
                c.status, c.action = "supported", "answer"
                c.rationale += f" [Covered by the '{tool.name}' tool using values from the documents.]"
            break

    report = GroundabilityReport(checks=checks)
    for c in checks:
        {"supported": report.supported, "partially_supported": report.partially_supported, "unsupported": report.unsupported}[c.status].append(c.requirement)
        if c.status == "unsupported":
            report.warnings.append(f"UNSUPPORTED: '{c.requirement}' - the agent will refuse this instead of guessing. {c.rationale}")
        elif c.status == "partially_supported":
            report.warnings.append(f"PARTIAL: '{c.requirement}' - answers will be limited to what the documents state.")
        if c.downgraded:
            report.warnings.append(f"Model verdict for '{c.requirement}' was overridden by a deterministic check.")
    n = len(checks) or 1
    report.coverage = round((len(report.supported) + 0.5 * len(report.partially_supported)) / n, 3)
    topic_checks = [c for c in checks if c.kind == "topic"]
    report.blocking = bool(topic_checks) and all(c.status == "unsupported" for c in topic_checks)
    if report.blocking:
        report.warnings.insert(0, "None of the must-answer topics are supported by the documents. The documents do not match the brief.")

    # Update requirements: unsupported topics become refusal topics (never silently dropped).
    req = req.model_copy(deep=True)
    unsupported_topics = [c.requirement for c in checks if c.status == "unsupported" and c.kind == "topic"]
    req.unsupported_topics = unsupported_topics + [c.requirement for c in checks if c.status == "unsupported" and c.kind != "topic"]
    req.partially_supported_topics = [c.requirement for c in checks if c.status == "partially_supported"]
    req.must_answer_topics = [t for t in req.must_answer_topics if t not in unsupported_topics]
    for t in unsupported_topics:
        label = f"{t} (not covered by the documents)"
        if label not in req.must_refuse_topics:
            req.must_refuse_topics.append(label)
    return report, req
