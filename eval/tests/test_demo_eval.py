"""시연 시험 자료 평가 시험. 정답 JSON(eval/data/demo, 로컬 전용)이나 시험 파일이 없으면 건너뛴다. 실제 모델, 네트워크 없음."""
import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import demo as D  # noqa: E402
import run_demo_eval  # noqa: E402

ANS = D.load() if D.ANSWERS.exists() else None


@pytest.fixture(scope="module")
def have_files():
    if ANS is None:
        pytest.skip("시연 정답 JSON 없음 (로컬 전용)")
    if not D.demo_dir(ANS).exists():
        pytest.skip("시연 시험 자료 폴더 없음")


def _by_role(summary: dict) -> dict:
    return {d["role"]: summary[d["file"]] for d in ANS["L3"]}


@pytest.mark.skipif(ANS is None, reason="시연 정답 JSON 없음 (로컬 전용)")
def test_answers_shape():
    assert ANS["L2"]["response"]["task"] == "BOQ_MAP" and len(ANS["L2"]["response"]["rows"]) == 30
    assert [d["role"] for d in ANS["L3"]] == ["NOTICE", "SPEC"]
    dr = ANS["drawing"]
    assert sum(v[0] for v in dr["outdoor"].values()) == 10 and sum(dr["indoor"].values()) == 56   # 도면 66대
    assert len(ANS["expected_findings"]) == 4 and ANS["expected_suggestion"]["pipingMode"] == "REUSE_PIPE"


def test_l2_gt_100(have_files, tmp_path):
    _, s = run_demo_eval.run(Namespace(role="L2", primary="gt", out=tmp_path), ANS)
    (sc,) = s.values()
    assert sc["accuracy"] == 1.0 and sc["total"] == 31 and sc["wrong_pending"] == 0
    assert sc["equipment_count"] == ANS["L2"]["expect"]["equipment_count"] == 67     # 도면 66 + 의도한 1대
    rows = {r["pair_key"]: r for r in sc["rows"]}
    assert '"cell": "A3"' in rows["내역서|COLUMNS"]["근거"] and rows["내역서|COLUMNS"]["인용"] == "품명"
    assert rows["내역서|ROW|6"]["정답"] == "('ITEM', 'EQUIPMENT', 4.0)" and '"cell": "D6"' in rows["내역서|ROW|6"]["근거"]
    assert '"cell": "A30"' in rows["내역서|ROW|30"]["근거"]                          # 소계는 품명 칸 근거


def test_l2_model_change_cell_read_from_source(have_files, tmp_path):        # T05 모델: B5는 정답표대로 바뀐 모델
    from worker.roles.contract import RoleLimits
    from worker.roles.l2_boq.module import MODULE
    from worker.roles.testing import FakeContext, run_document
    (d,) = D.documents(ANS, "L2")
    _, res = run_document(MODULE, FakeContext(paths={d["doc"].id: d["path"]}, role_limits=RoleLimits()), d["doc"],
                          D.gt_caller(d["response"]), "gpt-6-luna")
    v = {r.pair_key: r.candidates["gpt-6-luna"].value for r in res}
    assert v["내역서|ROW|5"]["spec"] == "AM080AXVGHH1" and v["내역서|ROW|5"]["qty"] == 1.0
    assert v["내역서|ROW|6"]["spec"] == "AM072JNGDBH1" and v["내역서|ROW|6"]["qty"] == 4.0


def test_l3_gt_100(have_files, tmp_path):
    _, s = run_demo_eval.run(Namespace(role="L3", primary="gt", out=tmp_path), ANS)
    r = _by_role(s)
    notice, spec = r["NOTICE"], r["SPEC"]
    assert notice["accuracy"] == spec["accuracy"] == 1.0 and notice["total"] == 2 and spec["total"] == 1
    n = {r["pair_key"]: r for r in notice["rows"]}
    assert n["2. 1)|outdoor_unit|model|="]["모델"] == \
        "('=', 'AM160AXVHHH1,AM180AXVHHH1,AM200AXVHHH1,AM260AXVHHH1SY,AM400AXVHHH1SY', '')"   # 허용 모델 목록 (정렬, 쉼표)
    assert n["3. 1)|piping|piping_mode|="]["모델"] == "('=', 'REUSE_PIPE', '')"
    assert all('"page": 1' in r["근거"] for r in notice["rows"] + spec["rows"])
    (c,) = spec["rows"]
    assert c["pair_key"] == "제2장 1. 1)|outdoor_unit|capacity_kw|>=" and c["모델"] == "('>=', 25.0, 'kW')"   # 25,000 W → 25 kW (float)


