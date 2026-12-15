"""역할 모듈 시험 도구. 가짜 RoleContext와 call(task, model) 함수로 실행 틀을 돌리는 run_task, run_document."""
from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import UUID, uuid4

from worker.gateway import harness
from worker.roles.contract import LAYER_TEXT_SAMPLES_MAX, RoleLimits


def _check_layers(layers: list[dict]) -> list[dict]:
    """L1 레이어 요약은 계약 형태(name, entityCounts, textSamples 최대 10개)만 받는다."""
    for i, layer in enumerate(layers):
        missing = {"name", "entityCounts", "textSamples"} - set(layer)
        if missing:
            raise ValueError(f"layers[{i}]에 {sorted(missing)} 키가 없다")
        if not isinstance(layer["entityCounts"], dict) or not isinstance(layer["textSamples"], list):
            raise ValueError(f"layers[{i}]의 entityCounts는 객체, textSamples는 목록이어야 한다")
        if not isinstance(layer["name"], str) or not all(isinstance(t, str) for t in layer["textSamples"]):
            raise ValueError(f"layers[{i}]의 name과 textSamples는 문자열이어야 한다")
        if not all(isinstance(k, str) and type(v) is int and v >= 0 for k, v in layer["entityCounts"].items()):
            raise ValueError(f"layers[{i}]의 entityCounts는 개체 종류별 0 이상 정수여야 한다")
        if len(layer["textSamples"]) > LAYER_TEXT_SAMPLES_MAX:
            raise ValueError(f"layers[{i}]의 textSamples는 {LAYER_TEXT_SAMPLES_MAX}개까지다")
    return layers


class FakeContext:
    def __init__(self, paths: dict[UUID, Path] | None = None, role_limits: RoleLimits | None = None,
                 layers: list[dict] | None = None, decisions: dict[UUID, dict[int, str]] | None = None):
        self.analysis_id = uuid4()
        self.decisions = decisions or {}
        self.paths = paths or {}
        self.role_limits = role_limits or RoleLimits()
        self.layers = _check_layers(layers or [])
        self.images: dict[str, bytes] = {}

    def document_path(self, document_id: UUID) -> Path:
        return self.paths[document_id]

    def limits(self) -> RoleLimits:
        return self.role_limits

    def count_tokens(self, text: str) -> int:
        # shortcut: 글자 1개를 토큰 1개로 넉넉히 센다(역할 시험이 이 전제로 한도를 잡는다). 실제 토큰 수는 게이트웨이(M2A)가 공급사 기준으로 센다
        return len(text)

    def put_image(self, png: bytes, name: str) -> str:
        key = f"analysis/{self.analysis_id}/crops/{hashlib.sha256(png).hexdigest()[:16]}-{name}"
        self.images[key] = png
        return key

    def layer_summary(self) -> list[dict]:
        return self.layers

    def sheet_decisions(self, document_id: UUID) -> dict[int, str]:
        return self.decisions.get(document_id, {})


class _CallProvider:
    """역할 시험의 call(task, model) 함수를 실행 틀의 공급자 모양으로 감싼다."""

    def __init__(self, call, task, model: str):
        self.call, self.task, self.name = call, task, model

    def complete(self, system_prompt: str, schema: dict, parts: list) -> dict:
        return self.call(self.task, self.name)


def run_task(module, task, call, primary: str, verifier: str | None = None):
    """call(task, model)이 돌려준 응답으로 작업 하나를 실행 틀에 돌린다. verifier를 주면 교차 확인(G5)까지 한다."""
    return harness.run_task(module, task, _CallProvider(call, task, primary),
                            _CallProvider(call, task, verifier) if verifier else None)


def run_document(module, ctx, doc, call, primary: str, verifier: str | None = None):
    """문서 하나를 돌려 (작업 목록, 결과 목록)을 돌려준다. 평가 도구가 작업과 결과를 함께 채점한다."""
    tasks = module.prepare(ctx, doc)
    return tasks, [r for t in tasks for r in run_task(module, t, call, primary, verifier)]
