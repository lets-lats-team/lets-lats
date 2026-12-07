"""다른 건물 내역서(원본 그대로)로 L2 장비 행을 재는 실행기.

  python -X utf8 eval/run_boq_other_eval.py --primary gt                       # 자체 점검: 정답만 돌려주면 모두 맞아야 정상
  python -X utf8 eval/run_boq_other_eval.py --primary gpt-6-luna --via-gateway # 실제 호출 (키는 환경 변수)

정답 eval/data/demo/other_boq.json (로컬 전용). 행 전체가 아니라 장비 행(ITEM, EQUIPMENT)과 수량, 장비 시트 열 대응만 채점한다.
지표: 장비 행 맞음/정답, 놓침(보류 코드 포함), 정답에 없는 장비 행(철거, 받침대 등을 장비로 셈), 장비 대수 합, 열 대응.
모델명은 L2가 쓰지 않고 코드가 규격 칸 원문을 옮기므로 장비 행마다 규격 칸을 그대로 보여 준다 (지어내기 확인용).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import demo as D  # noqa: E402
from run_demo_eval import ADAPTERS, PRICE, _over_budget, gateway_routing, harness, percentile  # noqa: E402
from worker.roles.contract import DocumentRef, RoleInputError, RoleLimits  # noqa: E402
from worker.roles.l2_boq.module import MODULE, equipment_count  # noqa: E402
from worker.roles.testing import FakeContext, run_document  # noqa: E402

ANSWERS = HERE / "data" / "demo" / "other_boq.json"


def gt_response(task, f: dict) -> dict:
    """정답에서 이 묶음의 응답을 만든다: 장비 시트면 열 대응과 묶음 안 장비 행, 아니면 빈 응답."""
    sheet, sent = task.private["sheet"], set(task.private["rows"])
    cols = f["columns"].get(sheet, {"item": "", "spec": "", "unit": "", "qty": ""})
    rows = [{"row": int(r), "class": "ITEM", "kind": "EQUIPMENT"}
            for r in f["equipment"].get(sheet, {}) if int(r) in sent]
    return {"task": "BOQ_MAP", "columns": cols, "rows": rows}


def score(f: dict, results, model: str) -> dict:
    got, held, cols = {}, {}, {}
    for r in results:
        c = r.candidates.get(model)
        if c is None:
            continue
        v = c.value
        if v["type"] == "COLUMNS":
            cols.setdefault(v["sheet"], set()).add((v["item"], v["spec"], v["unit"], v["qty"]) if r.status == "PENDING" else r.hold_code)
            continue
        key = (v["sheet"], str(v["row"]))
        if r.status == "PENDING" and v["class"] == "ITEM" and v["kind"] == "EQUIPMENT":
            got[key] = v
        elif r.status != "PENDING":
            held[key] = r.hold_code
    exp = {(s, row): q for s, rows in f["equipment"].items() for row, q in rows.items()}
    ok = [k for k in exp if k in got and got[k]["qty"] == exp[k]]
    missed = [(k, held.get(k, "")) for k in exp if k not in got]
    wrong_qty = [k for k in exp if k in got and got[k]["qty"] != exp[k]]
    extra = [k for k in got if k not in exp]
    col_ok = {s: cols.get(s) == {tuple(c[x] for x in ("item", "spec", "unit", "qty"))} for s, c in f["columns"].items()}
    pending_vals = [v for v in got.values()]
    return {"total": len(exp), "ok": len(ok), "missed": missed, "wrong_qty": wrong_qty, "extra": extra,
            "count": equipment_count(pending_vals), "want": f["equipment_count"], "columns_ok": col_ok,
            "columns_got": {s: sorted(map(str, v)) for s, v in cols.items()},
            "rows": {k: got[k] for k in sorted(got, key=lambda k: (k[0], int(k[1])))}}


def run_file(f: dict, primary: str, via_gateway: bool, log: list) -> tuple[list, list, str]:
    p = D.COLLECT / f["path"]
    doc = DocumentRef(id=uuid5(NAMESPACE_URL, f"other/{f['id']}"), role="BOQ", file_name=p.name, extension="xlsx",
                      revision_label=None)
    if not via_gateway:
        by_task = {}
        call = lambda task, model: by_task.setdefault(task.target_key, gt_response(task, f))  # noqa: E731
        ctx = FakeContext(paths={doc.id: p}, role_limits=RoleLimits(max_tokens=4096, timeout_s=40))
        tasks, results = run_document(MODULE, ctx, doc, call, "gt")
        return tasks, results, "gt"
    routing = gateway_routing("L2", primary)
    _, key = ADAPTERS[routing.primary("L2")]
    if not os.environ.get(key):
        raise SystemExit(f"환경 변수 없음: {key}")
    budget = routing.budget()     # 문서마다 새 예산 (run_demo_eval과 같음)
    provider = budget.wrap(routing.provider("L2"))
    ctx = FakeContext(paths={doc.id: p}, role_limits=routing.limits("L2"))
    tasks = MODULE.prepare(ctx, doc)
    results = []
    for task in tasks:
        if budget.exhausted():
            results.append(_over_budget(MODULE, task))
            continue
        results.extend(harness.run_task(MODULE, task, provider))
    log.extend({"model": m, "sec": ms / 1000, "in_tok": ti, "out_tok": to} for m, ms, ti, to in budget.log)
    return tasks, results, provider.name


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--primary", required=True, help="gt 또는 gpt-6-luna")
    ap.add_argument("--via-gateway", action="store_true")
    ap.add_argument("--answers", type=Path, default=ANSWERS)
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument("--only", help="파일 id 하나만 (A, B, C)")
    args = ap.parse_args()
    if args.primary != "gt" and not args.via_gateway:
        raise SystemExit("실제 모델은 --via-gateway로만 잰다")
    ans = json.loads(args.answers.read_text(encoding="utf-8"))
    log: list = []
    lines = [f"# 다른 건물 내역서 L2 ({MODULE.prompt_version}, {args.primary})", "",
             "| 파일 | 장비 행 맞음/정답 | 놓침 | 수량 다름 | 정답에 없는 장비 행 | 장비 대수(정답) | 열 대응 | 묶음 |",
             "|---|---|---|---|---|---|---|---|"]
    detail, summary = [], {}
    for f in ans["files"]:
        if args.only and f["id"] != args.only:
            continue
        try:
            tasks, results, model = run_file(f, args.primary, args.via_gateway, log)
        except RoleInputError as e:
            lines.append(f"| {f['id']} | 읽기 실패 {e.code} | | | | | | |")
            continue
        s = score(f, results, model)
        summary[f["id"]] = {k: v for k, v in s.items() if k != "rows"}
        lines.append(f"| {f['id']} | {s['ok']}/{s['total']} | {len(s['missed'])} | {len(s['wrong_qty'])} | {len(s['extra'])} | "
                     f"{s['count']:g} ({s['want']}) | {'맞음' if all(s['columns_ok'].values()) else '틀림'} | {len(tasks)} |")
        detail += ["", f"## {f['id']}: {f['note']}", "", f"- 열 대응: {s['columns_got']}"]
        detail += [f"- 놓침 {k[0]}!{k[1]} 보류 {code or '없음(장비로 안 냄)'}" for k, code in s["missed"]]
        detail += [f"- 수량 다름 {k[0]}!{k[1]}" for k in s["wrong_qty"]]
        detail += [f"- 정답에 없는 장비 행 {k[0]}!{k[1]} '{s['rows'][k]['item']}' 수량 {s['rows'][k]['qty']}" for k in s["extra"]]
        detail += ["", "| 시트!행 | 품명 | 규격 칸(모델명) | 수량 |", "|---|---|---|---|"]
        detail += [f"| {k[0]}!{k[1]} | {v['item']} | {v['spec'] or '(비어 있음)'} | {v['qty']:g} |" for k, v in s["rows"].items()]
    if log:
        i, o = sum(x["in_tok"] for x in log), sum(x["out_tok"] for x in log)
        pi, po = PRICE[args.primary]
        lines += ["", f"- 호출 {len(log)}회, 입력 {i} 출력 {o} 토큰, 추정 ${(i * pi + o * po) / 1e6:.4f}, "
                      f"p95 {percentile([x['sec'] for x in log], 0.95):g}초"]
    lines += detail
    run_dir = args.out / f"other_L2_{datetime.now():%Y%m%d-%H%M%S}_{args.primary}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n결과 폴더: {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
