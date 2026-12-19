"""L1 실제 호출 1회와 정확도 (개발 계획 M2A, PR 11A 설계 5장). 저장소 밖 정답 JSON과 비교한다.

실행(저장소 루트): worker/.venv/Scripts/python.exe worker/scripts/l1_eval.py <도면.dxf> <정답.json> [--provider luna|haiku]
  [--verifier haiku] [--runs N] [--prompt 버전] [--no-attrib] [--effort off|low|medium] [--timeout 초] [--max-tokens N] [--exclude-suffix _DIA] [--out 결과.json]
- --verifier를 주면 두 모델로 확인한(G5) 결과를 채점한다. --verifier-effort를 주지 않으면 확인 모델은 생각을 끈다
- 조건 비교(L1-ACCURACY 설계 3장): --runs로 같은 조건을 여러 번 돌려 평균, 최소, 최대를 본다. 실행마다 답이 흔들린다
- --out 파일에는 회차별 정답 수와 레이어별 정답, 후보 역할, 상태만 남긴다. 근거 글자는 남기지 않는다
- 정답 JSON: {"레이어 이름": "12종 코드"}. 개체가 1개 이상인 레이어 전체(L1이 보내는 범위)
- 키는 환경 변수 OPENAI_API_KEY(luna), ANTHROPIC_API_KEY(haiku)로만 읽는다
- 외부에는 레이어 이름, 개체 수, 글자 예시와 요약한 CAD 판독 근거를 보낸다. 이 스크립트는 근거 글자를 출력하지 않는다(AI 설계 16장)
- DWG는 LibreDWG가 있는 워커 컨테이너에서 DXF로 바꿔 넘긴다
- 종료 코드: 스모크 기준(smoke_ok)을 못 넘으면 1(Haiku 스모크 실패)
"""
import argparse
import json
import sys
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # 저장소 루트에서 worker 패키지를 찾는다

from worker.cad import layer_summary, read_dxf  # noqa: E402
from worker.layer_evidence import enrich_layers  # noqa: E402
from worker.gateway.context import WorkerContext  # noqa: E402
from worker.gateway.routing import Routing  # noqa: E402
from worker.gateway.run import run_role  # noqa: E402
from worker.roles.contract import LAYER_ROLES, DocumentRef  # noqa: E402
from worker.roles.l1_layer.module import PROMPT_VERSION, L1LayerModule, diagram_copies  # noqa: E402

OUT_OF_RANGE = "(범위 밖)"
EXCLUDED = "제외(계통도 사본)"   # 모델에 보내지 않은 레이어. 화면은 해당 없음(UNKNOWN)으로 시작한다
CORE = ("REFRIGERANT_PIPE", "DRAIN_PIPE", "DEMOLITION", "LEGEND_TABLE", "UNIT_LABEL")   # 냉매배관, 드레인, 철거, 기호표, 장비


def score(answers: dict[str, str], results, log=(), primary: str | None = None, excluded: frozenset[str] | set[str] = frozenset()) -> dict:
    """맞음은 PENDING 후보의 역할이 정답과 같을 때. HELD와 후보 없음은 틀림. 핵심은 정답 역할이 CORE인 레이어.
    excluded(계통도 사본)는 UNKNOWN으로 보고 정답이 UNKNOWN일 때만 맞다"""
    got = {r.pair_key: r for r in results if r.pair_key is not None}
    seen = Counter(r.pair_key for r in results)
    rows = []
    calls = {"calls": len(log), "latencyMs": sum(x[1] for x in log), "tokensIn": sum(x[2] for x in log),
             "tokensOut": sum(x[3] for x in log)}      # 예산의 호출 기록. 후보 0건 응답의 호출도 들어 있다
    for name, answer in answers.items():
        if name in excluded:
            rows.append({"name": name, "answer": answer, "role": "UNKNOWN", "status": EXCLUDED, "sure": None,
                         "aiStatus": None, "ok": answer == "UNKNOWN"})
            continue
        r = got.get(name)
        role = sure = hold = None
        if r and r.candidates:
            _, c, hold = L1LayerModule.settle(r, primary or next(iter(r.candidates)))
            role, sure = c.value["role"], c.raw.get("sure")
        if r and (seen[name] > 1 or not r.candidates):     # 한 응답에 같은 이름이 둘이면 엔진의 보류 코드를 그대로 쓴다
            hold = r.hold_code
        if role is not None and role not in LAYER_ROLES:
            role = OUT_OF_RANGE                       # 12종 밖 값은 도면 글자일 수 있어 남기지 않는다
        status = "없음" if r is None else (hold or "PENDING")
        # 판단 이유(reason)는 도면 글자를 옮길 수 있어 남기지 않는다. sure는 l1-v3부터 있다
        # aiStatus는 A04 aiCandidate.status와 같은 뜻(SURE, UNSURE, HELD). status는 검사 결과(PENDING이나 보류 코드)
        ai_status = None if r is None else "HELD" if hold else "UNSURE" if sure is False else "SURE"
        rows.append({"name": name, "answer": answer, "role": role, "status": status, "sure": sure,
                     "aiStatus": ai_status, "ok": status == "PENDING" and role == answer})
    core = [x for x in rows if x["answer"] in CORE]
    return {**calls, "rows": rows, "total": len(rows), "correct": sum(x["ok"] for x in rows),
            "core": len(core), "coreCorrect": sum(x["ok"] for x in core),
            "holds": sorted({x["status"] for x in rows} - {"PENDING", EXCLUDED}),
            # 작업 단위 보류(AI_NO_RESPONSE, AI_BUDGET)는 레이어 이름이 없어 따로 본다
            "taskHolds": [(r.target_key, r.hold_code) for r in results if r.pair_key is None],
            "outside": sorted(k for k in got if k not in answers)}


