"""L2 계약 1.2 (BOQ_MAP) 평가: 정답 변환, 가짜 호출, 채점.

정답 엑셀(L2_열대응·L2_행분류)은 11-24 3단계 기준이라 계약 1.2 모양으로 바꿔 쓴다.
  열 역할  품명→item · 규격→spec · 단위→unit · 수량→qty (나머지 역할은 columns에 없음)
  행 분류  공종 제목→SECTION · 품목→ITEM · 소계·합계→SUBTOTAL · 빈 행·기타→rows에 없어야 함
  kind     정답에 없다 (EQUIPMENT·PIPE·OTHER). 채점하지 않고 분포와 장비 대수만 보고한다
           → 12/5 시험 내역서 정답에서 kind까지 채점한다
"""
from __future__ import annotations

import random
from collections import Counter, defaultdict

from worker.roles.l2_boq import checks
from worker.roles.l2_boq.module import columns_conflict, equipment_count

ROLE = {"품명": "item", "규격": "spec", "단위": "unit", "수량": "qty"}
CLS = {"공종 제목": "SECTION", "품목": "ITEM", "소계": "SUBTOTAL", "합계": "SUBTOTAL"}


def answer_columns(sa, sheet: str) -> dict[str, str]:
    cols = {k: "" for k in checks.COLUMN_ROLES}
    for (s, c), v in sa.columns.items():
        if s == sheet and v["role"] in ROLE:
            cols[ROLE[v["role"]]] = c
    return cols


def answer_rows(sa, sheet: str) -> dict[int, dict]:
    """행 → {"class", "qty"(float|None)} (계약 1.2 세 분류만)."""
    out = {}
    for (s, r), v in sa.rows.items():
        if s == sheet and v["cls"] in CLS:
            q = str(v["qty"]).replace(",", "").strip()
            try:
                qty = float(q) if q else None
            except ValueError:
                qty = None
            out[r] = {"class": CLS[v["cls"]], "qty": qty}
    return out


def gt_caller(sa):
    """정답을 BOQ_MAP 응답으로. kind는 정답에 없어 ITEM은 OTHER로 둔다."""
    def call(task, model):
        sh = task.private["sheet"]
        rows = [{"row": r, "class": a["class"], "kind": "OTHER" if a["class"] == "ITEM" else checks.NO_KIND}
                for r, a in sorted(answer_rows(sa, sh).items()) if r in task.private["rows"]]
        return {"task": "BOQ_MAP", "columns": answer_columns(sa, sh), "rows": rows}
    return call


def fake_wrong_caller(sa, seed: int = 7):
    """gt를 일부러 틀리게: 수량 열 바꿈, 분류 바꿈, 행 빠뜨림, 없는 행 추가."""
    base = gt_caller(sa)
    rnd = random.Random(seed)

    def call(task, model):
        r = base(task, model)
        if rnd.random() < 0.3 and r["columns"]["qty"]:
            r["columns"]["qty"] = "ZZ"                                    # 머리글 없는 열 (S25는 Z열까지 숨은 머리글 있음)
        rows = []
        for x in r["rows"]:
            p = rnd.random()
            if p < 0.1:
                continue                                                  # 빠뜨림
            if p < 0.25:
                x = {**x, "class": "SUBTOTAL" if x["class"] == "ITEM" else "ITEM", "kind": "OTHER"}
            rows.append(x)
        rows.append({"row": 99999, "class": "ITEM", "kind": "OTHER"})       # 보내지 않은 행
        r["rows"] = rows
        return r
    return call


def score(sa, tasks, results, primary: str) -> dict:
    c = Counter()
    by_sheet_cols = defaultdict(list)
    pending_rows = defaultdict(list)
    out_rows = []
    seen_rows = set()
    for res in results:
        cand = res.candidates.get(primary)
        if cand is None:
            continue
        v = cand.value
        sh = v["sheet"]
        if v["type"] == "COLUMNS":
            want = answer_columns(sa, sh)
            qty_sheet = sa.sheets.get(sh, {}).get("yn") == "Y"
            if not qty_sheet:
                c["수량 시트 아님: 보류" if res.status == "HELD" else "수량 시트 아님: PENDING (위험)"] += 1
                continue
            by_sheet_cols[sh].append(v)
            if res.status == "HELD":
                c[f"열 대응 보류:{res.hold_code}"] += 1
            elif all(v[k] == want[k] for k in checks.COLUMN_ROLES):
                c["열 대응 맞음"] += 1
            else:
                c["열 대응 틀린 PENDING"] += 1
            continue
        if sa.sheets.get(sh, {}).get("yn") != "Y":
            continue
        ans = answer_rows(sa, sh).get(v["row"])
        seen_rows.add((sh, v["row"]))
        if res.status == "PENDING":
            pending_rows[sh].append(v)
        if ans is None:
            j = "정답에 없는 행" + (" PENDING" if res.status == "PENDING" else " 보류")
        elif res.status == "HELD":
            j = f"행 보류:{res.hold_code}"
        elif v["class"] == ans["class"]:
            j = "행 맞음"
            if v["class"] == "ITEM" and ans["qty"] is not None:
                c["수량 원본=정답" if v["qty"] is not None and abs(v["qty"] - ans["qty"]) < 1e-9 else "수량 다름"] += 1
        else:
            j = "행 틀린 PENDING"
        c[j] += 1
        if v["class"] == "ITEM" and res.status == "PENDING":
            c[f"kind {v['kind']}"] += 1
        out_rows.append({"시트": sh, "행": v["row"], "판정": j, "상태": res.status, "hold_code": res.hold_code or "",
                         "class": v["class"], "kind": v["kind"] or "", "품명": v["item"], "규격": v["spec"],
                         "단위": v["unit"], "수량": "" if v["qty"] is None else v["qty"],
                         "정답 class": ans["class"] if ans else "", "정답 수량": "" if not ans or ans["qty"] is None else ans["qty"]})
    for sh, info in sa.sheets.items():
        if info.get("yn") != "Y":
            continue
        for r in answer_rows(sa, sh):
            if (sh, r) not in seen_rows:
                c["행 놓침"] += 1
    sent_sheets = {t.private["sheet"] for t in tasks}
    c["수량 시트 아님: 제외"] = sum(1 for sh, i in sa.sheets.items() if i.get("yn") != "Y" and sh not in sent_sheets)
    c["정답 열 대응 묶음"] = sum(1 for t in tasks if sa.sheets.get(t.private["sheet"], {}).get("yn") == "Y")
    c["정답 행"] = sum(len(answer_rows(sa, sh)) for sh, i in sa.sheets.items() if i.get("yn") == "Y")
    conflicts = [sh for sh, vs in by_sheet_cols.items() if columns_conflict(vs)]
    equip = {sh: equipment_count(vs) for sh, vs in pending_rows.items()}
    return {"counter": c, "rows": out_rows, "conflicts": conflicts, "equipment": equip}
