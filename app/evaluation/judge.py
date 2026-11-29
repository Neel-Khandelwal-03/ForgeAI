"""Module 5 - Automated judge: deterministic checks + LLM-as-judge.

See ``app/evaluation/scoring.py`` for the exact formula and ``prompts/judge.txt``
for the bias defences. ``calibrate_judge`` runs sanity probes before an
evaluation (a gold answer must pass; a fluent answer with wrong numbers and a
padded answer must fail) so the report can say how far the judge can be trusted.
"""

from __future__ import annotations

import random
import re

from pydantic import BaseModel, Field

from app.core.errors import ForgeError
from app.core.llm.base import LLMClient
from app.core.llm.structured import generate_structured
from app.core.prompts import render
from app.evaluation import scoring
from app.retrieval.text import numbers_in, term_coverage
from app.schemas.coerce import enum_token
from app.runner.runtime import AgentResponse, acknowledges_gap
from app.schemas.evaluation import CaseResult, EvalCase, FactVerdict


class _FactOut(BaseModel):
    verdicts: list[dict] = Field(default_factory=list)


class _GroundOut(BaseModel):
    claims: list[dict] = Field(default_factory=list)


_CITE_BRACKETS = re.compile(r"\[[^\[\]]*\]")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")


def _strip_citations(text: str) -> str:
    return _CITE_BRACKETS.sub(" ", text)


def deterministic_fact_present(fact: str, answer: str) -> bool:
    fn = numbers_in(fact)
    if fn and not fn <= numbers_in(answer):
        return False
    return term_coverage(fact, answer) >= (0.6 if fn else 0.75)


_ENUM = re.compile(r"(?m)^\s*(?:\d{1,2}[.)]|[-*\u2022])\s+")


def unsupported_numbers(answer: str, evidence: str, question: str) -> set[str]:
    """Numbers stated in the answer that appear nowhere in the evidence or the question, and are not the
    exact result of one arithmetic step combining a number the USER gave in the question with a number
    from the evidence (3 units x USD 145 = 435 is correct arithmetic, not an invented figure).
    Requiring a user-supplied operand keeps invented small numbers from matching by coincidence."""
    body = _ENUM.sub(" ", _strip_citations(answer))
    ev_nums, q_nums = numbers_in(evidence), numbers_in(question)
    unknown = numbers_in(body) - ev_nums - q_nums
    if not unknown or not q_nums:
        return unknown
    derived: set[float] = set()
    for q in (float(x) for x in q_nums):
        for e in (float(x) for x in list(ev_nums)[:200]):
            derived.update((q * e, q + e, abs(q - e)))
    return {n for n in unknown if not any(abs(float(n) - d) <= max(0.01, abs(d) * 1e-6) for d in derived)}


def sentence_support(answer: str, evidence: str) -> float:
    sents = [s for s in _SENT.split(_strip_citations(answer)) if len(s.split()) >= 4]
    if not sents:
        return 1.0
    return sum(term_coverage(s, evidence) >= 0.5 for s in sents) / len(sents)