def test_fake_wrong_detected(have_files, tmp_path):
    _, s2 = run_demo_eval.run(Namespace(role="L2", primary="fake-wrong", out=tmp_path), ANS)
    (sc,) = s2.values()
    assert sc["counter"]["틀린 PENDING"] == 1 and sc["counter"]["놓침"] == 1 and sc["equipment_count"] == 63
    _, s3 = run_demo_eval.run(Namespace(role="L3", primary="fake-wrong", out=tmp_path), ANS)
    notice = _by_role(s3)["NOTICE"]
    assert notice["wrong_pending"] == 0 and notice["counter"]["놓침"] == 2                # 바꾼 모델은 G2 보류
    assert {r["보류"] for r in notice["rows"]} >= {"AI_NO_EVIDENCE"}


def test_real_model_needs_env_key(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for role, model in (("L2", "gpt-6-luna"), ("L3", "claude-haiku-5-5")):
        with pytest.raises(SystemExit):
            run_demo_eval.run(Namespace(role=role, primary=model, out=tmp_path), ANS)
    with pytest.raises(SystemExit):
        run_demo_eval.run(Namespace(role="L2", primary="mystery", out=tmp_path), ANS)


def test_gateway_routing_adds_missing_role_in_memory():
    config = run_demo_eval.CONFIG
    before = config.read_text(encoding="utf-8")
    routing = run_demo_eval.gateway_routing("L3", "claude-haiku-5-5")
    assert routing.primary("L3") == "haiku"
    assert routing.limits("L3").max_tokens == 4096
    assert run_demo_eval.gateway_routing("L1", "gpt-6-luna").config["roles"]["L1"] == json.loads(before)["roles"]["L1"]
    with pytest.raises(SystemExit, match="배정되어 있음"):      # 설정 파일 배정(L1 Luna)과 다른 모델은 거절
        run_demo_eval.gateway_routing("L1", "claude-haiku-5-5")
    with pytest.raises(SystemExit, match="게이트웨이 설정에 없는 모델"):
        run_demo_eval.gateway_routing("L3", "mystery")
    assert config.read_text(encoding="utf-8") == before


def test_via_gateway_uses_gateway_harness(have_files, monkeypatch, tmp_path):
    model = "claude-haiku-5-5"
    documents = D.documents(ANS, "L3")
    if any(not d["path"].is_file() for d in documents):
        pytest.skip("시연 시험 파일 없음")
    responses = iter([d["response"] for d in documents] * 2)

    class Provider:
        name = model
        usage = None

        def __init__(self, response):
            self.call = D.gt_caller(response)

        def complete(self, system_prompt, schema, parts):
            return self.call(None, self.name)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setattr(run_demo_eval.Routing, "provider", lambda self, role: Provider(next(responses)))
    monkeypatch.setattr(run_demo_eval, "real_caller", lambda *args: pytest.fail("평가 전용 호출 함수가 실행됨"))
    run_dir, s = run_demo_eval.run(Namespace(role="L3", primary=model, out=tmp_path, via_gateway=True, repeat=2), ANS)
    assert s.keys() == {d["file"] for d in documents}
    assert all(sc["accuracy"] == 1.0 for sc in s.values())
    j = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    assert j["via"] == "gateway" and j["calls"][model]["calls"] == 2 * len(documents)
    assert all(r["accuracy"] == 1.0 for r in j["runs"])
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert report.splitlines()[0].endswith("(gateway)") and "## 실제 호출" in report


@pytest.mark.parametrize("model", ["gt", "fake-wrong"])
def test_via_gateway_rejects_gt(model, tmp_path):
    with pytest.raises(SystemExit, match="실제 모델"):
        run_demo_eval.run(Namespace(role="L3", primary=model, out=tmp_path, via_gateway=True))


def test_no_response_cause_recorded(have_files, tmp_path):
    """모델이 응답하지 않으면 정답 줄이 놓침이 되고, 걸린 검사(G1 형식 또는 무응답)가 함께 남는다."""
    from worker.roles.l3_spec.module import MODULE
    from worker.roles.contract import RoleLimits
    from worker.roles.testing import FakeContext, run_document
    d = D.documents(ANS, "L3")[0]
    tasks, res = run_document(MODULE, FakeContext(paths={d["doc"].id: d["path"]}, role_limits=RoleLimits()), d["doc"],
                              lambda task, model: None, "claude-haiku-5-5")
    sc = D.score(MODULE, tasks, res, d["response"], "claude-haiku-5-5")
    assert sc["counter"]["놓침"] == sc["total"] == 2
    assert {(r["보류"], r["검사"]) for r in sc["rows"]} == {("AI_NO_RESPONSE", "G1 형식 또는 무응답")}


def test_percentile_nearest_rank():
    assert run_demo_eval.percentile([4.0, 1.0, 10.0, 2.0, 3.0], 0.5) == 3.0
    assert run_demo_eval.percentile([4.0, 1.0, 10.0, 2.0, 3.0], 0.95) == 10.0    # 표본이 적으면 최댓값
    assert run_demo_eval.percentile([7.5], 0.95) == 7.5


def _sc(rows, ok, total, wrong=0, num_ok=0, num_total=0, num_wrong=0):
    from collections import Counter
    return {"rows": rows, "total": total, "counter": Counter({"맞음": ok}), "wrong_pending": wrong,
            "numeric_ok": num_ok, "numeric_total": num_total, "numeric_wrong_pending": num_wrong}


def test_repeat_stats_spread_and_flips():
    """반복 편차는 회차 정확도의 최대-최소(%p), 회차마다 판정이나 값이 달라진 줄만 흔들린 줄로 남긴다."""
    same = {"pair_key": "a", "판정": "맞음", "모델": "('=', 'X', '')"}
    r1 = {"doc": _sc([same, {"pair_key": "b", "판정": "맞음", "모델": "('>=', 25.0, 'kW')"}], 2, 2, num_ok=1, num_total=1)}
    r2 = {"doc": _sc([same, {"pair_key": "b", "판정": "틀린 PENDING", "모델": "('>=', 2.5, 'kW')"}], 1, 2, wrong=1,
                     num_total=1, num_wrong=1)}
    st = run_demo_eval.repeat_stats([r1, r2])
    assert [x["accuracy"] for x in st["runs"]] == [1.0, 0.5] and st["spread_pp"] == 50.0
    assert st["runs"][1]["numeric_wrong_pending"] == 1
    (f,) = st["flips"]
    assert f["pair_key"] == "b" and f["회차별"] == ["맞음 ('>=', 25.0, 'kW')", "틀린 PENDING ('>=', 2.5, 'kW')"]
    assert run_demo_eval.repeat_stats([r1])["spread_pp"] == 0.0


def test_repeat_writes_summary_json(have_files, tmp_path):
    """--repeat 2: 회차별 csv, 지표 표, summary.json. 숫자 칸은 시방서 25 kW 1줄 (모델 목록과 공사 방식은 숫자가 아님)."""
    run_dir, s = run_demo_eval.run(Namespace(role="L3", primary="gt", out=tmp_path, repeat=2), ANS)
    j = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    assert j["via"] == "eval"
    assert j["repeat"] == 2 and j["spread_pp"] == 0.0 and j["flips"] == [] and j["calls"] == {}
    assert [(x["correct"], x["total"], x["numeric_ok"], x["numeric_total"]) for x in j["runs"]] == [(3, 3, 1, 1)] * 2
    assert len(list(run_dir.glob("*_r2.csv"))) == 2 and "반복 편차 0.0%p" in (run_dir / "report.md").read_text(encoding="utf-8")
    assert _by_role(s)["SPEC"]["numeric_ok"] == 1                                      # 반환값은 1회차


def test_changed_number_held_by_g2(have_files, tmp_path):
    """용량 숫자만 바꾼 응답(인용은 원문 그대로 25,000 W): G2가 인용과 값이 다르다고 보류해 틀린 숫자 PENDING이 생기지 않는다."""
    from worker.roles.l3_spec.module import MODULE
    from worker.roles.contract import RoleLimits
    from worker.roles.testing import FakeContext, run_document
    d = D.documents(ANS, "L3")[1]
    def call(task, model):
        r = D.gt_caller(d["response"])(task, model)
        r["rules"][0]["value"] = "2500"
        return r
    tasks, res = run_document(MODULE, FakeContext(paths={d["doc"].id: d["path"]}, role_limits=RoleLimits()), d["doc"],
                              call, "claude-haiku-5-5")
    sc = D.score(MODULE, tasks, res, d["response"], "claude-haiku-5-5")
    assert (sc["numeric_total"], sc["numeric_ok"], sc["numeric_wrong_pending"], sc["wrong_pending"]) == (1, 0, 0, 0)
    assert [(r["판정"], r["보류"]) for r in sc["rows"]] == [("놓침", "AI_NO_EVIDENCE")]


def test_for_task_splits_answer_by_chunk():
    """문서가 여러 묶음이면 정답도 묶음 몫만: L2는 보낸 행, L3는 맡은 조항(공백 무시). 묶음이 없으면 전체."""
    from types import SimpleNamespace as NS
    boq = {"task": "BOQ_MAP", "columns": {}, "rows": [{"row": 5}, {"row": 60}]}
    assert D.for_task(NS(private={"rows": [1, 5, 50]}), boq)["rows"] == [{"row": 5}]
    rules = {"task": "SPEC_RULES", "rules": [{"clause_no": "13. 1)"}, {"clause_no": "제4장 5."}]}
    assert D.for_task(NS(private={"owned": ["13.", "13.1)"]}), rules)["rules"] == [{"clause_no": "13. 1)"}]
    assert D.for_task(None, rules) == rules


def test_score_rejects_answer_line_outside_every_chunk():
    """정답 줄이 어느 묶음에도 없으면 조용히 분모에서 빠지지 않고 멈춘다. 다른 줄과 키가 겹쳐도 (codex 검토 1)."""
    from types import SimpleNamespace as NS
    module = NS(postprocess=lambda task, r: [], pair_key=lambda c: "")
    with pytest.raises(AssertionError, match="어느 묶음에도 없음"):
        D.score(module, [NS(private={"owned": ["1."]})], [], {"task": "SPEC_RULES", "rules": [{"clause_no": "9."}]}, "m")
    with pytest.raises(AssertionError, match="999"):
        D.score(module, [NS(private={"rows": [6]}), NS(private={"rows": [6]})], [],
                {"task": "BOQ_MAP", "columns": {}, "rows": [{"row": 6}, {"row": 999}]}, "m")


def test_score_conflicting_values_across_chunks_not_correct():
    """두 묶음이 같은 키에 다른 값을 내면 뒤 값이 앞 값을 덮지 않고 틀린 PENDING (codex 검토 2)."""
    from types import SimpleNamespace as NS
    cand = lambda v: NS(value={"operator": ">=", "value": v, "unit": "kW"}, evidence=[None], raw={})  # noqa: E731
    res = lambda v: NS(pair_key="5.|o|c|>=", status="PENDING", hold_code=None, candidates={"m": cand(v)})  # noqa: E731
    module = NS(pair_key=lambda c: "5.|o|c|>=")
    tasks = [NS(private={"owned": ["5."]}), NS(private={"owned": ["6."]})]
    resp = {"task": "SPEC_RULES", "rules": [{"clause_no": "5."}]}
    module.postprocess = lambda task, r: [NS(hold_code=None, **vars(cand("25")))] if r["rules"] else []
    sc = D.score(module, tasks, [res("25"), res("30")], resp, "m")
    assert sc["counter"]["맞음"] == 0 and sc["counter"]["틀린 PENDING"] == 1 and sc["rows"][0]["검사"] == "묶음 간 값 다름"
    sc = D.score(module, tasks, [res("25"), res("25")], resp, "m")
    assert sc["counter"]["맞음"] == 1
