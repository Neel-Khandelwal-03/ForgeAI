"""Runs an agent definition over an eval set and produces a scorecard."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from app.core.errors import BudgetExceeded, ForgeError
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
