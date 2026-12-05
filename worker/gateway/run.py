"""역할 하나를 문서 하나에 돌린다 (AI 설계 11.3 run_role, 11.4 실행 순서 1~6). 시연(P0)은 확인 모델 없이 단독이다."""
from __future__ import annotations

from worker.roles.contract import AIResult, AITask, DocumentRef, RoleContext, RoleModule

from . import harness
from .budget import Budget


def _over_budget(module: RoleModule, task: AITask | None) -> AIResult:
    return AIResult(role=module.role, target_key=task.target_key if task else module.role, pair_key=None,
                    status="HELD", hold_code="AI_BUDGET", candidates={}, agreed=None,
                    source=task.source if task else None, calls=[])


def run_role(module: RoleModule, ctx: RoleContext, doc: DocumentRef, provider, budget: Budget) -> list[AIResult]:
    """예산을 이미 다 썼으면 prepare를 부르지 않는다. 작업마다 부르기 전에 다시 보고 넘으면 그 작업은 모델 호출 없이 AI_BUDGET."""
    if budget.exhausted():
        return [_over_budget(module, None)]
    metered = budget.wrap(provider)
    out: list[AIResult] = []
    for task in module.prepare(ctx, doc):
        if budget.exhausted():
            out.append(_over_budget(module, task))
            continue
        metered.blocked = False
        results = harness.run_task(module, task, metered)
        if metered.blocked:                 # G1 재요청이 상한에 막혔다. 막힌 마지막 기록을 빼고 앞선 호출 기록은 남긴다
            results = [_over_budget(module, task).model_copy(update={"calls": results[0].calls[:-1]})]
        out += results
    return out
