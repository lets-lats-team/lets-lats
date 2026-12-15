"""E1 시트 종류 판단 모듈 (설계 밖 제안: 내역서 부하 계산표 판정과 AI 판단). L2 패키지 안이라 checks를 그대로 쓴다.

prepare     BOQ .xlsx에서 부하 신호는 있는데 알려진 부하표 모양이 아닌 시트(checks.sheet_shape AMBIGUOUS)만 4개씩 묶는다.
            시트마다 비어 있지 않은 앞 8행(머리글 후보 5행과 그 아래 3행)을 칸 글자 40자,한 행 40칸까지 보낸다.
            시트 4개 x 8행 x 40칸 x 40자 안팎이라 max_prompt_tokens를 넘지 않는다. 평범한 내역서는 작업이 없다.
postprocess 보낸 시트마다 후보 하나. 아래 검사 순서대로 처음 걸린 보류 코드를 단다.
            답에 그 시트가 없음 AI_NO_RESPONSE,UNSURE AI_UNREADABLE,근거가 6칸 넘음,근거 칸이 보낸 칸이 아니거나 글자가 그 칸에 없음 AI_NO_EVIDENCE,
            LOAD_CALC 근거에 면적 칸과 부하 칸이 없음 AI_NO_EVIDENCE,BOQ 근거에 품목,단위,규격,수량 머리글 칸이 없음 AI_NO_EVIDENCE.
            통과하면 LOAD_CALC는 SKIP,BOQ는 READ. 같은 시트를 두 번 답하면 첫 답만 쓰고 보내지 않은 시트의 답은 버린다.
decide      작업과 결과를 시트별 결정으로 바꾼다. 엔진(doc_pipeline)이 부르는 순수 함수다.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from ..contract import CONTRACT_VERSION, AIResult, AITask, Candidate, DocumentRef, Evidence, Part, RoleContext, normalize_text
from . import checks
from .module import HEADER_ROWS, _line
from .sheets import read_xlsx

HERE = Path(__file__).resolve().parent
PROMPT_VERSION = "e1-sheet-v1"
SHEETS_PER_TASK = 4        # 시트 하나의 답이 약 100토큰이라 E1 max_tokens 512 안에 든다
MAX_CALLS = 3              # 분석 전체의 E1 호출 상한,G1 재요청 포함 (AI 설계 6.4). doc_pipeline이 센다
SENT_ROWS = HEADER_ROWS + 3
CELL_CHARS = 40
ROW_CELLS = 40
MAX_EVIDENCE = 6           # 스키마로 못 거는 근거 칸 상한 (프롬프트 규칙 2)
DECISION = {"LOAD_CALC": "SKIP", "BOQ": "READ"}


def _squash(text: str) -> str:
    return "".join(normalize_text(text).split())


def _judge(answer: dict | None, cells: dict[str, str]) -> tuple[str | None, list[str]]:
    """(보류 코드,근거 칸 목록). 통과하면 보류 코드가 None이다."""
    if answer is None:
        return "AI_NO_RESPONSE", []
    if answer.get("kind") not in DECISION:
        return "AI_UNREADABLE", []
    evidence = answer.get("evidence") or []
    if len(evidence) > MAX_EVIDENCE:
        return "AI_NO_EVIDENCE", []
    used = []
    for e in evidence:
        cell, text = e.get("cell"), _squash(e.get("text") or "")
        if cell not in cells or len(text) < 2 or text not in _squash(cells[cell]):
            return "AI_NO_EVIDENCE", []
        used.append(cell)
    texts = [_squash(cells[c]) for c in used]
    if answer["kind"] == "LOAD_CALC":
        ok = set(checks.LOAD_SIGNAL) <= checks.load_hits(texts, checks.LOAD_SIGNAL)
    else:
        # 단위 칸은 '단위','단위(대)'만 ('단위부하'는 부하표 칸). 규격 칸도 내역표 머리글이다
        ok = any(t.startswith(checks.ITEM_HEADERS) or checks._TABLE_HEADER.fullmatch(t) or checks.is_qty_header(t) for t in texts)
    return (None, used) if ok else ("AI_NO_EVIDENCE", [])


def _a1(doc_id, sheet: str) -> Evidence:
    return Evidence(kind="XLSX", document_id=doc_id, location={"sheet": sheet, "cell": "A1"})


class SheetKindModule:
    role = "E1"
    contract_version = CONTRACT_VERSION
    prompt_version = PROMPT_VERSION
    document_roles = ("BOQ",)
    allow_empty = False

    def __init__(self):
        self.system_prompt = (HERE / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
        self.schema = json.loads((HERE / "schemas" / f"{PROMPT_VERSION}.json").read_text(encoding="utf-8"))

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        if doc.extension.lower().lstrip(".") != "xlsx":
            return []        # L2가 UNSUPPORTED_FORMAT으로 알린다
        sheets = []
        for sh in read_xlsx(ctx.document_path(doc.id)):
            rows = sh.nonempty_rows()
            if not rows or not sh.name.strip() or checks.non_qty_sheet(sh.name):
                continue
            if checks.sheet_shape(sh.rows, rows[:HEADER_ROWS]) != "AMBIGUOUS":
                continue
            sent = {r: {c: t[:CELL_CHARS] for c, t in list(sh.rows[r].items())[:ROW_CELLS]} for r in rows[:SENT_ROWS]}
            sheets.append({"sheet": sh.name, "sheet_index": sh.index, "rows": sent})
        tasks = []
        for k in range(0, len(sheets), SHEETS_PER_TASK):
            group = sheets[k:k + SHEETS_PER_TASK]
            text = "\n\n".join(f"시트 {i}/{len(group)} '{s['sheet']}'\n" + "\n".join(_line(r, c) for r, c in s["rows"].items())
                               for i, s in enumerate(group, 1))
            tasks.append(AITask(role="E1", target_key=f"sheetkind:{doc.id}:{k // SHEETS_PER_TASK}",
                                parts=[Part(kind="text", text=text)], source=_a1(doc.id, group[0]["sheet"]),
                                affects_output=True, private={"document_id": str(doc.id), "sheets": group}))
        return tasks

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        doc_id = task.source.document_id
        answers: dict[str, dict] = {}
        exact: dict[str, dict] = {}
        for a in response.get("sheets") or []:
            answers.setdefault(normalize_text(a.get("sheet") or ""), a)
            exact.setdefault(a.get("sheet") or "", a)
        names = Counter(normalize_text(s["sheet"]) for s in task.private["sheets"])
        out = []
        for s in task.private["sheets"]:
            key = normalize_text(s["sheet"])      # 정규화하면 같아지는 보낸 시트끼리는 정확한 이름으로만 맞춘다
            a = exact.get(s["sheet"]) if names[key] > 1 else answers.get(key)
            cells = {f"{c}{r}": t for r, row in s["rows"].items() for c, t in row.items()}
            code, used = _judge(a, cells)
            evidence = [_a1(doc_id, s["sheet"])] + [
                Evidence(kind="XLSX", document_id=doc_id, location={"sheet": s["sheet"], "cell": c}, quote=cells[c]) for c in used]
            value = {"type": "SHEET_KIND", "sheet": s["sheet"], "kind": a.get("kind") if a else None,
                     "decision": "HOLD" if code else DECISION[a["kind"]]}
            out.append(Candidate(value=value, raw=dict(a or {}), evidence=evidence, hold_code=code))
        return out

    def pair_key(self, candidate: Candidate) -> str:
        return f"sheetkind:{candidate.value['sheet']}"


def decide(tasks: list[AITask], results: list[AIResult]) -> dict[int, dict]:
    """시트 순번 → {sheet,decision(SKIP,READ,HOLD),hold_code,evidence}. 작업 전체가 무응답이거나 예산에 막힌 결과
    (pair_key 없음)는 그 작업의 시트 모두에 쓴다."""
    keys = {t.target_key for t in tasks}
    whole = next((r.hold_code for r in results if r.target_key not in keys), None)    # 첫 작업 전에 예산이 끝남
    out = {}
    for t in tasks:
        got = [r for r in results if r.target_key == t.target_key]
        named = {r.pair_key: r for r in got if r.pair_key}
        failed = next((r.hold_code for r in got if r.pair_key is None), None)
        for s in t.private["sheets"]:
            r = named.get(f"sheetkind:{s['sheet']}")
            cand = next(iter(r.candidates.values()), None) if r else None
            code = r.hold_code if r else failed or whole or "AI_NO_RESPONSE"
            out[s["sheet_index"]] = {"sheet": s["sheet"], "decision": "HOLD" if code else cand.value["decision"],
                                     "hold_code": code,
                                     "evidence": cand.evidence if cand else [_a1(t.source.document_id, s["sheet"])]}
    return out


MODULE = SheetKindModule()
