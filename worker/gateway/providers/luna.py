"""GPT-6 Luna 어댑터. OpenAI Responses API, Structured Outputs strict, store=False (AI 설계 11.2).

형식 오류(status incomplete 잘림, JSON 해석 실패)는 None을 돌려 실행 틀이 1회 다시 묻게 한다(G1).
상태 오류, 연결 오류, 시간 초과, 거절, failed 같은 그 밖의 status는 예외로 올려 그 작업을 AI_NO_RESPONSE로 둔다.
"""
from __future__ import annotations

import json

from .common import ProviderError, ProviderRefused, text_of


class LunaProvider:
    def __init__(self, model: str, max_tokens: int, timeout_s: float, effort: str = "low", client=None):
        self.name, self.max_tokens, self.timeout_s, self.effort = model, max_tokens, timeout_s, effort
        self._client = client
        self.usage: dict | None = None

    def _sdk(self):
        if self._client is None:              # 키가 없는 시험과 AI를 끈 분석은 SDK를 만들지 않는다
            import openai
            self._client = openai.OpenAI(timeout=self.timeout_s, max_retries=1)   # 429, 5xx, 시간 초과 1회 재시도
        return self._client

    def complete(self, system_prompt: str, schema: dict, parts: list) -> dict | None:
        self.usage = None
        resp = self._sdk().responses.create(
            model=self.name, instructions=system_prompt, input=text_of(parts), store=False,
            max_output_tokens=self.max_tokens, reasoning={"effort": self.effort},
            text={"format": {"type": "json_schema", "name": "role_response", "schema": schema, "strict": True}})
        u = getattr(resp, "usage", None)
        self.usage = {"responseId": getattr(resp, "id", None), "tokensIn": getattr(u, "input_tokens", 0) or 0,
                      "tokensOut": getattr(u, "output_tokens", 0) or 0}
        # 거절은 status가 completed여도 출력 안의 refusal 항목으로 온다
        if any(getattr(c, "type", None) == "refusal" for item in (resp.output or []) for c in (getattr(item, "content", None) or [])):
            raise ProviderRefused(self.name)
        if resp.status == "incomplete":       # max_output_tokens 잘림은 형식 오류로 1회 다시 묻는다
            return None
        if resp.status != "completed":
            raise ProviderError(f"{self.name} status {resp.status}")
        try:
            return json.loads(resp.output_text or "")
        except json.JSONDecodeError:
            return None

    def tool_step(self, prompt: str, data: dict, tools: list, timeout: float) -> dict | None:
        self.usage = None
        resp = self._sdk().with_options(timeout=min(timeout, self.timeout_s), max_retries=0).responses.create(
            model=self.name, instructions=prompt, input=json.dumps(data, ensure_ascii=False), store=False,
            max_output_tokens=self.max_tokens, reasoning={"effort": self.effort},
            tools=[{"type": "function", "name": t["name"], "description": t["description"],
                    "parameters": t["schema"], "strict": True} for t in tools],
            tool_choice="required", parallel_tool_calls=False)
        u = getattr(resp, "usage", None)
        self.usage = {"responseId": getattr(resp, "id", None), "tokensIn": getattr(u, "input_tokens", 0) or 0,
                      "tokensOut": getattr(u, "output_tokens", 0) or 0}
        calls = [item for item in resp.output or [] if item.type == "function_call"]
        if resp.status != "completed" or len(calls) != 1:
            return None
        try:
            return {"name": calls[0].name, "arguments": json.loads(calls[0].arguments)}
        except json.JSONDecodeError:
            return None
