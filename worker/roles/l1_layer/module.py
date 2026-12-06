"""L1 레이어 역할 후보 역할 모듈 (AI 설계 v2 6.2, 11.4 계약 1.2 L1 행, 시연 P0).

입력        RoleContext.layer_summary()의 레이어마다 name, entityCounts, textSamples를 JSON 한 줄로 보낸다.
            개체가 없는 레이어(레이어 표에만 있는 것)는 보내지 않는다. 블록 이름 목록은 시연 뒤에 더한다.
응답        LAYER_ROLE 하나: 레이어마다 name, role(12종 코드), evidence(글자 예시 원문), sure(판단 확신), reason(판단 이유 한 문장).
            role은 스키마 enum으로 막지 않는다. 13번째 역할 하나가 응답 전체의 형식 오류(G1)가 되면 다른 레이어 후보까지 잃는다.
postprocess 입력에 없는 이름은 버린다. G2(근거), G3(12종, 역할에 맞는 개체)는 checks.py. 둘 다 걸리면 AI_NO_EVIDENCE(HOLD_PRIORITY).
prepare     시스템 프롬프트와 합친 크기가 max_prompt_tokens를 넘으면 레이어를 앞에서부터 나눠 작업을 여러 개 만든다.
pair_key    레이어 이름. 한 응답에 같은 이름이 두 번이면 엔진이 둘 다 보류한다.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..contract import CONTRACT_VERSION, AITask, Candidate, DocumentRef, Evidence, Part, RoleContext, normalize_text
from . import checks

HERE = Path(__file__).resolve().parent
PROMPT_VERSION = "l1-v3"
SAMPLE_CHARS = 200          # 글자 예시 하나를 보낼 때 최대 글자 수
REASON_CHARS = 80           # 판단 이유는 화면 한 줄로 보인다. 프롬프트는 40자를 요구하고 넘치면 여기서 자른다
# 응답은 레이어마다 이름, 역할, 근거, 확신, 이유를 쓰므로 출력 한도(8192토큰, 추론 포함) 안에 들도록 작업 하나에 넣는 레이어 수를 묶는다.
# shortcut: 레이어 하나의 응답을 평균 60토큰 안팎으로 어림한 값이다. 실제 호출 기록의 출력 토큰으로 다시 정한다
MAX_LAYERS = 30


class L1LayerModule:
    role = "L1"
    contract_version = CONTRACT_VERSION
    prompt_version = PROMPT_VERSION
    document_roles = ("DRAWING",)
    allow_empty = True          # 보낼 레이어가 없거나 모델이 후보를 내지 않으면 결과 없음

    def __init__(self, prompt_version: str = PROMPT_VERSION):
        # 다른 판은 측정(l1_eval --prompt)에서만 쓴다
        self.prompt_version = prompt_version
        self.system_prompt = (HERE / "prompts" / f"{prompt_version}.md").read_text(encoding="utf-8")
        self.schema = json.loads((HERE / "schemas" / f"{prompt_version}.json").read_text(encoding="utf-8"))

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        room = ctx.limits().max_prompt_tokens - ctx.count_tokens(self.system_prompt)
        chunks: list[list[tuple[dict, str]]] = []
        size = 0
        for layer in ctx.layer_summary():
            if not any(layer["entityCounts"].values()):
                continue
            # 보내는 글자 예시만 자른다. G2는 private의 원래 예시와 비교하므로 잘린 예시를 옮긴 근거도 통과한다
            sent = {"name": layer["name"], "entityCounts": layer["entityCounts"],
                    "textSamples": [s[:SAMPLE_CHARS] for s in layer["textSamples"]]}
            line = json.dumps(sent, ensure_ascii=False)
            n = ctx.count_tokens(line)
            if n > room:                               # 잘라도 한도를 넘는 레이어는 보내지 않는다(A03에서 직접 정한다)
                continue
            if not chunks or len(chunks[-1]) == MAX_LAYERS or size + 1 + n > room:   # 1은 줄바꿈
                chunks.append([])
                size = -1
            chunks[-1].append((layer, line))
            size += 1 + n
        source = Evidence(kind="CAD", document_id=doc.id, location={"handle": None, "layer": "*"})
        return [AITask(role="L1", target_key=f"layers#{i}", parts=[Part(kind="text", text="\n".join(l for _, l in c))],
                       source=source, affects_output=True, private={"layers": {layer["name"]: layer for layer, _ in c}})
                for i, c in enumerate(chunks, 1)]

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        layers = task.private["layers"]
        out = []
        for item in response["layers"]:
            layer = layers.get(item["name"])
            if layer is None:                          # 입력에 없는 이름은 저장할 레이어가 없다
                continue
            role = normalize_text(item["role"])
            hold = checks.evidence_hold(item["evidence"], layer) or checks.role_hold(role, layer)
            value = {"name": layer["name"], "role": role, "evidenceSamples": item["evidence"], "sure": item["sure"]}
            # 판단 이유는 value에 넣지 않는다. 교차 확인(G5)이 value를 비교하므로 표현만 다른 이유가 불일치가 된다. reason()으로 raw에서 읽는다
            out.append(Candidate(value=value, raw=item, evidence=[task.source], hold_code=hold))
        return out

    @staticmethod
    def reason(raw: dict) -> str | None:
        """표시용 판단 이유. 공백을 정리하고 REASON_CHARS에서 자른다. G2 근거 검사 대상이 아니다. 비었으면 None"""
        text = " ".join(str(raw.get("reason") or "").split())[:REASON_CHARS]
        return text or None

    def pair_key(self, candidate: Candidate) -> str:
        return candidate.value["name"]


MODULE = L1LayerModule()
