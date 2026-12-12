"""역할 모듈을 돌리는 실행 틀 (AI 설계 11.4 실행 순서 2~6).

prepare가 만든 작업마다 모델을 부르고 G1(응답 스키마) 검사에서 틀리면 한 번 다시 묻는다. 통과한 응답은 역할 모듈의
postprocess로 후보를 만들고 후보마다 결과(AIResult)를 낸다. 시연(P0)은 모델 하나로 돌리고, 확인 모델을 주면
pair_key로 짝지어 value를 비교한다(G5). G4와 저장은 여기서 하지 않는다.
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter
from typing import Protocol

from jsonschema import Draft202012Validator

from worker.roles.contract import (HOLD_PRIORITY, AIResult, AITask, CallMeta, DocumentRef, RoleContext, RoleModule,
                                   normalize_text)

log = logging.getLogger(__name__)
REQUEST_ID = re.compile(r"req_[A-Za-z0-9]{1,96}")     # 두 공급사의 요청 ID 형식. 입력 글자가 우연히 맞기 어렵게 접두사까지 요구한다
ERROR_TYPES = {"invalid_request_error", "authentication_error", "permission_error", "not_found_error", "request_too_large",
               "rate_limit_error", "api_error", "overloaded_error", "billing_error", "timeout_error", "server_error",
               "insufficient_quota", "conflict_error", "service_unavailable_error"}
# 공급사 문서에 적힌 지출 한도 초과 표시. Anthropic은 오류 문구의 시작, OpenAI는 오류 코드다
SPEND_LIMIT_PREFIXES = ("You have reached your specified API usage limits",
                        "You have reached your specified workspace API usage limits")
SPEND_LIMIT_CODES = {"organization_spend_limit_exceeded", "project_spend_limit_exceeded", "api_key_spend_limit_exceeded"}


def _status_detail(e: Exception) -> str:
    """상태 코드, 요청 ID, 오류 종류. 정수 코드와 정해진 형식과 목록에 든 값만 남기고 나머지는 남기지 않는다"""
    try:
        code = getattr(e, "status_code", None)
        out = f" {code}" if isinstance(code, int) and not isinstance(code, bool) else ""
        if getattr(e, "response", None) is None:
            return out
        rid, kind = getattr(e, "request_id", None), getattr(e, "type", None)
        rid = "없음" if rid is None else rid if isinstance(rid, str) and REQUEST_ID.fullmatch(rid) else "형식 밖"
        kind = kind if isinstance(kind, str) and kind in ERROR_TYPES else "알 수 없음"
        try:      # 원인 확인이 깨져도 앞에서 얻은 상태 코드와 요청 ID, 오류 종류는 남긴다
            msg, api_code = getattr(e, "api_message", None), getattr(e, "code", None)
            spent = (code == 400 and kind == "invalid_request_error" and isinstance(msg, str) and msg.startswith(SPEND_LIMIT_PREFIXES)
                     or isinstance(api_code, str) and api_code in SPEND_LIMIT_CODES)     # 문구와 코드 자체는 남기지 않고 고정 문구만 남긴다
        except Exception:  # noqa: BLE001
            spent = False
        return f"{out} 요청ID={rid} 오류종류={kind}{' 원인=지출한도초과' if spent else ''}"
    except Exception:  # noqa: BLE001 - 로그 때문에 호출 결과가 바뀌면 안 된다
        return ""


class Provider(Protocol):
    name: str

    def complete(self, system_prompt: str, schema: dict, parts: list) -> dict | None: ...   # None은 형식 오류(G1)


def _call(module: RoleModule, task: AITask, provider: Provider, is_primary: bool) -> tuple[dict | None, list[CallMeta]]:
    validator = Draft202012Validator(module.schema)
    calls = []
    for _ in range(2):                # G1 실패면 1회 다시 묻는다
        started = time.perf_counter()
        failed = False
        try:
            response = provider.complete(module.system_prompt, module.schema, task.parts)
        except Exception as e:  # 시간 초과와 공급사 오류의 재시도는 게이트웨이(M2A) 몫이다. 여기서는 이 작업만 무응답으로 둔다
            # 공급사 오류 메시지와 응답 본문에 입력한 도면 글자가 되풀이될 수 있어 예외 종류, 상태 코드, 형식을 검사한 요청 ID와 오류 종류만 남긴다
            log.warning("%s %s 호출 실패 %s%s", task.role, task.target_key, type(e).__name__, _status_detail(e))
            failed = True
        usage = getattr(provider, "usage", None) or {}   # 실제 어댑터가 남긴 응답 ID와 토큰. 가짜 어댑터는 없다
        calls.append(CallMeta(model=provider.name, is_primary=is_primary, response_id=usage.get("responseId"),
                              latency_ms=int((time.perf_counter() - started) * 1000),
                              tokens_in=usage.get("tokensIn", 0), tokens_out=usage.get("tokensOut", 0)))
        if failed:
            return None, calls
        if validator.is_valid(response):          # JSON null 같은 형식 오류는 다시 묻는다
            return response, calls
    return None, calls


def _worst(*holds):
    holds = [h for h in holds if h]
    return min(holds, key=HOLD_PRIORITY.index) if holds else None


def _norm(value):
    """G5 비교용 공통 정규화. 문자열은 normalize_text, 목록과 객체는 안쪽까지."""
    if isinstance(value, str):
        return normalize_text(value)
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_norm(v) for v in value]
    return value


def _candidates(module: RoleModule, task: AITask, provider: Provider, is_primary: bool):
    """한 모델의 후보를 (pair_key, 후보, 보류 코드)로 낸다. 응답이 없으면 None. 같은 키가 겹치면 AI_OUT_OF_DOMAIN."""
    response, calls = _call(module, task, provider, is_primary)
    if response is None:
        return None, calls
    candidates = module.postprocess(task, response)
    keys = [module.pair_key(c) for c in candidates]
    dup = {k for k, n in Counter(keys).items() if n > 1}
    return [(k, c, _worst(c.hold_code, "AI_OUT_OF_DOMAIN" if k in dup else None))
            for k, c in zip(keys, candidates)], calls


def run_task(module: RoleModule, task: AITask, provider: Provider,
             verifier: Provider | None = None) -> list[AIResult]:
    """verifier가 없거나 작업이 출력에 쓰이지 않으면(affects_output=False) 단독으로 돌리고 agreed는 None이다.
    그 밖에는 pair_key로 짝지어 value를 비교한다(G5). 한 모델 안에서 겹친 키는 짝짓지 않고 AI_OUT_OF_DOMAIN이다."""
    if verifier is not None and verifier.name == provider.name:
        raise ValueError("주 모델과 확인 모델의 이름이 같으면 후보를 구분할 수 없다")
    def result(pair_key, hold_code, candidates, agreed) -> AIResult:
        return AIResult(role=task.role, target_key=task.target_key, pair_key=pair_key,
                        status="HELD" if hold_code else "PENDING", hold_code=hold_code,
                        candidates=candidates, agreed=agreed, source=task.source, calls=calls)

    def empty() -> list[AIResult]:
        return [] if module.allow_empty else [result(None, "AI_UNREADABLE", {}, None)]

    primary, calls = _candidates(module, task, provider, True)
    if verifier is None or not task.affects_output:
        if primary is None:
            return [result(None, "AI_NO_RESPONSE", {}, None)]
        return [result(k, h, {provider.name: c}, None) for k, c, h in primary] or empty()

    checked, verifier_calls = _candidates(module, task, verifier, False)
    calls = calls + verifier_calls
    if primary is None and checked is None:
        return [result(None, "AI_NO_RESPONSE", {}, None)]
    if primary is None or checked is None:      # 한쪽만 응답: 남은 후보로 결과를 만들고 AI_NO_RESPONSE
        side, name = (checked, verifier.name) if primary is None else (primary, provider.name)
        return [result(k, _worst(h, "AI_NO_RESPONSE"), {name: c}, None) for k, c, h in side]             or [result(None, "AI_NO_RESPONSE", {}, None)]
    if not primary and not checked:
        return empty()
    sides = ((provider.name, primary), (verifier.name, checked))
    dup = {k for _, side in sides for k, n in Counter(k for k, _, _ in side).items() if n > 1}
    pairs: dict[str, dict[str, tuple]] = {}
    out = []
    for name, side in sides:
        for k, c, h in side:
            if k in dup:                         # 겹친 키는 어느 후보와 짝지을지 정할 수 없어 후보마다 따로 남긴다
                out.append(result(k, _worst(h, "AI_DISAGREE"), {name: c}, False))
            else:
                pairs.setdefault(k, {})[name] = (c, h)
    for k, by_model in pairs.items():
        holds = [h for _, h in by_model.values()]
        values = [_norm(c.value) for c, _ in by_model.values()]
        agreed = len(values) == 2 and values[0] == values[1]
        out.append(result(k, _worst(*holds, None if agreed else "AI_DISAGREE"),
                          {name: c for name, (c, _) in by_model.items()}, agreed))
    return out


def run_document(module: RoleModule, ctx: RoleContext, doc: DocumentRef, provider: Provider,
                 verifier: Provider | None = None) -> list[AIResult]:
    """문서 하나의 모든 작업을 돌린다. prepare의 RoleInputError는 그대로 올려 감독이 그 문서만 실패로 처리하게 한다."""
    return [r for task in module.prepare(ctx, doc) for r in run_task(module, task, provider, verifier)]
