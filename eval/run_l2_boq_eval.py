"""L2 계약 1.2 (BOQ_MAP, worker/roles/l2_boq) 평가 실행기.

  python -X utf8 eval/run_l2_boq_eval.py --primary gt              # 자체 점검: 열 대응, 행 분류, 수량 전부 맞아야 정상
  python -X utf8 eval/run_l2_boq_eval.py --primary fake-wrong      # 틀림을 보류로 잡는지
  python -X utf8 eval/run_l2_boq_eval.py --primary gpt-6-luna      # 실제 (동의 후, 키는 환경 변수 OPENAI_API_KEY)

시연(P0)은 교차 확인을 끈다 (AI 설계 7장 7번) → --verifier 없이 단일 모델.
정답은 11-24 3단계 정답을 계약 1.2 모양으로 바꿔 쓴다 (l2_eval/boq_map.py). kind는 정답에 없어 분포만 보고한다.
예전 3단계 평가는 run_l2_eval.py (worker/steps/s5_docs/l2).
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from l2_eval import answers as A  # noqa: E402
from l2_eval import boq_map as B  # noqa: E402
from l2_eval.boq_callers import CALL_LOG, anthropic_caller, openai_caller  # noqa: E402
from worker.roles.contract import DocumentRef, RoleInputError, RoleLimits  # noqa: E402
from worker.roles.l2_boq.module import MODULE  # noqa: E402
from worker.roles.testing import FakeContext, run_document  # noqa: E402

PRICE = {"gpt-6-luna": (0.10, 0.50), "claude-haiku-5-5": (0.10, 0.50)}   # AI 설계 2장, 100만 토큰당 USD
KEYS = ["열 대응 맞음", "열 대응 틀린 PENDING", "행 맞음", "행 틀린 PENDING", "행 놓침", "정답에 없는 행 PENDING",
        "수량 원본=정답", "수량 다름"]


def caller(model: str, sa):
    if model == "gt":
        return B.gt_caller(sa)
    if model == "fake-wrong":
        return B.fake_wrong_caller(sa)
    if model.startswith("gpt-"):
        return openai_caller(module=MODULE)
    if model.startswith("claude-"):
        return anthropic_caller(module=MODULE)
    raise SystemExit(f"알 수 없는 모델: {model}")


def run(args, answers=None) -> Path:
    need = {"gpt-": "OPENAI_API_KEY", "claude-": "ANTHROPIC_API_KEY"}
    missing = [k for p, k in need.items() if args.primary.startswith(p) and not os.environ.get(k)]
    if missing:
        raise SystemExit(f"환경 변수 없음: {', '.join(missing)} (키는 코드, 저장소에 넣지 않고 실행 시 주입)")
    ans = answers if answers is not None else A.load(args.answers)
    run_dir = args.out / f"l2boq_{datetime.now():%Y%m%d-%H%M%S}_{re.sub(r'[^A-Za-z0-9.-]', '_', args.primary)}"
    lines = [f"# L2 평가 (계약 1.2 BOQ_MAP) — {args.primary} 단독", "",
             f"- 프롬프트 {MODULE.prompt_version}, 정답 `{Path(args.answers).name}` (11-24 정답을 계약 1.2로 변환, kind는 채점 안 함)", "",
             "| 세트 | 정답 묶음/행 | " + " | ".join(KEYS) + " | 보류 | 수량 시트 아님 제외 | 작업 | 호출 |",
             "|---|---|" + "---|" * (len(KEYS) + 4)]
    notes = []
    for sid in [s.strip() for s in args.sets.split(",") if s.strip()]:
        if sid not in ans:
            lines.append(f"| {sid} | 정답 없음 |" + " |" * (len(KEYS) + 4))
            continue
        sa = ans[sid]
        doc = DocumentRef(id=uuid5(NAMESPACE_URL, f"l2-eval/{sid}"), role="BOQ", file_name=sa.path.name,
                          extension=sa.path.suffix.lstrip("."), revision_label=None)
        ctx = FakeContext(paths={doc.id: sa.path}, role_limits=RoleLimits(max_tokens=4096, timeout_s=40))
        n0 = len(CALL_LOG)
        try:
            tasks, results = run_document(MODULE, ctx, doc, caller(args.primary, sa), args.primary)
        except RoleInputError as e:
            lines.append(f"| {sid} | 읽기 실패 {e.code} |" + " |" * (len(KEYS) + 4))
            continue
        sc = B.score(sa, tasks, results, args.primary)
        c = sc["counter"]
        held = sum(n for k, n in c.items() if k.startswith(("열 대응 보류", "행 보류")))
        lines.append(f"| {sid} | {c['정답 열 대응 묶음']}/{c['정답 행']} | " + " | ".join(str(c[k]) for k in KEYS)
                     + f" | {held} | {c['수량 시트 아님: 제외']} | {len(tasks)} | {len(CALL_LOG) - n0} |")
        if c["수량 시트 아님: PENDING (위험)"]:
            notes.append(f"- {sid}: 수량 시트가 아닌 시트의 열 대응이 PENDING {c['수량 시트 아님: PENDING (위험)']}건")
        if sc["conflicts"]:
            notes.append(f"- {sid}: 묶음끼리 열 대응이 다른 시트 {sc['conflicts']} → S5-R이 시트 전체 AI_UNREADABLE")
        kinds = {k: n for k, n in c.items() if k.startswith("kind ")}
        notes.append(f"- {sid}: PENDING 품목 kind 분포 {kinds}, 장비 대수(ITEM∧EQUIPMENT) {sc['equipment']}")
        run_dir.mkdir(parents=True, exist_ok=True)
        with open(run_dir / f"{sid}_L2_BOQ_MAP.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(sc["rows"][0]) if sc["rows"] else ["시트"])
            w.writeheader()
            w.writerows(sc["rows"])
    lines += ["", "## 메모", *notes]
    calls = CALL_LOG
    if any(x["model"] in PRICE for x in calls):
        lines += ["", "## 실제 호출", "| 모델 | 호출 | 실패 | 입력 토큰 | 출력 토큰 | 추정 비용(USD) |", "|---|---|---|---|---|---|"]
        for m in sorted({x["model"] for x in calls if x["model"] in PRICE}):
            xs = [x for x in calls if x["model"] == m]
            i, o = sum(x["in_tok"] for x in xs), sum(x["out_tok"] for x in xs)
            pi, po = PRICE[m]
            lines.append(f"| {m} | {len(xs)} | {sum(1 for x in xs if x['error'])} | {i} | {o} | {(i * pi + o * po) / 1e6:.4f} |")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n결과 폴더: {run_dir}")
    return run_dir


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--primary", required=True, help="gt, fake-wrong, gpt-6-luna, claude-haiku-5-5")
    ap.add_argument("--sets", default="S24,S25,S26")
    ap.add_argument("--answers", type=Path, default=A.DEFAULT_ANSWERS)
    ap.add_argument("--out", type=Path, default=HERE / "results")
    run(ap.parse_args())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