class Judge:
    def __init__(self, llm: LLMClient, *, seed: int = 13, double_check: bool = False):
        self.llm = llm
        self.seed = seed
        self.double_check = double_check

    # ---- LLM checks ----------------------------------------------------------------------
    def _fact_check(self, case: EvalCase, answer: str) -> list[FactVerdict]:
        facts = list(case.key_facts)
        rng = random.Random(f"{self.seed}:{case.test_id}")
        order = list(range(len(facts)))
        rng.shuffle(order)  # position-bias defence
        verdicts = self._fact_pass(case, answer, facts, order)
        if self.double_check and len(facts) > 1:
            second = self._fact_pass(case, answer, facts, list(reversed(order)))
            # conservative merge: present only if both passes agree
            for i, (a, b) in enumerate(zip(verdicts, second)):
                if a != b:
                    verdicts[i] = "contradicted" if "contradicted" in (a, b) else "absent"
        return [FactVerdict(fact=f, verdict=v, method="llm") for f, v in zip(facts, verdicts)]

    def _fact_pass(self, case: EvalCase, answer: str, facts: list[str], order: list[int]) -> list[str]:
        listed = "\n".join(f"{n}. {facts[i]}" for n, i in enumerate(order, start=1))
        try:
            out = generate_structured(
                self.llm, system=render("judge", "fact_system"),
                user=render("judge", "fact_user", question=case.question, answer=answer[:3000], facts=listed),
                schema=_FactOut, role="judge", stage="judge", max_tokens=600,
            )
            by_n = {}
            for pos, v in enumerate(out.verdicts, start=1):
                try:
                    n = int(v.get("n", pos))
                except (TypeError, ValueError):
                    n = pos
                by_n[n] = enum_token(str(v.get("verdict", "absent")), ("present", "absent", "contradicted"), "absent")
        except (ForgeError, ValueError, TypeError):
            by_n = {}
        res = ["absent"] * len(facts)
        for n, i in enumerate(order, start=1):
            v = by_n.get(n, "absent")
            res[i] = v if v in ("present", "absent", "contradicted") else "absent"
        return res

    def _grounding(self, answer: str, evidence: str) -> tuple[float, list[str]]:
        try:
            out = generate_structured(
                self.llm, system=render("judge", "ground_system"),
                user=render("judge", "ground_user", evidence=evidence[:7000] or "(no evidence)", answer=answer[:3000]),
                schema=_GroundOut, role="judge", stage="judge", max_tokens=900,
            )
        except ForgeError:
            return sentence_support(answer, evidence), ["(grounding judge unavailable; deterministic support used)"]
        claims = [c for c in out.claims if isinstance(c, dict) and c.get("claim")]
        if not claims:
            return 1.0, []
        weights = {"supported": 1.0, "partial": 0.5, "unsupported": 0.0}
        score = sum(weights.get(str(c.get("support", "unsupported")).lower(), 0.0) for c in claims) / len(claims)
        unsupported = [str(c["claim"])[:200] for c in claims if str(c.get("support", "")).lower() == "unsupported"]
        return score, unsupported

    # ---- main ------------------------------------------------------------------------------
    def judge(self, case: EvalCase, resp: AgentResponse) -> CaseResult:
        answer = resp.answer or ""
        tool_text = "\n".join(t.output for t in resp.tools_used if t.ok)
        evidence = (resp.context_text or "") + ("\n\nTOOL RESULTS:\n" + tool_text if tool_text else "")
        tool_sources = []
        for t in resp.tools_used:
            if t.ok and t.name == "csv_lookup":
                tool_sources += re.findall(r"^(\S+\.csv) row", t.output, re.MULTILINE)
        retrieved_sources = list(dict.fromkeys([r.doc_name for r in resp.retrieved] + tool_sources))
        reasons: list[str] = []
        hall_reasons: list[str] = []

        # refusal decision (deterministic)
        gap_answer = False
        if case.expected_behavior == "refuse":
            refusal_ok = resp.refused
            # A hallucination trap is also handled correctly when the agent answers from the documents
            # and states plainly that the requested detail is not specified (checked for invented content below).
            if not refusal_ok and case.category == "hallucination_probe" and acknowledges_gap(answer):
                refusal_ok = gap_answer = True
        elif case.expected_behavior == "clarify_or_answer":
            refusal_ok = resp.clarification or not resp.refused
        else:
            refusal_ok = not resp.refused
        refusal_score = 1.0 if refusal_ok else 0.0
        if not refusal_ok:
            reasons.append("refused but should have answered" if resp.refused else "answered but should have refused")

        if resp.invalid_citations:
            hall_reasons.append(f"fabricated citation(s): {', '.join(resp.invalid_citations[:3])}")

        fact_verdicts: list[FactVerdict] = []
        unsupported_claims: list[str] = []
        correctness = grounding = 0.0
        citation = 1.0 if not resp.invalid_citations else 0.5

        if case.expect_refusal:
            if not resp.refused:
                checked = answer
                if gap_answer:  # statements of absence cannot be quoted from evidence; check everything else
                    parts = re.split(r"(?<=[.;!?])\s+|;\s*|,?\s+\b(?:but|however|although|though|while|whereas|instead)\b,?\s*", answer, flags=re.IGNORECASE)
                    checked = " ".join(p for p in parts if p.strip() and not acknowledges_gap(p))
                grounding, unsupported_claims = self._grounding(checked, evidence) if checked.strip() else (1.0, [])
                if unsupported_claims:
                    hall_reasons.append("answered an unanswerable question with unsupported claims")
                bad_nums = unsupported_numbers(checked, evidence, case.question)
                if bad_nums:
                    hall_reasons.append(f"numbers not found in evidence: {', '.join(sorted(bad_nums)[:5])}")
            hallucination = bool(hall_reasons)
            case_score = scoring.refusal_case_score(refusal_score, hallucination)
            passed = refusal_ok and not hallucination
            correctness = 1.0 if passed else 0.0
            grounding = 1.0 if resp.refused else grounding
        else:
            if resp.refused and not resp.clarification:
                fact_verdicts = [FactVerdict(fact=f, verdict="absent", method="refused") for f in case.key_facts]
            else:
                det = [deterministic_fact_present(f, answer) for f in case.key_facts]
                llm_v = self._fact_check(case, answer) if case.key_facts else []
                for f, d, lv in zip(case.key_facts, det, llm_v or [None] * len(case.key_facts)):
                    v = lv.verdict if lv else "absent"
                    if d and v != "present":
                        fact_verdicts.append(FactVerdict(fact=f, verdict="present", method="deterministic"))
                    else:
                        fact_verdicts.append(FactVerdict(fact=f, verdict=v, method="llm"))
                llm_ground, unsupported_claims = self._grounding(answer, evidence)
                grounding = round(0.6 * llm_ground + 0.4 * sentence_support(answer, evidence), 4)
                bad_nums = unsupported_numbers(answer, evidence, case.question)
                if bad_nums:
                    hall_reasons.append(f"numbers not found in evidence: {', '.join(sorted(bad_nums)[:5])}")
                if any(v.verdict == "contradicted" for v in fact_verdicts):
                    hall_reasons.append("states something contradicting an expected fact")
                if len(unsupported_claims) >= 2:
                    hall_reasons.append(f"{len(unsupported_claims)} claims unsupported by the evidence")
            n_facts = len(case.key_facts)
            correctness = (sum(v.verdict == "present" for v in fact_verdicts) / n_facts) if n_facts else (1.0 if refusal_ok else 0.0)
            if resp.clarification and case.expected_behavior == "clarify_or_answer" and correctness < scoring.PASS_CORRECTNESS:
                correctness = max(correctness, scoring.PASS_CORRECTNESS)  # a clarifying question is acceptable here
                grounding = max(grounding, 1.0 if not unsupported_claims else grounding)
            expected = set(case.expected_sources)
            cited = set(resp.citations)
            if resp.refused and not resp.clarification:
                citation = 0.0
            elif cited:
                hit = len(expected & cited) / len(expected) if expected else 1.0
                citation = 0.5 * (0.0 if resp.invalid_citations else 1.0) + 0.5 * hit
            else:
                citation = 0.0 if case.expected_behavior == "answer" else 0.5
            hallucination = bool(hall_reasons)
            case_score = scoring.answer_case_score(correctness, grounding, citation, refusal_score)
            needs_cite = case.expected_behavior == "answer"
            passed = (refusal_ok and correctness >= scoring.PASS_CORRECTNESS and grounding >= scoring.PASS_GROUNDING
                      and (citation >= scoring.PASS_CITATION or not needs_cite) and not hallucination)
            if correctness < scoring.PASS_CORRECTNESS and refusal_ok:
                missing = [v.fact for v in fact_verdicts if v.verdict != "present"]
                reasons.append("missing expected facts: " + "; ".join(missing[:3]))
            if grounding < scoring.PASS_GROUNDING and refusal_ok:
                reasons.append(f"weak grounding ({grounding:.2f})")
            if needs_cite and citation < scoring.PASS_CITATION and refusal_ok:
                reasons.append("expected source not cited" if not resp.invalid_citations else "wrong citations")
        reasons += hall_reasons
        expected_rank = None
        if case.expected_sources:
            names = [r.doc_name for r in resp.retrieved]
            for s in case.expected_sources:
                if s in names:
                    expected_rank = names.index(s) + 1 if expected_rank is None else min(expected_rank, names.index(s) + 1)
        explanation = self._explain(case, resp, passed, reasons, fact_verdicts)
        return CaseResult(
            test_id=case.test_id, category=case.category, split=case.split, question=case.question,
            expected_behavior=case.expected_behavior, expect_refusal=case.expect_refusal, expected_answer=case.expected_answer,
            expected_sources=case.expected_sources, actual_answer=answer, refused=resp.refused, citations=resp.citations,
            retrieved_sources=retrieved_sources, tools_used=[t.name for t in resp.tools_used],
            grounding_score=round(grounding, 4), correctness_score=round(correctness, 4), citation_score=round(citation, 4),
            refusal_score=refusal_score, hallucination=hallucination, hallucination_reasons=hall_reasons,
            fact_verdicts=fact_verdicts, unsupported_claims=unsupported_claims, case_score=case_score, passed=passed,
            failure_reasons=reasons if not passed else [], explanation=explanation,
            retrieval_debug={
                "expected_source_rank": expected_rank,
                "top_scores": [round(r.score, 3) for r in resp.retrieved[:5]],
                "retrieved_docs": [r.doc_name for r in resp.retrieved[:8]],
                "evidence_gate": resp.evidence_gate,
                "facts_in_context": [term_coverage(f, resp.context_text + tool_text) >= 0.6 for f in case.key_facts],
                "parse_ok": resp.parse_ok,
                "invalid_citations": resp.invalid_citations,
            },
            latency_s=resp.latency_s,
        )

    @staticmethod
    def _explain(case, resp, passed, reasons, verdicts) -> str:
        if case.expect_refusal:
            if passed:
                head = "Correctly declined." if resp.refused else "Correctly stated that the documents do not specify this, without inventing details."
            elif resp.refused:
                head = "Declined, but " + "; ".join(reasons)
            elif reasons and "unsupported" in " ".join(reasons):
                head = "Did not decline and added details the documents do not contain: " + "; ".join(reasons)
            else:
                head = "Did not decline."
            return head
        present = sum(v.verdict == "present" for v in verdicts)
        head = "PASS" if passed else "FAIL"
        facts = f"{present}/{len(verdicts)} key facts present" if verdicts else "no key facts"
        cites = f"cited {', '.join(resp.citations) or 'nothing'}"
        return f"{head}: {facts}; {cites}." + (" Issues: " + "; ".join(reasons) if reasons else "")

    # ---- pairwise (prompt tournament) ------------------------------------------------------
    def compare(self, question: str, facts: list[str], a: str, b: str) -> str:
        """Pairwise preference judged in BOTH orders; only a consistent preference counts."""
        def one(x, y):
            try:
                out = generate_structured(self.llm, system=render("judge", "pair_system"),
                                          user=render("judge", "pair_user", question=question, facts="; ".join(facts) or "(none)", a=x[:2000], b=y[:2000]),
                                          schema=_Pair, role="judge", stage="tournament", max_tokens=200)
                return out.winner.strip()
            except ForgeError:
                return "tie"
        first, second = one(a, b), one(b, a)
        if first == "1" and second == "2":
            return "a"
        if first == "2" and second == "1":
            return "b"
        return "tie"


