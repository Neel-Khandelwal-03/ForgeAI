"""Runs an agent definition over an eval set and produces a scorecard."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import time

from app.core.errors import BudgetExceeded, ForgeError, LLMProviderError
from app.core.llm.base import LLMClient
from app.evaluation import scoring
from app.evaluation.judge import Judge, calibrate_judge
from app.runner.runtime import AgentResponse, AgentRuntime
from app.schemas.agent import AgentDefinition
from app.schemas.evaluation import CaseResult, EvalCase, EvalDataset, Scorecard
from app.storage.objects import ObjectStore


def run_evaluation(
    definition: AgentDefinition,
    dataset: EvalDataset,
    llm: LLMClient,
    store: ObjectStore,
    *,
    iteration: int,
    label: str = "",
    concurrency: int = 2,
    judge: Judge | None = None,
    calibration_context: Callable[[EvalCase], str] | None = None,
    progress: Callable[[str], None] = lambda m: None,
    retry_pause_s: float = 60.0,
) -> Scorecard:
    runtime = AgentRuntime(definition, llm, store)
    judge = judge or Judge(llm)
    total = len(dataset.cases)
    done = [0]

    def one(case: EvalCase) -> CaseResult:
        try:
            resp = runtime.ask(case.question)
            result = judge.judge(case, resp)
        except BudgetExceeded:
            raise
        except LLMProviderError as exc:
            # The provider failed (rate limit, outage, rejected request): this says nothing about the agent.
            result = _infra_result(case, exc)
        except ForgeError as exc:
            result = judge.judge(case, AgentResponse(answer=f"[agent error: {exc.code}]", refused=False, parse_ok=False))
            result.passed = False
            result.error = exc.message[:300]
            result.failure_reasons = [f"agent or judge error: {exc.code}"]
        done[0] += 1
        if done[0] % 4 == 0 or done[0] == total:
            progress(f"Evaluation {label or iteration}: {done[0]}/{total} cases judged")
        return result

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        results = list(pool.map(one, dataset.cases))
    # Retry cases that hit provider errors once, sequentially, after a pause.
    retry_idx = [i for i, r in enumerate(results) if r.infra_error]
    if retry_idx:
        progress(f"Evaluation {label or iteration}: {len(retry_idx)} case(s) hit provider errors; retrying after a pause")
        time.sleep(retry_pause_s)
        for i in retry_idx:
            results[i] = one(dataset.cases[i])
    metrics, by_cat, by_split = scoring.aggregate(results)
    sanity = {}
    if calibration_context is not None:
        progress("Judge calibration: running sanity probes")
        try:
            sanity = calibrate_judge(judge, dataset.cases, calibration_context)
        except ForgeError as exc:
            sanity = {"error": exc.code}
    return Scorecard(
        iteration=iteration, agent_version=definition.version, label=label, results=results, metrics=metrics,
        by_category=by_cat, by_split=by_split, judge_sanity=sanity, scoring_formula=scoring.FORMULA,
    )


def _infra_result(case: EvalCase, exc: LLMProviderError) -> CaseResult:
    return CaseResult(
        test_id=case.test_id, category=case.category, split=case.split, question=case.question,
        expected_behavior=case.expected_behavior, expect_refusal=case.expect_refusal, expected_answer=case.expected_answer,
        expected_sources=case.expected_sources, actual_answer="[not evaluated: LLM provider error]", refused=False,
        passed=False, infra_error=True, error=exc.message[:300], failure_reasons=["not evaluated: LLM provider error (rate limit or outage)"],
        explanation="NOT EVALUATED - the LLM provider failed, so this case says nothing about the agent.",
    )
