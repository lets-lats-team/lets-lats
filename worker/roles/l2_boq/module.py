"""L2 내역서 항목 연결 역할 모듈 (AI 설계 v0.8 6.2, 11.4 계약 1.2 L2 행, 시연 P0).

입력        .xlsx만 (그 밖은 UNSUPPORTED_FORMAT). 시트마다 머리글 후보 행(비어 있지 않은 앞 5행)과
            본문 행 묶음(요청당 50행). 셀은 A1 주소와 보이는 글자로 보낸다. 머리글 후보는 묶음마다 다시 보여 준다.
응답        BOQ_MAP 하나: columns(item, spec, unit, qty 열 문자, 없으면 "") + rows(row, class, kind).
            모델은 열 대응과 행 분류만 낸다. 수량 숫자는 코드가 qty 열의 원본 셀에서 읽는다.
postprocess 후보 = 열 대응 1개 + 분류한 행마다 1개. 검사는 checks.py (G2 머리글 원문, G3 필수 열, kind, 수량 숫자).
            열 대응이 보류되면 그 묶음의 행 후보도 같은 코드로 보류한다 (값을 읽을 열을 믿을 수 없음).
            행 근거 셀은 ITEM이면 수량 열 원본 셀(수량 칸이 비면 품명 열 셀), SECTION이나 SUBTOTAL이면 품명 열 셀과 그 원문.
            근거 주소는 늘 올바른 A1 모양이다 (열 문자나 행 번호가 잘못되면 A열과 첫 머리글 행으로 대신).
            item과 spec은 normalize_text로, unit은 normalize_unit으로 정규화해 저장한다.
prepare     일위대가, 단가대비, 원가계산, 집계표 시트와 실별 부하 계산표는 작업을 만들지 않고 건너뛴다.
            E1 시트 결정(ctx.sheet_decisions)이 SKIP,HOLD면 건너뛰고 READ면 읽는다. 결정이 없으면 checks.sheet_shape대로
            알려진 부하표 모양만 건너뛴다.
            시스템 프롬프트 + 사용자 글이 max_prompt_tokens를 넘으면 행 묶음을 줄인다 (머리글 + 1행도 넘으면 PARSE_FAILED).
pair_key    열 대응 '<시트>|COLUMNS', 행 '<시트>|ROW|<행>'. 한 응답에 같은 행이 두 번 나오면 엔진이 둘 다 보류한다.
S5-R, S5-C   같은 시트의 묶음들이 서로 다른 열 대응을 내면 그 시트 전체를 AI_UNREADABLE (columns_conflict),
            장비 대수는 ITEM ∧ EQUIPMENT 행의 수량 합 (equipment_count). 이 두 함수는 S5가 부르는 순수 함수다.
"""
from __future__ import annotations

import json
from pathlib import Path

from typing import Any

from openpyxl.utils.cell import column_index_from_string

from ..contract import (CONTRACT_VERSION, AITask, Candidate, DocumentRef, Evidence, Part, RoleContext, RoleInputError,
                        XLSX_MAX_COLUMN, XLSX_MAX_ROW, normalize_text, normalize_unit)
from . import checks
from .sheets import read_xlsx

HERE = Path(__file__).resolve().parent
PROMPT_VERSION = "l2-v5"
HEADER_ROWS = 5            # 계약 1.2: 머리글 후보 행 최대 5행
ROWS_PER_TASK = 50         # 계약 1.2: 요청당 50행
HAS_NOTE = "note" in getattr(Candidate, "model_fields", {})   # 설계서 Candidate에는 note가 없다 (정식 계약 호환)


def _line(row: int, cells: dict[str, str]) -> str:
    return f"[{row}행] " + " | ".join(f"{c}{row}: {t}" for c, t in cells.items())


def _text(sheet: str, k: int | str, total: int | str, header: list[str], body: list[str]) -> str:
    return (f"시트 '{sheet}' (묶음 {k}/{total})\n\n머리글 후보 행:\n" + "\n".join(header)
            + "\n\n분류할 행:\n" + "\n".join(body))


def _safe_cell(col: Any, row: Any, fallback_row: int = 1) -> str:
    """근거용 A1 주소. 시트 범위 밖의 열과 행은 'A'와 fallback_row로 대신한다."""
    c = "A"
    if isinstance(col, str) and checks.is_col_letter(col) and column_index_from_string(col) <= XLSX_MAX_COLUMN:
        c = col
    ok = isinstance(row, int) and not isinstance(row, bool) and 1 <= row <= XLSX_MAX_ROW
    fb = fallback_row if isinstance(fallback_row, int) and 1 <= fallback_row <= XLSX_MAX_ROW else 1
    return f"{c}{row if ok else fb}"


