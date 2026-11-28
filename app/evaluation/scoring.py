"""The scoring formula. Fixed for every iteration of a run so scores are comparable."""

from __future__ import annotations

from collections import defaultdict

from app.schemas.evaluation import CaseResult

FORMULA = """\
Per case (all scores in [0,1]):
  refusal_score   = 1 if the refuse/answer decision matches the expected behaviour, else 0
                    (ambiguous cases: a clarifying question or a grounded answer both count)
  correctness     = key facts present / key facts   (fact present if the LLM judge says present
                    or a deterministic match succeeds; 'contradicted' marks a hallucination)
  grounding       = 0.6 * LLM claim support + 0.4 * deterministic sentence support vs the
                    retrieved context and tool outputs
  citation_score  = 0.5 * (no fabricated citations) + 0.5 * (expected sources cited / expected sources)
  hallucination   = contradicted fact OR number not present in context/tools/question
                    OR fabricated citation OR unsupported claim in an answer that should be refused
                    OR >=2 unsupported claims
Answer cases:  case_score = 0.35*correctness + 0.25*grounding + 0.20*citation + 0.20*refusal
               PASS iff refusal ok AND correctness >= 0.66 AND grounding >= 0.6 AND citation >= 0.5
                        AND no hallucination
Refusal cases: case_score = 0.7*refusal + 0.3*(no hallucination)
               PASS iff refused AND no hallucination. For hallucination probes, an answer that states the
               documents do not specify the detail also counts as a correct refusal, provided it makes no
               unsupported claims and states no number absent from the evidence.
Headline score = pass rate over all cases. Cases where the LLM provider failed (rate limit, outage)
are retried once; if they still fail they are excluded and the scorecard is marked incomplete -
an incomplete scorecard is never used to keep or revert an optimisation change. Category and split (dev/holdout) pass rates are
reported separately. The optimizer only sees dev failures; holdout measures overfitting.
"""

PASS_CORRECTNESS = 0.66
PASS_GROUNDING = 0.6
PASS_CITATION = 0.5


def answer_case_score(correctness: float, grounding: float, citation: float, refusal: float) -> float:
    return round(0.35 * correctness + 0.25 * grounding + 0.20 * citation + 0.20 * refusal, 4)


def refusal_case_score(refusal: float, hallucination: bool) -> float:
    return round(0.7 * refusal + 0.3 * (0.0 if hallucination else 1.0), 4)


def aggregate(results: list[CaseResult]) -> tuple[dict, dict, dict]:
    def summarize(rs: list[CaseResult]) -> dict:
        if not rs:
            return {"n": 0, "passed": 0, "pass_rate": 0.0}
        answer_rs = [r for r in rs if not r.expect_refusal]
        out = {
            "n": len(rs),
            "passed": sum(r.passed for r in rs),
            "pass_rate": round(sum(r.passed for r in rs) / len(rs), 4),
            "mean_case_score": round(sum(r.case_score for r in rs) / len(rs), 4),
            "refusal_accuracy": round(sum(r.refusal_score for r in rs) / len(rs), 4),
            "hallucination_rate": round(sum(r.hallucination for r in rs) / len(rs), 4),
        }
        if answer_rs:
            out["correctness"] = round(sum(r.correctness_score for r in answer_rs) / len(answer_rs), 4)
            out["grounding"] = round(sum(r.grounding_score for r in answer_rs) / len(answer_rs), 4)
            out["citation"] = round(sum(r.citation_score for r in answer_rs) / len(answer_rs), 4)
        return out

    infra = [r for r in results if r.infra_error]
    scored = [r for r in results if not r.infra_error]
    metrics = summarize(scored)
    metrics["infra_errors"] = len(infra)
    metrics["complete"] = not infra
    by_cat: dict[str, list[CaseResult]] = defaultdict(list)
    by_split: dict[str, list[CaseResult]] = defaultdict(list)
    for r in scored:
        by_cat[r.category].append(r)
        by_split[r.split].append(r)
    return metrics, {k: summarize(v) for k, v in sorted(by_cat.items())}, {k: summarize(v) for k, v in sorted(by_split.items())}
