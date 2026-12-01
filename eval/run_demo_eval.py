"""시연 시험 자료 정확도 평가. 개발 계획 v0.9: 실제 호출 정확도 목표 100%. 정답은 eval/data/demo/answers.json (로컬 전용).

  python -X utf8 eval/run_demo_eval.py --role L2 --primary gt              # 자체 점검: 100%여야 정상
  python -X utf8 eval/run_demo_eval.py --role L3 --primary fake-wrong      # 틀림을 잡는지
  python -X utf8 eval/run_demo_eval.py --role L2 --primary gpt-6-luna      # 실제 (동의 후, 키는 환경 변수)
  python -X utf8 eval/run_demo_eval.py --role L3 --primary claude-haiku-5-5

시연(P0)은 교차 확인을 끄고 단일 모델이다 (AI 설계 7장 7번, L2 = Luna, L3 = Haiku). L3 프롬프트는 l3-v7.
실제 호출 함수는 그 역할 것만 필요할 때 불러온다.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import demo as D  # noqa: E402
from worker.roles.contract import RoleInputError, RoleLimits  # noqa: E402
from worker.roles.testing import FakeContext, run_document  # noqa: E402

PRICE = {"gpt-6-luna": (0.10, 0.50), "claude-haiku-5-5": (0.10, 0.50)}   # AI 설계 2장, 100만 토큰당 USD
NEED_KEY = {"gpt-": "OPENAI_API_KEY", "claude-": "ANTHROPIC_API_KEY"}


def role_module(role: str):
    if role == "L2":
        from worker.roles.l2_boq.module import MODULE
    else:
        from worker.roles.l3_spec.module import MODULE   # 시연 표준 키 (l3-v7)
    return MODULE


def real_caller(role: str, model: str, module):
    """(호출 함수, 호출 기록 목록, 끊김과 해석 실패 호출의 원래 응답 목록)."""
    if role == "L2":
        from l2_eval import boq_callers as C
        call = C.openai_caller(module=module) if model.startswith("gpt-") else C.anthropic_caller(module=module)
    else:
        from l3_eval import callers as C
        call = C.openai_caller(module=module) if model.startswith("gpt-") else C.anthropic_caller(module=module)
    return call, C.CALL_LOG, C.FAILED_RAW


def run(args, ans: dict | None = None) -> tuple[Path, dict]:
    missing = [k for p, k in NEED_KEY.items() if args.primary.startswith(p) and not os.environ.get(k)]
    if missing:
        raise SystemExit(f"환경 변수 없음: {', '.join(missing)} (키는 코드, 저장소에 넣지 않고 실행 시 주입)")
    if not (args.primary in ("gt", "fake-wrong") or args.primary.startswith(tuple(NEED_KEY))):
        raise SystemExit(f"알 수 없는 모델: {args.primary}")
    ans = ans or D.load(getattr(args, "answers", None) or D.ANSWERS)
    module = role_module(args.role)
    run_dir = args.out / f"demo_{args.role}_{datetime.now():%Y%m%d-%H%M%S}_{re.sub(r'[^A-Za-z0-9.-]', '_', args.primary)}"
    lines = [f"# 시연 시험 자료 평가 ({ans['id']}) — {args.role} {module.prompt_version}, {args.primary} 단독", "",
             "| 문서 | 정답 | 맞음 | 틀린 PENDING | 놓침 | 정답에 없는 PENDING | 정답에 없는 보류 | 정확도 | 작업 | 호출 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    summary = {}
    log: list = []
    failed_raw: list = []
    for d in D.documents(ans, args.role):
        if not d["path"].exists():
            raise SystemExit(f"시험 파일 없음: {d['path']}")
        if args.primary == "gt":
            call = D.gt_caller(d["response"])
        elif args.primary == "fake-wrong":
            call = D.fake_wrong_caller(d["response"])
        else:
            call, log, failed_raw = real_caller(args.role, args.primary, module)
        ctx = FakeContext(paths={d["doc"].id: d["path"]}, role_limits=RoleLimits(max_tokens=4096, timeout_s=40))
        n0 = len(log)
        try:
            tasks, results = run_document(module, ctx, d["doc"], call, args.primary)
        except RoleInputError as e:
            lines.append(f"| {d['file']} | 읽기 실패 {e.code} | | | | | | | | |")
            continue
        sc = D.score(module, tasks, results, d["response"], args.primary)
        if args.role == "L2":
            from worker.roles.l2_boq.module import equipment_count
            vals = [r.candidates[args.primary].value for r in results
                    if r.status == "PENDING" and args.primary in r.candidates]
            sc["equipment_count"] = equipment_count(vals)
        summary[d["file"]] = sc
        c = sc["counter"]
        lines.append(f"| {d['file']} | {sc['total']} | {c['맞음']} | {c['틀린 PENDING']} | {c['놓침']} | "
                     f"{c['정답에 없는 PENDING']} | {c['정답에 없는 보류']} | {sc['accuracy']:.0%} | {len(tasks)} | {len(log) - n0} |")
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / f"{Path(d['file']).stem}.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(sc["rows"][0]) if sc["rows"] else ["pair_key"])
            w.writeheader()
            w.writerows(sc["rows"])
    if args.role == "L2":
        for name, sc in summary.items():
            want = ans["L2"]["expect"]["equipment_count"]
            lines += ["", f"- {name}: 장비 대수(ITEM∧EQUIPMENT PENDING 합) {sc['equipment_count']:g} (정답 {want}, 도면 66)"]
    if any(x["model"] in PRICE for x in log):
        lines += ["", "## 실제 호출", "| 모델 | 호출 | 실패 | 입력 토큰 | 출력 토큰 | 추정 비용(USD) |", "|---|---|---|---|---|---|"]
        for m in sorted({x["model"] for x in log if x["model"] in PRICE}):
            xs = [x for x in log if x["model"] == m]
            i, o = sum(x["in_tok"] for x in xs), sum(x["out_tok"] for x in xs)
            pi, po = PRICE[m]
            lines.append(f"| {m} | {len(xs)} | {sum(1 for x in xs if x['error'])} | {i} | {o} | {(i * pi + o * po) / 1e6:.4f} |")
    held = [(name, r) for name, sc in summary.items() for r in sc["rows"] if r["보류"]]
    if held:
        lines += ["", "## 보류 (걸린 검사와 모델 응답은 문서별 csv의 `검사`, `응답 원문` 열)", "| 문서 | pair_key | 판정 | 보류 | 검사 |",
                  "|---|---|---|---|---|"] + [f"| {n} | {r['pair_key']} | {r['판정']} | {r['보류']} | {r['검사']} |" for n, r in held]
    run_dir.mkdir(parents=True, exist_ok=True)
    if failed_raw:   # 끊김, JSON 해석 실패 호출은 후보가 없어 csv에 안 남으므로 원래 응답을 따로 둔다
        (run_dir / "failed_raw.json").write_text(json.dumps(failed_raw, ensure_ascii=False, indent=2), encoding="utf-8")
        lines += ["", f"실패 호출 {len(failed_raw)}건의 원래 응답: `failed_raw.json`"]
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n결과 폴더: {run_dir}")
    return run_dir, summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--role", required=True, choices=["L2", "L3"])
    ap.add_argument("--primary", required=True, help="gt, fake-wrong, gpt-6-luna, claude-haiku-5-5")
    ap.add_argument("--answers", type=Path, default=D.ANSWERS)
    ap.add_argument("--out", type=Path, default=HERE / "results")
    run(ap.parse_args())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
