"""L1 실제 호출 1회와 정확도 (개발 계획 M2A, PR 11A 설계 5장). 저장소 밖 정답 JSON과 비교한다.

실행(저장소 루트): worker/.venv/Scripts/python.exe worker/scripts/l1_eval.py <도면.dxf> <정답.json> [--provider luna|haiku]
- 정답 JSON: {"레이어 이름": "12종 코드"}. 개체가 1개 이상인 레이어 전체(L1이 보내는 범위)
- 키는 환경 변수 OPENAI_API_KEY(luna), ANTHROPIC_API_KEY(haiku)로만 읽는다
- 외부로 보내는 것은 레이어 이름, 개체 수, 글자 예시뿐이다. 이 스크립트는 근거 글자를 출력하지 않는다(AI 설계 16장)
- DWG는 LibreDWG가 있는 워커 컨테이너에서 DXF로 바꿔 넘긴다
- 종료 코드: 스모크 기준(smoke_ok)을 못 넘으면 1(Haiku 스모크 실패)
"""
import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # 저장소 루트에서 worker 패키지를 찾는다

from worker.cad import layer_summary, read_dxf  # noqa: E402
from worker.gateway.context import WorkerContext  # noqa: E402
from worker.gateway.routing import Routing  # noqa: E402
from worker.gateway.run import run_role  # noqa: E402
from worker.roles.contract import DocumentRef  # noqa: E402
from worker.roles.l1_layer.module import MODULE  # noqa: E402

CORE = ("REFRIGERANT_PIPE", "DRAIN_PIPE", "DEMOLITION", "LEGEND_TABLE", "UNIT_LABEL")   # 냉매배관, 드레인, 철거, 기호표, 장비


def score(answers: dict[str, str], results, log=()) -> dict:
    """맞음은 PENDING 후보의 역할이 정답과 같을 때. HELD와 후보 없음은 틀림. 핵심은 정답 역할이 CORE인 레이어"""
    got = {r.pair_key: r for r in results if r.pair_key is not None}
    rows = []
    calls = {"calls": len(log), "latencyMs": sum(x[1] for x in log), "tokensIn": sum(x[2] for x in log),
             "tokensOut": sum(x[3] for x in log)}      # 예산의 호출 기록. 후보 0건 응답의 호출도 들어 있다
    for name, answer in answers.items():
        r = got.get(name)
        role = next(iter(r.candidates.values())).value["role"] if r and r.candidates else None
        status = "없음" if r is None else (r.hold_code or r.status)
        rows.append({"name": name, "answer": answer, "role": role, "status": status,
                     "ok": status == "PENDING" and role == answer})
    core = [x for x in rows if x["answer"] in CORE]
    return {**calls, "rows": rows, "total": len(rows), "correct": sum(x["ok"] for x in rows),
            "core": len(core), "coreCorrect": sum(x["ok"] for x in core),
            "holds": sorted({x["status"] for x in rows} - {"PENDING"}),
            # 작업 단위 보류(AI_NO_RESPONSE, AI_BUDGET)는 레이어 이름이 없어 따로 본다
            "taskHolds": [(r.target_key, r.hold_code) for r in results if r.pair_key is None],
            "outside": sorted(k for k in got if k not in answers)}


def smoke_ok(s: dict) -> bool:
    """스모크 통과(설계 5장): 검사를 통과한 후보 1건 이상, 작업 단위 보류 없음, 호출과 토큰 기록 있음"""
    return (any(x["status"] == "PENDING" for x in s["rows"]) and not s["taskHolds"]
            and s["calls"] > 0 and s["tokensIn"] > 0 and s["tokensOut"] > 0)


def main(argv=None, provider=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("drawing", type=Path)
    ap.add_argument("answers", type=Path)
    ap.add_argument("--provider", choices=("luna", "haiku"), default="luna")
    args = ap.parse_args(argv)
    answers = json.loads(args.answers.read_text(encoding="utf-8"))
    routing = Routing()
    provider = provider or routing.provider("L1", args.provider)
    budget = routing.budget()
    ctx = WorkerContext(uuid.uuid4(), layer_summary(read_dxf(args.drawing)), routing.limits("L1"))
    doc = DocumentRef(id=uuid.uuid4(), role="DRAWING", file_name=args.drawing.name, extension="dxf")
    s = score(answers, run_role(MODULE, ctx, doc, provider, budget), budget.log)
    for x in s["rows"]:
        print(f"{'O' if x['ok'] else 'X'} {x['name']:24} 정답 {x['answer']:17} 후보 {x['role'] or '-':17} {x['status']}")
    print(f"모델 {provider.name}, 프롬프트 {MODULE.prompt_version}, 호출 {s['calls']}회, 지연 {s['latencyMs']} ms, "
          f"토큰 {s['tokensIn']}/{s['tokensOut']}, 비용 ${budget.usd:.5f}")
    print(f"핵심 정확도 {s['coreCorrect']}/{s['core']}, 전체 정확도 {s['correct']}/{s['total']}")
    for key, hold in s["taskHolds"]:
        print(f"작업 {key} 보류 {hold}")
    if s["outside"]:
        print("정답에 없는 레이어 후보:", ", ".join(s["outside"]))
    return s


if __name__ == "__main__":
    sys.exit(0 if smoke_ok(main()) else 1)