def smoke_ok(s: dict) -> bool:
    """스모크 통과(설계 5장): 검사를 통과한 후보 1건 이상, 작업 단위 보류 없음, 호출과 토큰 기록 있음"""
    return (any(x["status"] == "PENDING" for x in s["rows"]) and not s["taskHolds"]
            and s["calls"] > 0 and s["tokensIn"] > 0 and s["tokensOut"] > 0)


def run_once(module, args, answers, layers, routing, provider, verifier=None) -> dict:
    budget = routing.budget()
    ctx = WorkerContext(uuid.uuid4(), layers, routing.limits("L1"))
    doc = DocumentRef(id=uuid.uuid4(), role="DRAWING", file_name=args.drawing.name, extension="dxf")
    module, tasks = module.for_layers(ctx, doc)
    results = run_role(module, ctx, doc, provider, budget, verifier, tasks=tasks)
    s = score(answers, results, budget.log, provider.name, diagram_copies(layers))
    s["prompt"] = module.prompt_version
    s["usd"] = budget.usd
    s["maxLatencyMs"] = max((x[1] for x in budget.log), default=0)
    s["meanLatencyMs"] = round(s["latencyMs"] / s["calls"]) if s["calls"] else 0
    s["heldCount"] = sum(x["status"] not in ("PENDING", "없음", EXCLUDED) for x in s["rows"])   # 모델이 빠뜨린 레이어는 보류가 아니다
    # 화면의 확인 필요(모름 또는 보류)가 틀린 답에 얼마나 붙는지. 채택 규칙 4는 아래 unsure로 본다
    flag = [x for x in s["rows"] if x["aiStatus"] in ("UNSURE", "HELD")]
    wrong = sum(not x["ok"] for x in s["rows"])
    s["flagged"] = {"count": len(flag), "wrong": wrong, "flaggedWrong": sum(not x["ok"] for x in flag),
                    "right": s["correct"], "flaggedRight": sum(x["ok"] for x in flag)}
    # 규칙 4는 모름(UNSURE)만 본다. 검사를 통과한 후보 안에서 틀린 답과 맞은 답의 모름 비율을 비교한다
    passed = [x for x in s["rows"] if x["status"] == "PENDING"]
    s["unsure"] = {"count": sum(x["aiStatus"] == "UNSURE" for x in passed),
                   "wrong": sum(not x["ok"] for x in passed), "unsureWrong": sum(not x["ok"] and x["aiStatus"] == "UNSURE" for x in passed),
                   "right": sum(x["ok"] for x in passed), "unsureRight": sum(x["ok"] and x["aiStatus"] == "UNSURE" for x in passed)}
    if args.exclude_suffix:
        kept = [x for x in s["rows"] if not x["name"].casefold().endswith(args.exclude_suffix.casefold())]
        s["subtotal"] = {"excludeSuffix": args.exclude_suffix, "total": len(kept), "correct": sum(x["ok"] for x in kept)}
    return s


def summary(runs: list[dict], key: str = "correct") -> dict:
    values = [r[key] for r in runs]
    return {"mean": round(sum(values) / len(values), 2), "min": min(values), "max": max(values), "values": values}


