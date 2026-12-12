"""역할별 모델 배정과 한도. worker/config/ai_routing.json을 읽는다(D-064. 설계서의 config/ai_routing.yaml 자리).

설정은 워커 Docker 빌드 범위(worker/) 안에 있어야 이미지에 들어간다. YAML은 의존성이 하나 늘어 JSON을 쓴다.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from worker.roles.contract import RoleLimits

from .budget import Budget
from .providers.haiku import HaikuProvider
from .providers.luna import LunaProvider

log = logging.getLogger(__name__)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "ai_routing.json"
ADAPTERS = {"luna": (LunaProvider, "OPENAI_API_KEY"), "haiku": (HaikuProvider, "ANTHROPIC_API_KEY")}


def key_problems() -> list[tuple[str, str]]:
    """AI 키 환경 변수 중 호출을 깨뜨리는 값을 (변수 이름, 문제 종류)로 낸다. 키는 읽기만 하고 남기지 않는다."""
    problems = []
    for name in dict.fromkeys(var for _, var in ADAPTERS.values()):
        value = os.environ.get(name, "")
        if not value.isprintable():
            problems.append((name, "제어 문자"))
        elif any(c.isspace() for c in value):
            problems.append((name, "공백"))
        elif not value.isascii():
            problems.append((name, "ASCII 밖 글자"))
    return problems


class Routing:
    def __init__(self, config: dict | None = None):
        self.config = config or json.loads(CONFIG.read_text(encoding="utf-8"))

    def limits(self, role: str) -> RoleLimits:
        return RoleLimits(**{k: v for k, v in self.config["roles"][role].items() if k not in ("primary", "verifier", "effort", "verifierEffort")})

    def primary(self, role: str) -> str:
        return self.config["roles"][role]["primary"]

    def verifier(self, role: str) -> str | None:
        """역할의 확인 모델(G5). 배정이 없거나 키가 없으면 None이고 주 모델 단독으로 돈다."""
        name = self.config["roles"][role].get("verifier")
        if name and not os.environ.get(ADAPTERS[name][1]):
            log.warning("%s 확인 모델 %s의 키가 없어 주 모델만 쓴다", role, name)
            return None
        return name

    def model(self, provider: str) -> str:
        return self.config["providers"][provider]["model"]

    def ready(self, role: str) -> bool:
        """역할 배정이 있고 주 모델의 키가 환경 변수에 있는가. 키 값은 읽기만 하고 남기지 않는다."""
        return role in self.config["roles"] and bool(os.environ.get(ADAPTERS[self.primary(role)][1]))

    def verifier_provider(self, role: str):
        """확인 모델의 어댑터. 확인 모델을 쓰지 않으면 None. 추론 강도는 verifierEffort를 쓴다."""
        name = self.verifier(role)
        return self.provider(role, name, "verifierEffort") if name else None

    def provider(self, role: str, provider: str | None = None, effort_key: str = "effort"):
        """역할의 어댑터. provider를 주면 그 제공사로 만든다(Haiku 스모크). SDK는 첫 호출 때 만든다."""
        name = provider or self.primary(role)
        lim = self.limits(role)
        extra = {}
        if effort := self.config["roles"][role].get(effort_key):     # 없으면 어댑터 기본(Luna low, Haiku 생각 끔)
            extra["effort"] = effort
        return ADAPTERS[name][0](self.model(name), max_tokens=lim.max_tokens, timeout_s=lim.timeout_s, **extra)

    def budget(self, clock=time.monotonic) -> Budget:
        b = self.config["budgetPerAnalysis"]
        prices = {p["model"]: tuple(p["usdPerMTok"]) for p in self.config["providers"].values()}
        return Budget(b["calls"], b["seconds"], b["usd"], prices, clock)