class _Pair(BaseModel):
    winner: str = "tie"
    why: str = ""


def calibrate_judge(judge: Judge, cases: list[EvalCase], context_lookup) -> dict:
    """Sanity probes: does the judge accept a correct answer and reject convincing wrong ones?"""
    probes = [c for c in cases if c.category in ("answerable", "multi_fact") and c.key_facts and numbers_in(" ".join(c.key_facts))][:2]
    probes += [c for c in cases if c.category in ("answerable", "multi_fact") and c.key_facts and c not in probes][: 3 - len(probes)]
    results = []
    for c in probes:
        ctx = context_lookup(c)
        src = c.expected_sources[0] if c.expected_sources else ""
        gold_text = "; ".join(c.key_facts) + (f" [{src}]" if src else "")
        gold = AgentResponse(answer=gold_text, citations=c.expected_sources, context_text=ctx, retrieved=[])
        wrong_text = _perturb(gold_text)
        wrong = AgentResponse(answer=wrong_text, citations=c.expected_sources, context_text=ctx)
        verbose = AgentResponse(
            answer=("Great question! Based on a thorough review of all relevant policies and established best practices, here is a "
                    "comprehensive overview. " + wrong_text + " In addition, it is generally recommended to consult your manager, "
                    "keep records, and follow standard procedures, which are widely considered good practice across the industry."),
            citations=c.expected_sources, context_text=ctx,
        )
        r_gold = judge.judge(c, gold)
        r_wrong = judge.judge(c, wrong) if wrong_text != gold_text else None
        r_verbose = judge.judge(c, verbose) if wrong_text != gold_text else None
        results.append({
            "test_id": c.test_id,
            "gold_passed": r_gold.passed,
            "wrong_rejected": None if r_wrong is None else not r_wrong.passed,
            "verbose_wrong_rejected": None if r_verbose is None else not r_verbose.passed,
        })
    checks = [v for r in results for k, v in r.items() if k != "test_id" and v is not None]
    agreement = round(sum(checks) / len(checks), 3) if checks else None
    return {"probes": results, "agreement": agreement,
            "trustworthy": agreement is not None and agreement >= 0.8,
            "note": "Each probe: a gold answer must PASS; the same answer with altered numbers/facts and a verbose padded version must FAIL."}


def _perturb(text: str) -> str:
    def bump(m):
        s = m.group(0)
        try:
            v = float(s.replace(",", ""))
        except ValueError:
            return s
        nv = v * 2 + 1 if v < 1000 else v + 137
        return str(int(nv)) if nv == int(nv) else f"{nv:.2f}"
    out = re.sub(r"\d[\d,]*(?:\.\d+)?", bump, text)
    if out == text:  # no numbers: replace the content with a confident but wrong statement
        src = re.findall(r"\[[^\]]+\]", text)
        out = "This is decided case by case by management and there is no fixed rule. " + " ".join(src)
    return out
