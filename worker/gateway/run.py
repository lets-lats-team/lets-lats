"""역할 하나를 문서 하나에 돌린다 (AI 설계 11.3 run_role, 11.4 실행 순서 1~6). 확인 모델을 주면 두 모델로 돌린다(G5)."""
from __future__ import annotations

from worker.roles.contract import AIResult, AITask, DocumentRef, RoleContext, RoleModule

from . import harness
from .budget import RESERVE, Budget


def _over_budget(module: RoleModule, task: AITask | None) -> AIResult:
    return AIResult(role=module.role, target_key=task.target_key if task else module.role, pair_key=None,
                    status="HELD", hold_code="AI_BUDGET", candidates={}, agreed=None,
                    source=task.source if task else None, calls=[])


def run_role(module: RoleModule, ctx: RoleContext, doc: DocumentRef, provider, budget: Budget,
             verifier=None, *, checkpoint=None, tasks: list[AITask] | None = None) -> list[AIResult]:
    """예산을 이미 다 썼으면 prepare를 부르지 않는다. 작업마다 부르기 전에 다시 보고 넘으면 그 작업은 모델 호출 없이 AI_BUDGET.
    tasks를 주면 prepare를 부르지 않고 그 작업만 돌린다 (엔진이 작업을 먼저 보고 일부만 돌릴 때)."""
    metered = [budget.wrap(p) for p in (provider, verifier) if p is not None]
    reserve = RESERVE * len(metered)
    if budget.exhausted(reserve):
        return [_over_budget(module, None)]
    out: list[AIResult] = []
    for task in module.prepare(ctx, doc) if tasks is None else tasks:
        if budget.exhausted(reserve):
            out.append(_over_budget(module, task))
            continue
        if checkpoint is not None:
            checkpoint()
        for m in metered:
            m.blocked = False
        results = harness.run_task(module, task, *metered)
        # 상한에 막힌 작업. 막힌 모델마다 맨 끝에 하나씩 남은 기록을 빼고 앞선 호출 기록은 남긴다(주 모델이 막히면 확인 모델도 막힌다)
        if blocked := sum(m.blocked for m in metered):
            results = [_over_budget(module, task).model_copy(update={"calls": results[0].calls[:-blocked]})]
        out += results
    return out
