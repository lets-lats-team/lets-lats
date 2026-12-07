"""L4 실내기 형식 정규화 역할 모듈 (AI 설계 v2 6.3).

입력        도면 장비일람표의 형식 글자와 카탈로그의 제품 형식 이름 목록. 부르는 쪽이 생성자로 넘긴다.
            코드가 형식을 정한 글자는 넘기지 않는다.
응답        UNIT_TYPE 하나: 글자마다 번호(no)와 목록의 형식 이름이나 UNKNOWN(type).
            type은 스키마 enum으로 막지 않는다. 목록 밖 이름 하나가 응답 전체의 형식 오류(G1)가 되면 다른 글자의 후보까지 잃는다.
postprocess 입력에 없는 번호는 버린다. 목록 밖 이름은 AI_OUT_OF_DOMAIN(G3).
pair_key    형식 글자. 두 모델이 고른 이름이 다르면 엔진이 AI_DISAGREE로 보류한다(G5).
"""
from __future__ import annotations

import json
from pathlib import Path

from ..contract import CONTRACT_VERSION, AITask, Candidate, DocumentRef, Evidence, Part, RoleContext, normalize_text

HERE = Path(__file__).resolve().parent
PROMPT_VERSION = "l4-v1"
UNKNOWN = "UNKNOWN"
TEXT_CHARS = 100            # 형식 칸 글자 하나의 최대 길이. 넘으면 형식이 아니라 설명글이라 보내지 않는다
MAX_TEXTS = 40              # 작업 하나에 넣는 글자 수


class L4TypeModule:
    role = "L4"
    contract_version = CONTRACT_VERSION
    prompt_version = PROMPT_VERSION
    document_roles = ("DRAWING",)
    allow_empty = True          # 보낼 글자가 없으면 결과 없음

    def __init__(self, texts=(), types=()):
        cleaned = (normalize_text(t) for t in texts)
        self.texts = list(dict.fromkeys(t for t in cleaned if 0 < len(t) <= TEXT_CHARS))
        self.types = tuple(dict.fromkeys(normalize_text(t) for t in types))
        self.system_prompt = (HERE / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
        self.schema = json.loads((HERE / "schemas" / f"{PROMPT_VERSION}.json").read_text(encoding="utf-8"))

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        if not self.types:                             # 카탈로그가 없으면 고를 이름이 없다
            return []
        head = json.dumps({"types": self.types}, ensure_ascii=False)
        source = Evidence(kind="CAD", document_id=doc.id, location={"handle": None, "layer": "*"})
        tasks = []
        for start in range(0, len(self.texts), MAX_TEXTS):
            texts = dict(enumerate(self.texts[start:start + MAX_TEXTS], 1))
            lines = [json.dumps({"no": no, "text": t}, ensure_ascii=False) for no, t in texts.items()]
            tasks.append(AITask(role="L4", target_key=f"types#{len(tasks) + 1}",
                                parts=[Part(kind="text", text="\n".join([head, *lines]))],
                                source=source, affects_output=True, private={"texts": texts}))
        return tasks

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        out = []
        for item in response["units"]:
            text = task.private["texts"].get(item["no"])
            if text is None:
                continue
            name = normalize_text(item["type"])
            hold = None if name == UNKNOWN or name in self.types else "AI_OUT_OF_DOMAIN"
            out.append(Candidate(value={"text": text, "type": name}, raw=item, evidence=[task.source], hold_code=hold))
        return out

    def pair_key(self, candidate: Candidate) -> str:
        return candidate.value["text"]


MODULE = L4TypeModule()
