"""L1 배관 문구 문맥 판독. 레이어 역할 작업과 별도로 기존 게이트웨이에 넘긴다."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..contract import CONTRACT_VERSION, AITask, Candidate, DocumentRef, Evidence, Part, RoleContext

HERE = Path(__file__).resolve().parent
PROMPT_VERSION = "l1-note-v1"
TASK_SIZE = 6
MAX_QUOTE_CHARS = 1200


def requires_confirmation(text):
    original = re.sub(r"\s+", "", text)
    direction = re.search(r"바닥|슬라브|입상|\d+층|옥상|옥탑|벽체", original)
    mixed = re.search(r"보(?:[,/·]|및|와|과)슬라브|슬라브(?:[,/·]|및|와|과)보", original)
    return bool(re.search(r"코[아어]|타공", original) and not direction or
                mixed and not re.search(r"바닥|입상|\d+층", original) or
                "철거" in original and "재사용" in original or
                "재사용" in original and not re.search(r"배관|드레인|배수|실내기|실외기|전선|제어|통신|커버|가대|기초", original))


class PipeNoteModule:
    role = "L1"
    contract_version = CONTRACT_VERSION
    prompt_version = PROMPT_VERSION
    document_roles = ("DRAWING",)
    allow_empty = False

    def __init__(self, notes=()):
        self.notes = list(notes)
        self.system_prompt = (HERE / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8-sig")
        self.schema = json.loads((HERE / "schemas" / f"{PROMPT_VERSION}.json").read_text(encoding="utf-8-sig"))

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        conditions = [n["text"] for n in self.notes if n["globalCondition"] and len(n["text"]) <= MAX_QUOTE_CHARS]
        pending = [n for n in self.notes if n["kind"] == "UNKNOWN" and n["status"] == "HELD" and len(n["text"]) <= MAX_QUOTE_CHARS]
        tasks, batches, batch = [], [], {}
        quote_chars = 0
        # 원문 전체를 응답해야 해서 길이가 긴 문구는 적은 수로 묶는다.
        for note in pending:
            size = len(note["text"])
            if batch and (len(batch) == TASK_SIZE or quote_chars + size > MAX_QUOTE_CHARS):
                batches.append(batch)
                batch, quote_chars = {}, 0
            batch[note["id"]] = note
            quote_chars += size
        if batch:
            batches.append(batch)
        for batch in batches:
            source = Evidence(kind="CAD", document_id=doc.id, location={"handle": None, "layer": "*"})
            data = {"constructionConditions": list(dict.fromkeys(conditions))[:8],
                    "notes": [{k: n.get(k) for k in ("id", "text", "point", "layer", "floor", "sheet", "medium", "nearby")}
                              for n in batch.values()]}
            tasks.append(AITask(role="L1", target_key=f"pipe-notes#{len(tasks)+1}",
                                parts=[Part(kind="text", text=json.dumps(data, ensure_ascii=False))],
                                source=source, affects_output=True, private={"notes": batch}))
        return tasks

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        out = []
        for item in response["notes"]:
            note = task.private["notes"].get(item["id"])
            if note is None:
                continue
            evidence = Evidence(kind="CAD", document_id=task.source.document_id,
                                location={"handle": note["handle"], "layer": note["layer"], "point": note["point"]},
                                quote=note["text"])
            hold = None if item["quote"] == note["text"] else "AI_NO_EVIDENCE"
            valid_kinds = self.schema["properties"]["notes"]["items"]["properties"]["kind"]["enum"]
            if item["kind"] not in valid_kinds or item["kind"] == "UNKNOWN":
                hold = hold or "AI_OUT_OF_DOMAIN"
            if item["kind"] == "FLOOR_TRANSFER" and requires_confirmation(note["text"]):
                hold = hold or "AI_NO_EVIDENCE"
            out.append(Candidate(value={"id": note["id"], "kind": item["kind"]}, raw=item, evidence=[evidence], hold_code=hold))
        return out

    def pair_key(self, candidate: Candidate) -> str:
        return candidate.value["id"]


MODULE = PipeNoteModule()


def apply_results(notes, results):
    by_id = {r.pair_key: r for r in results if r.pair_key is not None}
    exhausted = any(r.hold_code == "AI_BUDGET" for r in results)
    for note in notes:
        if note["kind"] != "UNKNOWN" or note["status"] != "HELD":
            continue
        result = by_id.get(note["id"])
        if not result or result.hold_code or result.agreed is not True or len(result.candidates) != 2:
            note["reason"] = ((note.get("reason") or "") + " 두 모델의 문구 판독을 확인해야 합니다.").strip()
            note["holdCode"] = (result.hold_code if result else None) or ("AI_BUDGET" if exhausted else "AI_NO_RESPONSE")
            continue
        if requires_confirmation(note["text"]):
            note.update(reason="원문에서 방향이나 하나의 공사 조건을 확정할 수 없습니다.", holdCode="AI_NO_EVIDENCE")
            continue
        kind = next(iter(result.candidates.values())).value["kind"]
        note.update(kind=kind, source="AI", reason=None)
        if kind == "UNRELATED":
            note.update(status="IGNORED", reason="냉매 배관 접속에 반영하지 않는 문구입니다.")
        elif kind in ("EXISTING_CONNECTION", "FUTURE_END"):
            note.update(status="HELD", reason="설치 평면의 냉매 배관 끝을 확인해야 합니다.")
        else:
            note["status"] = "CLASSIFIED"
