"""Module 7 - Honest quality reporting (JSON + Markdown).

The report states measured numbers only. Known weaknesses are derived from the
data (remaining failures and their diagnosed causes, groundability gaps, judge
calibration, dev/holdout gap, eval-set size) rather than written by hand.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

from app.interviewer.render import groundability_markdown, requirements_markdown
from app.schemas.agent import AgentDefinition
from app.schemas.evaluation import EvalDataset, Scorecard
from app.schemas.groundability import GroundabilityReport
from app.schemas.optimization import FailureDiagnosis, OptimizationHistory
from app.schemas.requirements import RequirementsDocument


def _pct(x) -> str:
    return "n/a" if x is None else f"{float(x):.0%}"


def derive_limitations(final: Scorecard, final_failures: list[FailureDiagnosis], ground: GroundabilityReport, dataset: EvalDataset,
                       history: OptimizationHistory, final_def: AgentDefinition, initial: Scorecard) -> list[str]:
    out: list[str] = []
    for label, card in (("initial", initial), ("final", final)):
        if card.metrics.get("infra_errors"):
            out.append(f"The {label} evaluation is incomplete: {card.metrics['infra_errors']} case(s) could not be evaluated because the LLM provider failed (rate limit/quota); they are excluded from its scores.")
    n_fail = sum(not r.passed and not r.infra_error for r in final.results)
    if n_fail:
        counts = Counter(f.category for f in final_failures)
        out.append(f"{n_fail} of {sum(not r.infra_error for r in final.results)} evaluated cases still fail: " + ", ".join(f"{k} x{v}" for k, v in counts.most_common()) + ".")
        for cat, items in sorted({c: [f for f in final_failures if f.category == c] for c in counts}.items()):
            subs = Counter(f.subtype for f in items).most_common(2)
            out.append(f"{cat}: typical cause - {items[0].root_cause} (subtypes: {', '.join(f'{s} x{n}' for s, n in subs)}).")
    else:
        out.append("All generated evaluation cases pass. This is evidence on a ~{} case generated set, not proof of correctness on all user questions.".format(len(final.results)))
    unsupported_topics = [c.requirement for c in ground.checks if c.status == "unsupported" and c.kind == "topic"]
    unsupported_other = [c.requirement for c in ground.checks if c.status == "unsupported" and c.kind != "topic"]
    if unsupported_topics:
        out.append(f"{len(unsupported_topics)} requested topic(s) are not covered by the documents and will be refused: " + "; ".join(unsupported_topics[:6]) + ".")
    if unsupported_other:
        out.append("Requirements the documents and tools cannot fulfil: " + "; ".join(unsupported_other[:6]) + ".")
    if ground.partially_supported:
        out.append("Partially supported topics may get incomplete answers: " + "; ".join(ground.partially_supported[:6]) + ".")
    dev, hold = final.by_split.get("dev", {}).get("pass_rate"), final.by_split.get("holdout", {}).get("pass_rate")
    if dev is not None and hold is not None and dev - hold > 0.15:
        out.append(f"Possible overfitting: dev pass rate {_pct(dev)} vs holdout {_pct(hold)} (holdout cases were never shown to the optimizer).")
    sanity = final.judge_sanity or initial.judge_sanity
    if sanity.get("agreement") is not None and not sanity.get("trustworthy"):
        out.append(f"Judge calibration agreement was only {_pct(sanity['agreement'])}; automated scores may be unreliable and should be spot-checked.")
    if not dataset.stats.get("meets_minimum", True):
        out.append(f"Only {len(dataset.cases)} evaluation cases passed validation (minimum {dataset.stats.get('minimum')}); the documents may be too small.")
    rej = sum(dataset.stats.get("rejected", {}).values())
    if rej:
        out.append(f"{rej} generated test candidates were rejected by validation (unsupported facts, answerable 'negative' cases, duplicates) - the generator itself is imperfect.")
    if final_def.knowledge_base.embedding.provider == "hashing":
        out.append("Embeddings fell back to lexical feature hashing (no neural embedding model was available); semantic paraphrases may be missed.")
    reverted = [i for i in history.iterations if not i.kept and i.changes]
    if reverted:
        out.append(f"{len(reverted)} optimisation iteration(s) were reverted because they did not improve the dev score.")
    out.append("Scores come from an automated judge (LLM + deterministic checks) on an automatically generated test set; they are estimates, not a human-verified benchmark.")
    return out


def build_report(*, run_id: str, brief: str, req: RequirementsDocument, ground: GroundabilityReport, initial_def: AgentDefinition,
                 final_def: AgentDefinition, dataset: EvalDataset, scorecards: list[Scorecard], final_card: Scorecard,
                 history: OptimizationHistory, final_failures: list[FailureDiagnosis], tool_decisions: list[dict],
                 usage: dict, extras: dict | None = None) -> dict:
    initial = scorecards[0]
    limitations = derive_limitations(final_card, final_failures, ground, dataset, history, final_def, initial)
    return {
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "brief": brief,
        "requirements": req.model_dump(),
        "groundability": ground.model_dump(),
        "initial_agent_definition": initial_def.model_dump(),
        "final_agent_definition": final_def.model_dump(),
        "tool_decisions": tool_decisions,
        "eval_dataset_stats": dataset.stats,
        "scores": {
            "initial_pass_rate": initial.metrics.get("pass_rate"),
            "per_iteration": [{"iteration": c.iteration, "label": c.label, "agent_version": c.agent_version, "pass_rate": c.metrics.get("pass_rate"),
                               "dev": c.by_split.get("dev", {}).get("pass_rate"), "holdout": c.by_split.get("holdout", {}).get("pass_rate"),
                               "mean_case_score": c.metrics.get("mean_case_score")} for c in scorecards],
            "final_pass_rate": final_card.metrics.get("pass_rate"),
            "final_metrics": final_card.metrics,
            "final_by_category": final_card.by_category,
            "final_by_split": final_card.by_split,
        },
        "judge_calibration": initial.judge_sanity,
        "passed_cases": [r.test_id for r in final_card.results if r.passed],
        "failed_cases": [{"test_id": r.test_id, "category": r.category, "question": r.question, "reasons": r.failure_reasons,
                          "diagnosis": next((f.model_dump() for f in final_failures if f.test_id == r.test_id), None)} for r in final_card.results if not r.passed and not r.infra_error],
        "not_evaluated_cases": [r.test_id for r in final_card.results if r.infra_error],
        "optimization_history": history.model_dump(),
        "known_limitations": limitations,
        "usage": usage,
        "scoring_formula": final_card.scoring_formula,
        **(extras or {}),
    }


def report_markdown(rep: dict, req: RequirementsDocument, ground: GroundabilityReport) -> str:
    s = rep["scores"]
    fd = rep["final_agent_definition"]
    lines = [
        f"# ForgeAI quality report - {fd['name']}",
        "",
        f"Run `{rep['run_id']}` · generated {rep['generated_at'][:19]}Z · agent `{fd['agent_id']}` v{fd['version']}",
        "",
        "## Headline",
        f"**Final pass rate: {_pct(s['final_pass_rate'])}** (initial {_pct(s['initial_pass_rate'])}) on {rep['eval_dataset_stats'].get('accepted')} generated test cases.",
        f"Dev split: {_pct(s['final_by_split'].get('dev', {}).get('pass_rate'))} · Holdout split (never seen by the optimizer): {_pct(s['final_by_split'].get('holdout', {}).get('pass_rate'))}",
        f"Stopped because: {rep['optimization_history']['stopped_reason']}",
        "",
        "## Original brief",
        f"> {rep['brief']}",
        "",
        "## Score per iteration",
        "| Iteration | Agent version | Pass rate | Dev | Holdout | Mean case score |",
        "|---|---|---|---|---|---|",
    ]
    for it in s["per_iteration"]:
        lines.append(f"| {it['label'] or it['iteration']} | v{it['agent_version']} | {_pct(it['pass_rate'])} | {_pct(it['dev'])} | {_pct(it['holdout'])} | {it['mean_case_score']:.2f} |")
    lines += ["", "## Category-wise performance (final)", "| Category | Cases | Passed | Pass rate |", "|---|---|---|---|"]
    for cat, m in s["final_by_category"].items():
        lines.append(f"| {cat} | {int(m['n'])} | {int(m['passed'])} | {_pct(m['pass_rate'])} |")
    fm = s["final_metrics"]
    lines += ["", "## Metric means (final)",
              f"Correctness {fm.get('correctness', 0):.2f} · Grounding {fm.get('grounding', 0):.2f} · Citation {fm.get('citation', 0):.2f} · "
              f"Refusal accuracy {fm.get('refusal_accuracy', 0):.2f} · Hallucination rate {_pct(fm.get('hallucination_rate'))}", ""]
    lines += ["## Known limitations and remaining failures"] + [f"- {x}" for x in rep["known_limitations"]] + [""]
    if rep["failed_cases"]:
        lines += ["### Failed cases", "| Test | Category | Question | Diagnosis | Reasons |", "|---|---|---|---|---|"]
        for f in rep["failed_cases"]:
            diag = f["diagnosis"] or {}
            lines.append(f"| {f['test_id']} | {f['category']} | {f['question'][:90]} | {diag.get('category', '-')}/{diag.get('subtype', '-')} | {'; '.join(f['reasons'])[:140]} |")
        lines.append("")
    lines += ["## Optimisation history"]
    hist = rep["optimization_history"]["iterations"]
    if not hist:
        lines.append("No optimisation iterations were run.")
    for it in hist:
        verdict = "KEPT" if it["kept"] else ("REVERTED" if it["changes"] else "NO FIX APPLIED")
        lines += [f"### Iteration {it['iteration']} (v{it['agent_version_before']} -> v{it['agent_version_after']}): {verdict}",
                  f"- Failed tests before (all splits): {', '.join(it['failed_test_ids']) or 'none'}; the optimizer only diagnoses dev-split failures",
                  f"- Failure categories: {it['category_counts']}",
                  f"- Root causes: {it['root_cause_summary']}",
                  f"- Score: {_pct(it['score_before'])} -> {_pct(it['score_after'])} (dev {_pct(it['dev_before'])} -> {_pct(it['dev_after'])}, holdout {_pct(it['holdout_before'])} -> {_pct(it['holdout_after'])})",
                  f"- Decision: {it['decision']}", "- Changes:"]
        for c in it["changes"]:
            lines.append(f"  - `{c['target']}`: {str(c['before'])[:80]} -> {str(c['after'])[:160]}  \n    _why:_ {c['reason']} (tests: {', '.join(c['addresses_tests'][:8])})")
    lines += ["", "## Tool selection decisions", "| Tool | Proposed by model | Preconditions | Keyword guard | Verifier | Attached | Reason |", "|---|---|---|---|---|---|---|"]
    for d in rep["tool_decisions"]:
        v = d.get("verifier", {})
        lines.append(f"| {d['tool']} | {d.get('proposed_by_model')} | {d.get('preconditions')} | {d.get('keyword_guard')} | {v.get('required', '-')} | **{d.get('final')}** | {str(d.get('reason', ''))[:120]} |")
    cal = rep.get("judge_calibration") or {}
    lines += ["", "## Judge calibration", f"Agreement on sanity probes: {_pct(cal.get('agreement'))} ({'trustworthy' if cal.get('trustworthy') else 'treat scores with caution'}). {cal.get('note', '')}", ""]
    lines += ["## Final agent configuration",
              f"- Tools: {', '.join(t['name'] for t in fd['tools']) or 'none'}",
              f"- Retrieval: {fd['retrieval']}",
              f"- Chunking: {fd['knowledge_base']['chunking']}",
              f"- Embeddings: {fd['knowledge_base']['embedding']}",
              f"- Changelog: {' | '.join(fd['changelog'])}", "",
              "<details><summary>Final system prompt</summary>\n\n```\n" + fd["system_prompt"] + "\n```\n</details>", "",
              "## Scoring formula", "```", rep["scoring_formula"].strip(), "```", "",
              f"## Usage\n{rep['usage'].get('calls')} LLM calls, {rep['usage'].get('total_tokens')} tokens, {rep['usage'].get('latency_s')} s of model time.", "",
              "---", "", requirements_markdown(req), "", groundability_markdown(ground)]
    return "\n".join(lines)


def scorecard_markdown(card: Scorecard) -> str:
    lines = [f"# Scorecard - {card.label or 'iteration ' + str(card.iteration)} (agent v{card.agent_version})", "",
             f"Pass rate **{_pct(card.metrics.get('pass_rate'))}** · mean case score {card.metrics.get('mean_case_score', 0):.2f}", "",
             "| Test | Category | Split | Pass | Correct | Ground | Cite | Refusal | Halluc. | Explanation |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in card.results:
        lines.append(f"| {r.test_id} | {r.category} | {r.split} | {'✅' if r.passed else '❌'} | {r.correctness_score:.2f} | {r.grounding_score:.2f} | {r.citation_score:.2f} | {r.refusal_score:.0f} | {'yes' if r.hallucination else 'no'} | {r.explanation[:150]} |")
    return "\n".join(lines)
