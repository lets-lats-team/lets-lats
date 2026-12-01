"""시연 시험 자료 평가 시험. 정답 JSON(eval/data/demo, 로컬 전용)이나 시험 파일이 없으면 건너뛴다. 실제 모델, 네트워크 없음."""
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
pytestmark = pytest.mark.skipif(ANS is None, reason="시연 정답 JSON 없음 (로컬 전용)")


@pytest.fixture(scope="module")
def have_files():
    if not D.demo_dir(ANS).exists():
        pytest.skip("시연 시험 자료 폴더 없음")


def _by_role(summary: dict) -> dict:
    return {d["role"]: summary[d["file"]] for d in ANS["L3"]}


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
