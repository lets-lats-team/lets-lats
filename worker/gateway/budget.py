"""G8 분석 1건의 예산: 호출 수, 경과 초, 비용 (AI 설계 8장, 11.2 분석 1건 상한, D-021).

Budget.wrap으로 감싼 어댑터는 호출마다 finally에서 호출 수와 토큰 비용을 더하고 호출 기록(log)을 남긴다. 예외가 난 호출도 센다.
작업에 들어갈 때는 exhausted()로 G1 재요청 몫까지 보고, 호출 직전에는 over()로 상한 자체를 본다(G1 재요청이 상한을 넘지 않게).
"""
from __future__ import annotations

import time

RESERVE = 2                     # 작업 하나는 모델마다 G1 재요청까지 최대 2회 부른다


class Budget:
    def __init__(self, calls: int, seconds: float, usd: float, prices: dict[str, tuple[float, float]], clock=time.monotonic):
        self.max_calls, self.max_seconds, self.max_usd = calls, seconds, usd
        self.prices = prices        # 모델 이름 → 100만 토큰당 (입력, 출력) 달러
        self.clock = clock
        self.started = clock()
        self.calls = 0
        self.usd = 0.0
        self.log: list[tuple[str, int, int, int]] = []     # (모델, 지연 ms, 입력 토큰, 출력 토큰)

    # shortcut: 시간 예산은 호출 직전에만 보고 남은 시간으로 timeout을 줄이지 않는다. 마지막 호출이 timeout x (재시도+1)만큼 넘길 수 있다(L1 medium 약 52초). M3A에서 남은 시간으로 timeout을 줄인다
    def exhausted(self, reserve: int = RESERVE) -> bool:
        return (self.calls + reserve > self.max_calls or self.clock() - self.started >= self.max_seconds
                or self.usd >= self.max_usd)

    def over(self) -> bool:
        return (self.calls >= self.max_calls or self.clock() - self.started >= self.max_seconds
                or self.usd >= self.max_usd)

    def wrap(self, provider) -> "Metered":
        return Metered(provider, self)


class Metered:
    """어댑터를 감싼다. 실행 틀이 쓰는 name과 usage는 안쪽 어댑터 것을 그대로 보인다."""

    def __init__(self, provider, budget: Budget):
        self.inner, self.budget = provider, budget
        self.blocked = False        # 상한 때문에 부르지 않은 호출이 있었다. run_role이 그 작업을 AI_BUDGET으로 바꾼다

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def usage(self) -> dict | None:
        return getattr(self.inner, "usage", None)

    def complete(self, system_prompt: str, schema: dict, parts: list) -> dict | None:
        return self._call(self.inner.complete, system_prompt, schema, parts)

    def tool_step(self, prompt: str, data: dict, tools: list, timeout_s=None) -> dict | None:
        timeout = self.budget.max_seconds - (self.budget.clock() - self.budget.started)
        if timeout_s is not None:
            timeout = min(timeout, timeout_s)
        return self._call(self.inner.tool_step, prompt, data, tools, max(0.001, timeout))

    def _call(self, method, *args):
        if self.budget.over():
            self.blocked = True
            raise BudgetExceeded(self.inner.name)
        started = time.perf_counter()
        try:
            return method(*args)
        finally:
            b, u = self.budget, self.usage or {}
            price_in, price_out = b.prices[self.inner.name]
            b.calls += 1
            b.usd += (u.get("tokensIn", 0) * price_in + u.get("tokensOut", 0) * price_out) / 1_000_000
            b.log.append((self.inner.name, int((time.perf_counter() - started) * 1000),
                          u.get("tokensIn", 0), u.get("tokensOut", 0)))


class BudgetExceeded(Exception):
    """상한을 넘어 부르지 않았다. 실행 틀은 무응답으로 받고 run_role이 AI_BUDGET으로 바꾼다."""
