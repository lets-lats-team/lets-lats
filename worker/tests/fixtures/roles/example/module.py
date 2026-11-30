"""시험용 예시 역할 모듈. 운영 roles/ 밖에 있어 실제 역할로 등록되지 않는다.

글자 문서 하나를 작업 하나로 보내고 응답의 조건마다 후보를 만든다. 인용문이 원문에 없으면 AI_NO_EVIDENCE(G2),
capacity_kw 값이 숫자가 아니면 AI_OUT_OF_DOMAIN(G3)이다.
"""
from worker.roles.contract import (HOLD_PRIORITY, L3_ATTRIBUTES, AITask, Candidate, DocumentRef, Evidence, Part,
                                   RoleContext, RoleInputError, normalize_text, parse_number, quote_in_source)

SCHEMA = {
    "type": "object",
    "properties": {
        "unreadable": {"type": "boolean"},
        "rules": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "attribute": {"type": "string", "enum": list(L3_ATTRIBUTES)},
                "value": {"type": "string"},
                "quote": {"type": "string"},
            },
            "required": ["attribute", "value", "quote"],
            "additionalProperties": False,
        }},
    },
    "required": ["unreadable", "rules"],
    "additionalProperties": False,
}


class ExampleModule:
    role = "L3"
    contract_version = "1.2"
    prompt_version = "example-v1"
    system_prompt = "문서에서 조건을 찾아 JSON으로 답한다."
    schema = SCHEMA
    document_roles = ("SPEC",)
    allow_empty = True

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        text = ctx.document_path(doc.id).read_text(encoding="utf-8")
        if not text.strip():
            raise RoleInputError("EMPTY", doc.id, "글자가 없다")
        source = Evidence(kind="PDF", document_id=doc.id, location={"page": 1, "clause_no": "1"})
        return [AITask(role="L3", target_key=f"spec:{doc.id}:0", parts=[Part(kind="text", text=text)],
                       source=source, affects_output=True, private={"text": text})]

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        if response["unreadable"]:
            return [Candidate(value={}, raw=response, evidence=[task.source], hold_code="AI_UNREADABLE")]
        out = []
        for rule in response["rules"]:
            evidence = task.source.model_copy(update={"quote": rule["quote"]})
            value = normalize_text(rule["value"])
            holds = []
            if not quote_in_source(rule["quote"], task.private["text"]):
                holds.append("AI_NO_EVIDENCE")
            if rule["attribute"] == "capacity_kw":
                number = parse_number(value)
                if number is None:
                    holds.append("AI_OUT_OF_DOMAIN")
                else:
                    value = number
            hold = min(holds, key=HOLD_PRIORITY.index) if holds else None
            out.append(Candidate(value={"attribute": rule["attribute"], "value": value},
                                 raw=rule, evidence=[evidence], hold_code=hold))
        return out

    def pair_key(self, candidate: Candidate) -> str:
        return candidate.value.get("attribute", "")


MODULE = ExampleModule()
