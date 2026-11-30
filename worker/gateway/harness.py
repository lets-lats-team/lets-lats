"""역할 모듈 하나를 모델 하나로 돌리는 실행 틀 (AI 설계 11.4 실행 순서 2~6, 시연 P0의 단독 역할).

prepare가 만든 작업마다 모델을 부르고 G1(응답 스키마) 검사에서 틀리면 한 번 다시 묻는다. 통과한 응답은 역할 모듈의
postprocess로 후보를 만들고 후보마다 결과(AIResult)를 낸다. 교차 확인(G5)과 G4, 저장은 여기서 하지 않는다.
"""
from __future__ import annotations

import time
from collections import Counter
from typing import Protocol

from jsonschema import Draft202012Validator

from worker.roles.contract import HOLD_PRIORITY, AIResult, AITask, CallMeta, DocumentRef, RoleContext, RoleModule


class Provider(Protocol):
    name: str

    def complete(self, system_prompt: str, schema: dict, parts: list) -> dict: ...


def _call(module: RoleModule, task: AITask, provider: Provider) -> tuple[dict | None, list[CallMeta]]:
    validator = Draft202012Validator(module.schema)
    calls = []
    for _ in range(2):                # G1 실패면 1회 다시 묻는다
        started = time.perf_counter()
        failed = False
        try:
            response = provider.complete(module.system_prompt, module.schema, task.parts)
        except Exception:  # 시간 초과와 공급사 오류의 재시도는 게이트웨이(M2A) 몫이다. 여기서는 이 작업만 무응답으로 둔다
            failed = True
        calls.append(CallMeta(model=provider.name, is_primary=True, response_id=None,
                              latency_ms=int((time.perf_counter() - started) * 1000), tokens_in=0, tokens_out=0))
        if failed:
            return None, calls
        if validator.is_valid(response):          # JSON null 같은 형식 오류는 다시 묻는다
            return response, calls
    return None, calls


def run_task(module: RoleModule, task: AITask, provider: Provider) -> list[AIResult]:
    def result(pair_key, hold_code, candidates) -> AIResult:
        return AIResult(role=task.role, target_key=task.target_key, pair_key=pair_key,
                        status="HELD" if hold_code else "PENDING", hold_code=hold_code,
                        candidates=candidates, agreed=None, source=task.source, calls=calls)

    response, calls = _call(module, task, provider)
    if response is None:
        return [result(None, "AI_NO_RESPONSE", {})]
    candidates = module.postprocess(task, response)
    if not candidates:
        return [] if module.allow_empty else [result(None, "AI_UNREADABLE", {})]
    keys = [module.pair_key(c) for c in candidates]
    dup = {k for k, n in Counter(keys).items() if n > 1}
    out = []
    for key, c in zip(keys, candidates):
        holds = [h for h in (c.hold_code, "AI_OUT_OF_DOMAIN" if key in dup else None) if h]
        hold = min(holds, key=HOLD_PRIORITY.index) if holds else None
        out.append(result(key, hold, {provider.name: c}))
    return out


def run_document(module: RoleModule, ctx: RoleContext, doc: DocumentRef, provider: Provider) -> list[AIResult]:
    """문서 하나의 모든 작업을 돌린다. prepare의 RoleInputError는 그대로 올려 감독이 그 문서만 실패로 처리하게 한다."""
    return [r for task in module.prepare(ctx, doc) for r in run_task(module, task, provider)]
