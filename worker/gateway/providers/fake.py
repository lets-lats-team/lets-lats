"""시험용 모델 어댑터. 미리 정한 응답을 순서대로 돌려주고 받은 요청을 기록한다. 네트워크를 쓰지 않는다."""
from __future__ import annotations

from worker.roles.contract import Part


class FakeProvider:
    def __init__(self, responses: list[dict | Exception], name: str = "fake"):
        self.responses = list(responses)
        self.name = name
        self.requests: list[dict] = []

    def complete(self, system_prompt: str, schema: dict, parts: list[Part]) -> dict:
        self.requests.append({"system_prompt": system_prompt, "schema": schema, "parts": parts})
        if not self.responses:
            raise RuntimeError("가짜 응답이 남아 있지 않다")
        response = self.responses.pop(0)
        if isinstance(response, Exception):   # 시간 초과나 공급사 오류를 흉내 낸다
            raise response
        return response
