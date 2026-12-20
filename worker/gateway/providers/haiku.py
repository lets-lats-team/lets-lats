"""Claude Haiku 5.5 어댑터. Anthropic Messages API 직접 호출, output_config json_schema (AI 설계 11.2, 송재원 결정 12/5).

effort가 없으면 thinking을 끈다. Haiku 5.5는 기본으로 생각을 켜고 그 토큰이 max_tokens를 먹는다(L3 평가 실측 2026-11-26).
effort를 주면 adaptive thinking과 그 추론 강도로 부른다. 생각 토큰도 max_tokens 안에서 쓰므로 부르는 쪽이 max_tokens를 넉넉히 준다.
형식 오류(max_tokens나 컨텍스트 한도 잘림, JSON 해석 실패)는 None, 상태 오류와 거절은 예외다(Luna와 같은 규칙).
"""
from __future__ import annotations

import json

from .common import ProviderRefused, text_of


class HaikuProvider:
    def __init__(self, model: str, max_tokens: int, timeout_s: float, effort: str | None = None, client=None):
        self.name, self.max_tokens, self.timeout_s, self.effort = model, max_tokens, timeout_s, effort
        self._client = client
        self.usage: dict | None = None

    def _sdk(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(timeout=self.timeout_s, max_retries=1)
        return self._client

    def complete(self, system_prompt: str, schema: dict, parts: list) -> dict | None:
        self.usage = None
        output_config = {"format": {"type": "json_schema", "schema": schema}}
        if self.effort:
            output_config["effort"] = self.effort
        resp = self._sdk().messages.create(
            model=self.name, max_tokens=self.max_tokens, system=system_prompt,
            thinking={"type": "adaptive"} if self.effort else {"type": "disabled"},
            messages=[{"role": "user", "content": text_of(parts)}], output_config=output_config)
        self.usage = {"responseId": resp.id, "tokensIn": resp.usage.input_tokens, "tokensOut": resp.usage.output_tokens}
        if resp.stop_reason == "refusal":
            raise ProviderRefused(self.name)
        if resp.stop_reason in ("max_tokens", "model_context_window_exceeded"):   # 잘린 응답
            return None
        try:
            return json.loads(next((b.text for b in resp.content if b.type == "text"), ""))
        except json.JSONDecodeError:
            return None

    def tool_step(self, prompt: str, data: dict, tools: list, timeout: float) -> dict | None:
        self.usage = None
        resp = self._sdk().with_options(timeout=min(timeout, self.timeout_s), max_retries=0).messages.create(
            model=self.name, max_tokens=self.max_tokens, system=prompt, thinking={"type": "disabled"},
            messages=[{"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
            tools=[{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools],
            tool_choice={"type": "any", "disable_parallel_tool_use": True})
        self.usage = {"responseId": resp.id, "tokensIn": resp.usage.input_tokens, "tokensOut": resp.usage.output_tokens}
        calls = [block for block in resp.content if block.type == "tool_use"]
        if resp.stop_reason != "tool_use" or len(calls) != 1:
            return None
        return {"name": calls[0].name, "arguments": calls[0].input}
