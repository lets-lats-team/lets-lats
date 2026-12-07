"""시연 시험 자료 정확도 평가. 개발 계획 v0.9: 실제 호출 정확도 목표 100%. 정답은 eval/data/demo/answers.json (로컬 전용).

  python -X utf8 eval/run_demo_eval.py --role L2 --primary gt              # 자체 점검: 100%여야 정상
  python -X utf8 eval/run_demo_eval.py --role L3 --primary fake-wrong      # 틀림을 잡는지
  python -X utf8 eval/run_demo_eval.py --role L2 --primary gpt-6-luna      # 실제 (동의 후, 키는 환경 변수)
  python -X utf8 eval/run_demo_eval.py --role L3 --primary claude-haiku-5-5 --repeat 3   # 흔들림: 같은 입력 3회
  python -X utf8 eval/run_demo_eval.py --role L2 --primary gpt-6-luna --via-gateway     # 워커 게이트웨이로 호출

지표는 AI 설계 14.2: 틀린 PENDING, 숫자 칸 정확도, 반복 편차(--repeat), 호출 시간 p50/p95, 비용.
기계가 읽는 요약은 결과 폴더의 summary.json (개선 기록 표를 채울 때 쓴다).

시연(P0)은 교차 확인을 끄고 단일 모델이다 (AI 설계 7장 7번, L2 = Luna, L3 = Haiku). L3 프롬프트는 l3-v7.
실제 호출 함수는 그 역할 것만 필요할 때 불러온다.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import demo as D  # noqa: E402
from worker.gateway import harness  # noqa: E402
from worker.gateway.routing import ADAPTERS, CONFIG, Routing  # noqa: E402
from worker.gateway.run import _over_budget  # noqa: E402
from worker.roles.contract import RoleInputError, RoleLimits  # noqa: E402
from worker.roles.testing import FakeContext, run_document  # noqa: E402

PRICE = {"gpt-6-luna": (0.10, 0.50), "claude-haiku-5-5": (0.10, 0.50)}   # AI 설계 2장, 100만 토큰당 USD
NEED_KEY = {"gpt-": "OPENAI_API_KEY", "claude-": "ANTHROPIC_API_KEY"}
P95_LIMIT = {"L2": 20, "L3": 40}       # 초. AI 설계 14.3 합격선 제안 (호출 시간 p95)
SPREAD_LIMIT = 2.0                     # %p. AI 설계 14.3 합격선 제안 (반복 편차)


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


def gateway_routing(role: str, model: str) -> Routing:
    config = deepcopy(json.loads(CONFIG.read_text(encoding="utf-8")))
    primary = next((name for name, p in config["providers"].items() if p["model"] == model), None)
    if primary is None:
        raise SystemExit(f"게이트웨이 설정에 없는 모델: {model}")
    config["roles"].setdefault(role, {"primary": primary, "verifier": None, "timeout_s": 40, "max_tokens": 4096})
    if config["roles"][role]["primary"] != primary:      # 설정 파일의 배정과 다른 모델을 재면 결과 이름이 실제 모델과 어긋난다
        raise SystemExit(f"{role}은 설정 파일에서 {config['roles'][role]['primary']}에 배정되어 있음: {model}로 잴 수 없음")
    return Routing(config)


def percentile(xs: list[float], p: float) -> float:
    """가장 가까운 순위 방식 (표본이 적어도 실제 관측값 하나를 고른다)."""
    xs = sorted(xs)
    return xs[max(0, math.ceil(p * len(xs)) - 1)]


def repeat_stats(runs: list[dict]) -> dict:
    """회차별 {문서: 채점} → 회차별 합계, 반복 편차(정확도 최대-최소, %p), 회차마다 판정이나 값이 달라진 줄."""
    per = []
    for summary in runs:
        t = sum(sc["total"] for sc in summary.values())
        ok = sum(sc["counter"]["맞음"] for sc in summary.values())
        nt = sum(sc["numeric_total"] for sc in summary.values())
        per.append({"correct": ok, "total": t, "accuracy": ok / t if t else 0.0,
                    "wrong_pending": sum(sc["wrong_pending"] for sc in summary.values()),
                    "numeric_ok": sum(sc["numeric_ok"] for sc in summary.values()), "numeric_total": nt,
                    "numeric_wrong_pending": sum(sc["numeric_wrong_pending"] for sc in summary.values())})
    seen: dict[tuple, list] = {}
    for i, summary in enumerate(runs):
        for name, sc in summary.items():
            for r in sc["rows"]:
                seen.setdefault((name, r["pair_key"]), [None] * len(runs))[i] = (r["판정"], r["모델"])
    flips = [{"문서": n, "pair_key": k, "회차별": [v and f"{v[0]} {v[1]}".strip() for v in vs]}
             for (n, k), vs in sorted(seen.items()) if len(set(vs)) > 1]
    accs = [x["accuracy"] for x in per]
    return {"runs": per, "spread_pp": (max(accs) - min(accs)) * 100 if accs else 0.0, "flips": flips}


def run(args, ans: dict | None = None) -> tuple[Path, dict]:
    via_gateway = getattr(args, "via_gateway", False)
    via = "gateway" if via_gateway else "eval"
    model = args.primary
    if via_gateway and model not in PRICE:
        raise SystemExit("--via-gateway는 실제 모델(gpt-6-luna, claude-haiku-5-5)만 지원합니다")
    missing = [k for p, k in NEED_KEY.items() if args.primary.startswith(p) and not os.environ.get(k)]
    if missing:
        raise SystemExit(f"환경 변수 없음: {', '.join(missing)} (키는 코드, 저장소에 넣지 않고 실행 시 주입)")
    if not (args.primary in ("gt", "fake-wrong") or args.primary.startswith(tuple(NEED_KEY))):
        raise SystemExit(f"알 수 없는 모델: {args.primary}")
    ans = ans or D.load(getattr(args, "answers", None) or D.ANSWERS)
    module = role_module(args.role)
    run_dir = args.out / f"demo_{args.role}_{datetime.now():%Y%m%d-%H%M%S}_{re.sub(r'[^A-Za-z0-9.-]', '_', args.primary)}{'_gateway' if via_gateway else ''}"
    lines = ["",
             "| 문서 | 정답 | 맞음 | 틀린 PENDING | 놓침 | 정답에 없는 PENDING | 정답에 없는 보류 | 정확도 | 작업 | 호출 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    repeat = max(1, getattr(args, "repeat", 1) or 1)
    runs: list[dict] = []
    log: list = []
    failed_raw: list = []
    for i in range(1, repeat + 1):
        summary = {}
        tag = f" #{i}" if repeat > 1 else ""
        for d in D.documents(ans, args.role):
            if not d["path"].exists():
                raise SystemExit(f"시험 파일 없음: {d['path']}")
            if via_gateway:
                routing = gateway_routing(args.role, args.primary)
                _, key = ADAPTERS[routing.primary(args.role)]
                if not os.environ.get(key):
                    raise SystemExit(f"환경 변수 없음: {key} (키는 코드, 저장소에 넣지 않고 실행 시 주입)")
                budget = routing.budget()
                provider = budget.wrap(routing.provider(args.role))
                model = provider.name
            elif args.primary == "gt":
                call = D.gt_caller(d["response"])
            elif args.primary == "fake-wrong":
                call = D.fake_wrong_caller(d["response"])
            else:
                call, log, failed_raw = real_caller(args.role, args.primary, module)
            limits = routing.limits(args.role) if via_gateway else RoleLimits(max_tokens=4096, timeout_s=40)
            ctx = FakeContext(paths={d["doc"].id: d["path"]}, role_limits=limits)
            n0 = len(log)
            try:
                if via_gateway:
                    tasks = module.prepare(ctx, d["doc"])
                    results = []
                    for task in tasks:
                        if budget.exhausted():
                            results.append(_over_budget(module, task))
                            continue
                        task_results = harness.run_task(module, task, provider)
                        if provider.blocked:
                            task_results = [_over_budget(module, task).model_copy(update={"calls": task_results[0].calls[:-1]})]
                        results.extend(task_results)
                    # shortcut: budget.log는 호출 오류를 구분하지 않아 CSV의 AI_NO_RESPONSE 줄에서 확인한다.
                    log.extend({"model": m, "sec": ms / 1000, "in_tok": ti, "out_tok": to, "error": ""}
                               for m, ms, ti, to in budget.log)
                else:
                    tasks, results = run_document(module, ctx, d["doc"], call, model)
            except RoleInputError as e:
                lines.append(f"| {d['file']}{tag} | 읽기 실패 {e.code} | | | | | | | | |")
                continue
            sc = D.score(module, tasks, results, d["response"], model)
            if args.role == "L2":
                from worker.roles.l2_boq.module import equipment_count
                vals = [r.candidates[model].value for r in results
                        if r.status == "PENDING" and model in r.candidates]
                sc["equipment_count"] = equipment_count(vals)
            summary[d["file"]] = sc
            c = sc["counter"]
            lines.append(f"| {d['file']}{tag} | {sc['total']} | {c['맞음']} | {c['틀린 PENDING']} | {c['놓침']} | "
                         f"{c['정답에 없는 PENDING']} | {c['정답에 없는 보류']} | {sc['accuracy']:.0%} | {len(tasks)} | {len(log) - n0} |")
            run_dir.mkdir(parents=True, exist_ok=True)
            with open(run_dir / f"{Path(d['file']).stem}{f'_r{i}' if repeat > 1 else ''}.csv", "w",
                      encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(sc["rows"][0]) if sc["rows"] else ["pair_key"])
                w.writeheader()
                w.writerows(sc["rows"])
        runs.append(summary)
    if args.role == "L2":
        want = ans["L2"]["expect"]["equipment_count"]
        for i, summary in enumerate(runs, 1):
            for name, sc in summary.items():
                lines += ["", f"- {name}{f' #{i}' if repeat > 1 else ''}: 장비 대수(ITEM∧EQUIPMENT PENDING 합) "
                              f"{sc['equipment_count']:g} (정답 {want}, 도면 66)"]
    st = repeat_stats(runs)
    lines += ["", "## 지표 (AI 설계 14.2, 합격선은 14.3 제안: 틀린 숫자 0건, 숫자 칸 95% 이상)",
              "| 회차 | 맞음 / 정답 | 정확도 | 틀린 PENDING | 숫자 칸 맞음 | 틀린 숫자 PENDING |", "|---|---|---|---|---|---|"]
    lines += [f"| {i} | {x['correct']} / {x['total']} | {x['accuracy']:.0%} | {x['wrong_pending']} | "
              f"{x['numeric_ok']} / {x['numeric_total']} | {x['numeric_wrong_pending']} |" for i, x in enumerate(st["runs"], 1)]
    if repeat > 1:
        lines += ["", f"- 반복 편차 {st['spread_pp']:.1f}%p (합격선 {SPREAD_LIMIT:g}%p 이하), 회차마다 달라진 줄 {len(st['flips'])}"]
        if st["flips"]:
            lines += ["", "| 문서 | pair_key | 회차별 판정과 모델 값 |", "|---|---|---|"]
            lines += [f"| {x['문서']} | {x['pair_key']} | {' / '.join(str(v) for v in x['회차별'])} |" for x in st["flips"]]
    calls = {}
    for m in sorted({x["model"] for x in log if x["model"] in PRICE}):
        xs = [x for x in log if x["model"] == m]
        i, o = sum(x["in_tok"] for x in xs), sum(x["out_tok"] for x in xs)
        pi, po = PRICE[m]
        secs = [x["sec"] for x in xs]
        calls[m] = {"calls": len(xs), "errors": sum(1 for x in xs if x["error"]), "in_tok": i, "out_tok": o,
                    "usd": round((i * pi + o * po) / 1e6, 6), "p50_s": percentile(secs, 0.5), "p95_s": percentile(secs, 0.95)}
    if calls:
        lines += ["", f"## 실제 호출 ({repeat}회 합계. 호출 시간 p95 합격선 {P95_LIMIT[args.role]}초 이하)",
                  "| 모델 | 호출 | 실패 | 입력 토큰 | 출력 토큰 | 추정 비용(USD) | p50 초 | p95 초 |", "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {m} | {c['calls']} | {c['errors']} | {c['in_tok']} | {c['out_tok']} | {c['usd']:.4f} | "
                  f"{c['p50_s']:g} | {c['p95_s']:g} |" for m, c in calls.items()]
    summary = runs[0]   # 반환값은 1회차 문서별 채점 (기존 호출부와 시험). 회차 전체는 summary.json
    held = [(name + (f" #{i}" if repeat > 1 else ""), r) for i, sm in enumerate(runs, 1)
            for name, sc in sm.items() for r in sc["rows"] if r["보류"]]
    if held:
        lines += ["", "## 보류 (걸린 검사와 모델 응답은 문서별 csv의 `검사`, `응답 원문` 열)", "| 문서 | pair_key | 판정 | 보류 | 검사 |",
                  "|---|---|---|---|---|"] + [f"| {n} | {r['pair_key']} | {r['판정']} | {r['보류']} | {r['검사']} |" for n, r in held]
    run_dir.mkdir(parents=True, exist_ok=True)
    if failed_raw:   # 끊김, JSON 해석 실패 호출은 후보가 없어 csv에 안 남으므로 원래 응답을 따로 둔다
        (run_dir / "failed_raw.json").write_text(json.dumps(failed_raw, ensure_ascii=False, indent=2), encoding="utf-8")
        lines += ["", f"실패 호출 {len(failed_raw)}건의 원래 응답: `failed_raw.json`"]
    (run_dir / "summary.json").write_text(json.dumps(
        {"answers": ans["id"], "role": args.role, "prompt_version": module.prompt_version, "model": model,
         "repeat": repeat, **st, "calls": calls, "via": via}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines.insert(0, f"# 시연 시험 자료 평가 ({ans['id']}) — {args.role} {module.prompt_version}, {model} 단독 ({via})")
    (run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n결과 폴더: {run_dir}")
    return run_dir, summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--role", required=True, choices=["L2", "L3"])
    ap.add_argument("--primary", required=True, help="gt, fake-wrong, gpt-6-luna, claude-haiku-5-5")
    ap.add_argument("--via-gateway", action="store_true", help="워커 게이트웨이로 실제 모델 호출")
    ap.add_argument("--answers", type=Path, default=D.ANSWERS)
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument("--repeat", type=int, default=1, help="같은 입력을 몇 번 돌릴지 (반복 편차, 기본 1)")
    run(ap.parse_args())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
