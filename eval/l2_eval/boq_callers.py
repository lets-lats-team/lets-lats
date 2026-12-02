"""L2 계약 1.2 (BOQ_MAP, worker/roles/l2_boq) 평가용 실제 모델 호출 함수. call(task: AITask, model) -> dict | None

- claude-* : Anthropic SDK 구조화 출력 (output_config.format)
- gpt-*    : OpenAI Responses API Structured Outputs strict, store=false
gt, fake-wrong은 boq_map.py에 있다. 실제 모델은 내역서 셀 글자를 외부로 보낸다 (AI 설계 16장: 동의 후 실행).
키는 환경 변수(OPENAI_API_KEY, ANTHROPIC_API_KEY)로만 받는다.

L2 브랜치가 L3 평가(l3_eval)에 기대지 않도록 따로 둔다. 예전 3단계 평가 호출은 callers.py (worker/steps/s5_docs/l2).
"""
from __future__ import annotations

import json
import time

CALL_LOG: list[dict] = []     # 호출 기록 (원문 없음): 작업 키, 모델, 걸린 초, 입력, 출력 토큰, 실패 사유
FAILED_RAW: list[dict] = []   # 끊김, 해석 실패 호출의 원래 응답 (진단용, run_demo_eval이 failed_raw.json에 저장)
L2_MAX_TOKENS = 4096          # 평가 실행기 RoleLimits(max_tokens=4096)와 같게
L2_TIMEOUT = 40.0             # 평가 실행기 RoleLimits(timeout_s=40)와 같게
SCHEMA_NAME = "boq_map"
# Haiku 5.5는 thinking을 안 주면 adaptive thinking이 켜져 생각 토큰이 max_tokens를 먹는다 (트러블슈팅 기록 2026-11-26)
HAIKU_THINKING = {"type": "disabled"}


def _log(task, model, t0, inp=0, out=0, error="", raw=None):
    CALL_LOG.append({"target_key": task.target_key, "model": model, "sec": round(time.monotonic() - t0, 2),
                     "in_tok": inp or 0, "out_tok": out or 0, "error": error})
    if raw is not None:
        FAILED_RAW.append({"target_key": task.target_key, "model": model, "error": error,
                           "in_tok": inp or 0, "out_tok": out or 0, "raw": raw})


def anthropic_caller(module, client=None):
    import anthropic
    client = client or anthropic.Anthropic(timeout=L2_TIMEOUT, max_retries=1)

    def call(task, model):
        t0 = time.monotonic()
        try:
            resp = client.messages.create(model=model, max_tokens=L2_MAX_TOKENS, system=module.system_prompt,
                                          thinking=HAIKU_THINKING,
                                          messages=[{"role": "user", "content": task.parts[0].text}],
                                          output_config={"format": {"type": "json_schema", "schema": module.schema}})
        except anthropic.APIStatusError as e:
            _log(task, model, t0, error=f"{type(e).__name__} {e.status_code}")
            return None
        except anthropic.APIConnectionError as e:
            _log(task, model, t0, error=type(e).__name__)
            return None
        u = resp.usage
        text = next((b.text for b in resp.content if b.type == "text"), "")
        if resp.stop_reason in ("refusal", "max_tokens"):
            _log(task, model, t0, u.input_tokens, u.output_tokens, f"stop_reason={resp.stop_reason}", raw=text)
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            _log(task, model, t0, u.input_tokens, u.output_tokens, "JSON 해석 실패", raw=text)
            return None
        _log(task, model, t0, u.input_tokens, u.output_tokens)
        return parsed
    return call


def openai_caller(module, effort: str | None = "low", client=None):
    import openai
    client = client or openai.OpenAI(timeout=L2_TIMEOUT, max_retries=1)

    def call(task, model):
        kw = dict(model=model, instructions=module.system_prompt, input=task.parts[0].text, store=False,
                  max_output_tokens=L2_MAX_TOKENS,
                  text={"format": {"type": "json_schema", "name": SCHEMA_NAME, "schema": module.schema, "strict": True}})
        if effort:
            kw["reasoning"] = {"effort": effort}
        t0 = time.monotonic()
        try:
            resp = client.responses.create(**kw)
        except openai.APIStatusError as e:
            _log(task, model, t0, error=f"{type(e).__name__} {e.status_code}")
            return None
        except openai.APIConnectionError as e:
            _log(task, model, t0, error=type(e).__name__)
            return None
        u = getattr(resp, "usage", None)
        inp, out = (getattr(u, "input_tokens", 0), getattr(u, "output_tokens", 0)) if u else (0, 0)
        if getattr(resp, "status", "completed") != "completed":
            _log(task, model, t0, inp, out, f"status={resp.status}", raw=getattr(resp, "output_text", "") or "")
            return None
        try:
            parsed = json.loads(resp.output_text or "")
        except json.JSONDecodeError:
            _log(task, model, t0, inp, out, "JSON 해석 실패", raw=resp.output_text or "")
            return None
        _log(task, model, t0, inp, out)
        return parsed
    return call