class L2BoqModule:
    role = "L2"
    contract_version = CONTRACT_VERSION
    prompt_version = PROMPT_VERSION
    document_roles = ("BOQ",)
    allow_empty = False         # 묶음마다 열 대응은 있어야 한다. 후보 0건이면 엔진이 AI_UNREADABLE

    def __init__(self):
        self.system_prompt = (HERE / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
        self.schema = json.loads((HERE / "schemas" / f"{PROMPT_VERSION}.json").read_text(encoding="utf-8"))

    # ---------- prepare ----------

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        ext = doc.extension.lower().lstrip(".")
        if ext != "xlsx":
            raise RoleInputError("UNSUPPORTED_FORMAT", doc.id, f"내역서는 .xlsx만 (받은 확장자 {doc.extension})")
        try:
            sheets = read_xlsx(ctx.document_path(doc.id))
        except Exception as e:  # noqa: BLE001 — openpyxl, zip 예외는 종류가 다양하다
            raise RoleInputError("PARSE_FAILED", doc.id, f"{type(e).__name__}: {str(e)[:200]}") from e
        lim = ctx.limits()
        system = ctx.count_tokens(self.system_prompt)
        decisions = ctx.sheet_decisions(doc.id)
        tasks = []
        for sh in sheets:
            if not sh.name.strip():
                raise RoleInputError("PARSE_FAILED", doc.id, f"{sh.index + 1}번째 시트 이름이 비어 있음")
            if checks.non_qty_sheet(sh.name):
                continue
            rows = sh.nonempty_rows()
            if not rows:
                continue
            header = rows[:HEADER_ROWS]
            decision = decisions.get(sh.index)
            # E1 결정이 없는 시트는 모양으로 정한다 (알려진 부하표 모양은 건너뜀,애매한 시트는 읽음). E1이 보류한 시트는 읽지 않는다
            if decision in ("SKIP", "HOLD") or decision is None and checks.sheet_shape(sh.rows, header) == "LOAD_KNOWN":
                continue
            head_lines = [_line(r, sh.rows[r]) for r in header]
            chunks = self._chunks(ctx, doc, sh.name, head_lines, rows, sh.rows, system, lim.max_prompt_tokens)
            for k, body in enumerate(chunks):
                text = _text(sh.name, k + 1, len(chunks), head_lines, [_line(r, sh.rows[r]) for r in body])
                cells = {f"{c}{r}": t for r in sorted(set(header) | set(body)) for c, t in sh.rows[r].items()}
                raw = {a: v for a, v in sh.raw.items() if int("".join(ch for ch in a if ch.isdigit())) in body}
                tasks.append(AITask(
                    role="L2", target_key=f"boq:{doc.id}:{sh.index}:{k}", parts=[Part(kind="text", text=text)],
                    source=Evidence(kind="XLSX", document_id=doc.id, location={"sheet": sh.name, "cell": f"A{body[0]}"}),
                    affects_output=True,
                    private={"sheet": sh.name, "sheet_index": sh.index, "chunk": k, "header_rows": header,
                             "rows": body, "cells": cells, "raw": raw}))
        if not tasks:
            raise RoleInputError("EMPTY", doc.id, "수량 시트가 없음 (글자가 있는 시트가 없거나 모두 단가, 집계표, 부하 계산표 시트)")
        return tasks

    @staticmethod
    def _chunks(ctx: RoleContext, doc: DocumentRef, sheet: str, head_lines: list[str], rows: list[int],
                cells: dict[int, dict[str, str]], system: int, max_prompt: int) -> list[list[int]]:
        """본문 행 묶음. 기본 ROWS_PER_TASK행, 시스템 프롬프트 + 사용자 글이 max_prompt_tokens를 넘으면 묶음을 줄인다.
        머리글 후보 행과 본문 1행만으로도 넘으면 PARSE_FAILED. 묶음 번호 자리는 넉넉한 자릿수로 센다."""
        def fits(body: list[int]) -> bool:
            text = _text(sheet, 9999, 9999, head_lines, [_line(r, cells[r]) for r in body])
            return system + ctx.count_tokens(text) <= max_prompt
        chunks: list[list[int]] = []
        cur: list[int] = []
        for r in rows:
            if cur and (len(cur) >= ROWS_PER_TASK or not fits(cur + [r])):
                chunks.append(cur)
                cur = []
            if not cur and not fits([r]):
                raise RoleInputError("PARSE_FAILED", doc.id,
                                     f"시트 '{sheet}' {r}행: 머리글 후보 행과 본문 1행만으로 max_prompt_tokens({max_prompt})를 넘음")
            cur.append(r)
        if cur:
            chunks.append(cur)
        return chunks

    # ---------- postprocess ----------

    def _cand(self, value, raw, ev, code, note) -> Candidate:
        extra = {"note": note} if HAS_NOTE else {}
        return Candidate(value=value, raw=raw, evidence=[ev], hold_code=code, **extra)

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        p = task.private
        sheet, cells, header = p["sheet"], p["cells"], p["header_rows"]
        doc_id = task.source.document_id
        cols = checks.norm_columns(response.get("columns") or {})
        code, note, hr = checks.check_columns(cols, cells, header)
        two = checks.find_header_row(cols, cells, header)[1] if hr is not None else False
        head_cell = _safe_cell(cols["item"], hr if hr is not None else header[0], header[0])
        col_ev = Evidence(kind="XLSX", document_id=doc_id, location={"sheet": sheet, "cell": head_cell},
                          quote=checks.header_text(cells, hr, cols["item"], header, two) or None)
        out = [self._cand({"type": "COLUMNS", "sheet": sheet, **cols}, dict(response.get("columns") or {}),
                          col_ev, code, note)]
        sent = set(p["rows"])
        for r in response.get("rows") or []:
            row, cls = r.get("row"), r.get("class")
            kind = checks.norm_kind(cls, r.get("kind"))
            get = lambda role: cells.get(f"{cols[role]}{row}", "") if cols[role] else ""  # noqa: E731
            qty_cell = f"{cols['qty']}{row}" if cols["qty"] else f"A{row}"
            item_cell = f"{cols['item'] or 'A'}{row}"
            qty = checks.parse_qty(p["raw"].get(qty_cell), cells.get(qty_cell, "")) if cls == "ITEM" else None
            # 저장 값은 정규화 (계약 1.2: Candidate.value에는 정규화 값). 원래 셀 글자는 근거 quote에 남는다
            value = {"type": "ROW", "sheet": sheet, "row": row, "class": cls, "kind": kind,
                     "item": normalize_text(get("item")), "spec": normalize_text(get("spec")),
                     "unit": normalize_unit(get("unit")), "qty": qty}
            rc, rn = code, (f"열 대응 보류: {note}" if code else "")
            if rc is None:
                if row not in sent:
                    rc, rn = "AI_NO_EVIDENCE", f"{row}행은 이 묶음이 보낸 행이 아님"
                elif cls not in checks.ROW_CLASSES:
                    rc, rn = "AI_OUT_OF_DOMAIN", f"class '{cls}'가 {', '.join(checks.ROW_CLASSES)} 밖"
                elif cls == "ITEM" and kind not in checks.ROW_KINDS:
                    rc, rn = "AI_OUT_OF_DOMAIN", ("ITEM 행에 kind가 없음" if kind is None
                                                  else f"kind '{kind}'가 {', '.join(checks.ROW_KINDS)} 밖")
                elif cls == "ITEM" and not value["item"]:
                    rc, rn = "AI_OUT_OF_DOMAIN", f"품명 칸 {cols['item']}{row}이 비어 있음"
                elif cls == "ITEM" and kind == "EQUIPMENT" and qty is None:
                    rc, rn = "AI_OUT_OF_DOMAIN", f"장비 수량 칸 {qty_cell}이 숫자가 아님 ('{cells.get(qty_cell, '')}')"
                elif cls == "ITEM" and kind == "EQUIPMENT" and qty < 0:
                    rc, rn = "AI_OUT_OF_DOMAIN", f"장비 수량 {qty_cell}이 음수 ({qty:g}) — 장비 대수에 더할 수 없음"
            # 근거 셀: ITEM은 수량 열 원본 셀(설계서). 수량 칸이 비었거나 SECTION, SUBTOTAL이면 품명 열 셀과 그 원문
            use_qty = cls == "ITEM" and bool(cells.get(qty_cell))
            ev_col, ev_cell = (cols["qty"], qty_cell) if use_qty else (cols["item"], item_cell)
            safe = _safe_cell(ev_col, row, header[0])
            ev = Evidence(kind="XLSX", document_id=doc_id, location={"sheet": sheet, "cell": safe},
                          quote=(cells.get(ev_cell) if safe == ev_cell else None) or None)
            out.append(self._cand(value, dict(r), ev, rc, rn))
        return out

    # ---------- pair_key ----------

    def pair_key(self, candidate: Candidate) -> str:
        v = candidate.value
        return f"{v['sheet']}|COLUMNS" if v["type"] == "COLUMNS" else f"{v['sheet']}|ROW|{v['row']}"


# ---------- S5-R, S5-C가 부르는 순수 함수 (계약 1.2 L2 행 '코드가 하는 일') ----------

def columns_conflict(column_values: list[dict]) -> bool:
    """같은 시트 묶음들의 열 대응 value 목록. 서로 다르면 True → S5-R이 그 시트 전체를 AI_UNREADABLE로 보류."""
    seen = {tuple(v.get(k, "") for k in checks.COLUMN_ROLES) for v in column_values}
    return len(seen) > 1


def equipment_count(row_values: list[dict]) -> float:
    """장비 대수: class ITEM ∧ kind EQUIPMENT 행의 수량 합. SECTION, SUBTOTAL은 더하지 않는다.
    PENDING 행만 넘겨야 한다 (HELD 값은 대조에 쓰지 않음)."""
    return sum(v["qty"] or 0 for v in row_values
               if v.get("type") == "ROW" and v.get("class") == "ITEM" and v.get("kind") == "EQUIPMENT")


MODULE = L2BoqModule()
