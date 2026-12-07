"""시연 시험 자료 평가: 정답 읽기, 가짜 호출, 채점.

정답    eval/data/demo/answers.json (로컬 전용. 모델 응답 모양 그대로, 시험 자료 정답표에서 옮김). 시험 파일 폴더 이름과
        파일 이름은 정답 JSON에만 적는다 (코드에는 두지 않음)
시험 파일 <LETS_DATA_ROOT 또는 lets-lats 상위>/03_수집_3년/<정답 JSON의 folder>/ (저장소에 올리지 않음)
채점    정답 응답을 같은 모듈 postprocess에 넣어 만든 값을 기준으로, 모델 결과의 PENDING 후보를 pair_key로 맞댄다.
        맞음 = 같은 키, 같은 값으로 PENDING / 틀린 PENDING = 키는 같은데 값이 다르거나 정답에 없는 키가 PENDING
        놓침 = 정답 키가 PENDING이 아님(보류, 응답 없음). 정확도 = 맞음 / 정답 수 (개발 계획 v0.9: 목표 100%)
        숫자 칸 = 정답 값에 숫자가 든 줄 중 PENDING 숫자가 같은 줄 (AI 설계 14.2, 합격선 제안 95% 이상, 틀린 숫자 0건)
이 모듈은 worker.roles만 쓴다.
"""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

HERE = Path(__file__).resolve().parent
ANSWERS = HERE.parent / "data" / "demo" / "answers.json"
COLLECT = Path(os.environ.get("LETS_DATA_ROOT") or HERE.parents[2]) / "03_수집_3년"