def main(argv=None, provider=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("drawing", type=Path)
    ap.add_argument("answers", type=Path)
    ap.add_argument("--provider", choices=("luna", "haiku"), default="luna")
    ap.add_argument("--verifier", choices=("haiku",), help="주 모델(luna)의 답을 확인할 모델")
    ap.add_argument("--verifier-effort", choices=("low", "medium"))
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--prompt", default=PROMPT_VERSION)
    ap.add_argument("--no-attrib", action="store_true", help="블록 속성 값 없이 요약한다(측정 기준 A)")
    ap.add_argument("--effort", choices=("off", "low", "medium"), help="off는 설정의 effort를 지운다(Haiku 생각 끔, Luna 어댑터 기본 low)")
    ap.add_argument("--timeout", type=int)
    ap.add_argument("--max-tokens", type=int, help="Haiku 생각을 켤 때 생각 토큰까지 들어갈 출력 한도")
    ap.add_argument("--exclude-suffix")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    if args.runs < 1 or (args.timeout is not None and args.timeout < 1) or (args.max_tokens is not None and args.max_tokens < 1):
        ap.error("--runs, --timeout, --max-tokens는 1 이상")
    if args.verifier == args.provider:
        ap.error("주 모델과 확인 모델은 달라야 한다")
    answers = json.loads(args.answers.read_text(encoding="utf-8"))
    routing = Routing()
    role = routing.config["roles"]["L1"]
    role["verifierEffort"] = args.verifier_effort
    if args.effort == "off":
        role.pop("effort", None)
    elif args.effort:
        role["effort"] = args.effort
    if args.timeout:
        role["timeout_s"] = args.timeout
    if args.max_tokens:
        role["max_tokens"] = args.max_tokens
    elif args.provider == "haiku" and role.get("effort"):
        ap.error("Haiku 생각을 켤 때는 생각 토큰이 들어갈 --max-tokens(예: 16000)를 준다. 생각을 끄려면 --effort off")
    module = L1LayerModule(args.prompt)
    doc = read_dxf(args.drawing)
    layers = layer_summary(doc, attribs=not args.no_attrib, equipment=args.prompt in ("l1-v4", "l1-v5", "l1-v6"))
    if args.prompt in ("l1-v5", "l1-v6"):
        layers = enrich_layers(doc, layers)
    runs = []
    for i in range(1, args.runs + 1):
        s = run_once(module, args, answers, layers, routing, provider or routing.provider("L1", args.provider),
                     routing.provider("L1", args.verifier, "verifierEffort") if args.verifier else None)
        runs.append(s)
        if args.runs == 1:
            for x in s["rows"]:
                print(f"{'O' if x['ok'] else 'X'} {x['name']:24} 정답 {x['answer']:17} 후보 {x['role'] or '-':17} {x['status']}")
        print(f"[{i}/{args.runs}] 프롬프트 {s['prompt']}, 호출 {s['calls']}회, 최대 지연 {s['maxLatencyMs']} ms, "
              f"토큰 {s['tokensIn']}/{s['tokensOut']}, 비용 ${s['usd']:.5f}, 보류 {s['heldCount']}")
        f = s["flagged"]
        u = s["unsure"]
        print(f"확인 필요 {f['count']}개: 틀린 답 {f['flaggedWrong']}/{f['wrong']}, 맞은 답 {f['flaggedRight']}/{f['right']}. "
              f"모름 {u['count']}개: 통과한 틀린 답 {u['unsureWrong']}/{u['wrong']}, 맞은 답 {u['unsureRight']}/{u['right']}")
        print(f"핵심 정확도 {s['coreCorrect']}/{s['core']}, 전체 정확도 {s['correct']}/{s['total']}"
              + (f", {args.exclude_suffix} 뺀 소계 {s['subtotal']['correct']}/{s['subtotal']['total']}" if args.exclude_suffix else ""))
        for key, hold in s["taskHolds"]:
            print(f"작업 {key} 보류 {hold}")
        if s["outside"]:
            print("정답에 없는 레이어 후보:", ", ".join(s["outside"]))
    report = {"drawing": args.drawing.name, "provider": args.provider, "verifier": args.verifier, "verifierEffort": args.verifier_effort, "prompt": runs[0]["prompt"], "attrib": not args.no_attrib,
              "effort": role.get("effort", "low" if args.provider == "luna" else None), "timeoutS": role["timeout_s"],
              "maxTokens": role["max_tokens"],
              "correct": summary(runs), "coreCorrect": summary(runs, "coreCorrect"), "held": summary(runs, "heldCount"),
              "maxLatencyMs": max(r["maxLatencyMs"] for r in runs),
              "meanLatencyMs": round(sum(r["latencyMs"] for r in runs) / max(1, sum(r["calls"] for r in runs))), "usd": round(sum(r["usd"] for r in runs), 6), "runs": runs}
    if args.exclude_suffix:
        report["subtotal"] = summary([r["subtotal"] for r in runs])
    if args.runs > 1:
        c = report["correct"]
        print(f"{args.runs}회 전체 정확도 평균 {c['mean']}/{runs[0]['total']} (최소 {c['min']}, 최대 {c['max']})")
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


if __name__ == "__main__":
    sys.exit(0 if all(smoke_ok(r) for r in main()["runs"]) else 1)