def load(path: Path = ANSWERS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def demo_dir(ans: dict) -> Path:
    return COLLECT / ans["folder"]


def documents(ans: dict, role: str) -> list[dict]:
    """역할(L2, L3)의 시험 문서 목록: {"file", "role", "response", "path", "doc"}."""
    from worker.roles.contract import DocumentRef
    items = [ans["L2"]] if role == "L2" else ans["L3"]
    out = []
    for it in items:
        p = demo_dir(ans) / it["file"]
        doc = DocumentRef(id=uuid5(NAMESPACE_URL, f"demo/{ans['id']}/{it['file']}"), role=it["role"],
                          file_name=p.name, extension=p.suffix.lstrip("."), revision_label=None)
        out.append({**it, "path": p, "doc": doc})
    return out


# ---------- 가짜 호출 ----------

def for_task(task, response: dict) -> dict:
    """정답 응답에서 이 묶음 몫만: L2는 묶음이 보낸 행, L3는 묶음이 맡은 조항(owned). 문서가 여러 묶음이면
    다른 묶음 몫이 이 묶음에서 근거 없음으로 보류되므로 나눈다."""
    r = json.loads(json.dumps(response))
    if task is None:   # 게이트웨이 모델 자리(Provider.complete)는 묶음을 모른다. 묶음 1개 문서에서만 맞다
        return r
    p = task.private
    if r["task"] == "BOQ_MAP":
        r["rows"] = [x for x in r["rows"] if x["row"] in set(p["rows"])]
    else:
        owned = {"".join(no.split()) for no in p["owned"]}
        r["rules"] = [x for x in r["rules"] if "".join(x["clause_no"].split()) in owned]
    return r


def gt_caller(response: dict):
    return lambda task, model: for_task(task, response)


def fake_wrong_caller(response: dict):
    """정답을 일부러 틀리게: L2는 6행 kind를 OTHER로 바꾸고 33행을 뺀다. L3는 첫 규칙 모델을 바꾸고 마지막 규칙을 뺀다."""
    def call(task, model):
        r = for_task(task, response)
        if r["task"] == "BOQ_MAP":
            for x in r["rows"]:
                if x["row"] == 6:
                    x["kind"] = "OTHER"
            r["rows"] = [x for x in r["rows"] if x["row"] != 33]
        elif r["rules"]:
            if r["rules"][0]["attribute"] == "model":
                r["rules"][0]["value"] = r["rules"][0]["value"][:-1] + "9"
            r["rules"] = r["rules"][:-1] if len(r["rules"]) > 1 else r["rules"]
        return r
    return call


# ---------- 채점 ----------

def _key_value(module, cand) -> tuple:
    v = cand.value
    if v.get("type") == "COLUMNS":
        return tuple(v.get(k, "") for k in ("item", "spec", "unit", "qty"))
    if v.get("type") == "ROW":
        return (v.get("class"), v.get("kind"), v.get("qty"))
    return (v.get("operator"), v.get("value"), v.get("unit"))


def expected(module, task, response: dict) -> dict[str, tuple]:
    """정답 응답 → {pair_key: 비교 값}. 정답이 보류되면 정답 쪽 오류라 바로 알린다."""
    out = {}
    for c in module.postprocess(task, for_task(task, response)):
        if c.hold_code is not None:
            raise AssertionError(f"정답 응답이 보류됨: {module.pair_key(c)} {c.hold_code}")
        out[module.pair_key(c)] = _key_value(module, c)
    return out


# 보류 코드 → 걸린 검사 (AI 설계 8장). 실패 기록에 "어느 검사"를 남기려는 것
HOLD_CHECK = {"AI_NO_RESPONSE": "G1 형식 또는 무응답", "AI_NO_EVIDENCE": "G2 근거", "AI_OUT_OF_DOMAIN": "G3 값 범위",
              "AI_CONFLICT": "G4 충돌", "AI_DISAGREE": "G5 교차 일치", "AI_BUDGET": "G8 예산",
              "AI_UNREADABLE": "읽기", "AI_NOT_ATTACHED": "연결", "AI_DISABLED": "AI 꺼짐"}


def score(module, tasks, results, response: dict, model: str) -> dict:
    """작업 목록, 결과(run_document) → 집계와 줄별 표. 보류 줄은 걸린 검사와 모델 응답 원문을 남긴다."""
    exp: dict[str, tuple] = {}
    for t in tasks:
        exp.update(expected(module, t, response))
    # 정답 줄이 어느 묶음에도 안 걸리면 채점에서 조용히 빠지므로 막는다 (정답의 행 번호, 조항 번호 오류)
    lines = lambda r: r.get("rows") or r.get("rules") or []  # noqa: E731
    kept = {json.dumps(x, sort_keys=True) for t in tasks for x in lines(for_task(t, response))}
    lost = [x for x in lines(response) if json.dumps(x, sort_keys=True) not in kept]
    if lost:
        raise AssertionError(f"정답 줄이 어느 묶음에도 없음: {lost}. 정답의 행 번호나 조항 번호를 확인")
    got = {}
    conflict = set()   # 여러 묶음이 같은 키에 다른 값을 낸 키. 뒤 값이 앞 값을 덮지 않게 따로 센다
    held = {}   # pair_key → (보류 코드, 모델 응답 원문 또는 None)
    # 무응답, 읽기 실패처럼 후보 없이 작업 전체가 보류된 코드 (pair_key 없음)
    # shortcut: 작업이 여럿이면 어느 작업의 보류인지 가리지 않는다. 시연 문서는 작업 1개. 여러 작업 문서를 채점하면 target_key로 나눈다
    chunk_code = None
    for r in results:
        if r.pair_key is None:
            chunk_code = chunk_code or r.hold_code
            continue
        c = r.candidates.get(model)
        if r.status == "PENDING" and c is not None:
            v = _key_value(module, c)
            if r.pair_key in got and got[r.pair_key][0] != v:
                conflict.add(r.pair_key)
            got.setdefault(r.pair_key, (v, c))
        else:
            held[r.pair_key] = (r.hold_code, c.raw if c else None)
    cnt = Counter()
    rows = []
    for k in sorted(set(exp) | set(got) | set(held)):
        e = exp.get(k)
        g = got.get(k)
        code, raw = held.get(k, (None if g else chunk_code, None))
        if e is not None and g is not None and g[0] == e and k not in conflict:
            verdict = "맞음"
        elif e is not None and g is not None:
            verdict = "틀린 PENDING"
        elif e is not None:
            verdict = "놓침"
        elif g is not None:
            verdict = "정답에 없는 PENDING"
        else:
            verdict = "정답에 없는 보류"     # 정확도에는 들지 않는다. 모델이 무엇을 냈는지 보려고 남긴다
        cnt[verdict] += 1
        ev = g[1].evidence[0] if g else None
        if raw is None and g is not None and verdict != "맞음":
            raw = g[1].raw
        rows.append({"pair_key": k, "판정": verdict, "정답": "" if e is None else str(e),
                     "모델": "" if g is None else str(g[0]), "보류": code or "",
                     "검사": "묶음 간 값 다름" if k in conflict else HOLD_CHECK.get(code, code or ""),
                     "근거": "" if ev is None else json.dumps(ev.location, ensure_ascii=False),
                     "인용": "" if ev is None else (ev.quote or ""),
                     "응답 원문": "" if raw is None else json.dumps(raw, ensure_ascii=False)})
    total = len(exp)
    # 숫자 칸 (AI 설계 14.2): 정답 값에 숫자가 든 줄(L2 행 수량, L3 용량)만, 숫자끼리 맞는지 본다
    num = {k: _numbers(e) for k, e in exp.items() if _numbers(e)}
    num_got = {k: _numbers(got[k][0]) for k in num if k in got}
    return {"counter": cnt, "rows": rows, "total": total,
            "accuracy": cnt["맞음"] / total if total else 0.0,
            "wrong_pending": cnt["틀린 PENDING"] + cnt["정답에 없는 PENDING"],
            "numeric_total": len(num), "numeric_ok": sum(num_got[k] == num[k] for k in num_got),
            # 틀린 숫자 = 숫자를 냈는데 다른 숫자. 분류가 틀려 숫자가 빠진 줄은 틀린 PENDING으로 이미 센다
            "numeric_wrong_pending": sum(bool(num_got[k]) and num_got[k] != num[k] for k in num_got)}


def _numbers(value: tuple) -> tuple:
    return tuple(x for x in value if isinstance(x, (int, float)) and not isinstance(x, bool))
