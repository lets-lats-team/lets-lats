"""L3 평가 실행기 시험. 정답 엑셀 대신 가짜 정답 줄, 원본은 합성 PDF(ASCII)를 쓴다 (실제 공고 문구, 파일명 없음).
정답 읽기의 원본 경로(A.COLLECT, A.SPECS, A.NOTICES)를 시험 동안만 합성 PDF 폴더로 바꿔 끼운다.
모듈은 시연(P0, l3-v7) 하나다. 정답은 표준 키(model, capacity_kw, piping_mode)로 적는다."""
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "worker" / "roles" / "l3_spec" / "tests"))

from l3_eval import answers as A  # noqa: E402
from l3_eval.callers import gt_caller  # noqa: E402
from l3_eval.score import score_set  # noqa: E402
from l3_minipdf import write_pdf  # noqa: E402
import run_l3_eval  # noqa: E402
from worker.roles.contract import AITask, DocumentRef, Evidence, Part, RoleLimits  # noqa: E402
from worker.roles.l3_spec.module import MODULE  # noqa: E402
from worker.roles.testing import FakeContext, run_document  # noqa: E402

HEAD = ("세트", "파일", "쪽 또는 조항 위치", "clause_no", "item", "attribute", "operator", "value", "unit", "출처",
        "quote", "확인자", "확인일", "메모")
L3 = "글자층(L3)"
SPEC_NAME, NOTICE_NAME = "sample_spec.pdf", "sample_notice.pdf"

# 합성 원본 (ASCII PDF). 경계 조건: 천 단위 쉼표, 한 조항에 숫자 둘, 단위 W, 공고문 파일명 분기
SPEC_PAGES = {
    "S24": [["1. Outdoor unit", "1) Outdoor unit model is XY-K800AB.",
             "2) Indoor unit cooling capacity is 9,000 W or less (rated 7,000 W).",
             "2. Piping", "1) Reuse the existing refrigerant pipe after flushing.", "2) Support spacing is 2 m or less.",
             "3. Wiring", "1) Indoor unit model is XY-C090B."]],
    "S25": [["1. General", "1) Applies to the test work."]],
    "S26": [["1. Unit", "1) Outdoor unit cooling capacity is 28 kW or more."]],
}
NOTICE_PAGES = {
    "S24": [["1. Equipment", "1) The outdoor unit shall be XY-C120A.", "2. Period", "1) Within 45 days."]],
    "S25": [["1. General", "1) Test notice."]],
    "S26": [["1. General", "1) Test notice."]],
}
ROWS = [HEAD,
        ("S24", "", "", "1. 1)", "outdoor_unit", "model", "=", "XY-K800AB", "", L3,
         "Outdoor unit model is XY-K800AB", "시험", "", ""),
        ("S24", "", "", "1.  2)", "indoor_unit", "capacity_kw", "<=", 9000, "W", L3,          # clause_no 띄어쓰기, 숫자 칸
         "cooling capacity is 9,000 W or less (rated 7,000 W)", "시험", "", ""),
        ("S24", "", "", "2. 1)", "piping", "piping_mode", "=", "reuse pipe", "", L3,
         "Reuse the existing refrigerant pipe", "시험", "", ""),
        ("S24", "", "", "3. 1)", "indoor_unit", "model", "=", "XY-C090B", "", L3,
         "Indoor unit model is XY-C090B", "시험", "", ""),
        ("S24", "", "", "9. 9)", "outdoor_unit", "model", "=", "XY-K100A", "", L3, "x", "시험", "", ""),  # 조항 목록에 없음
        ("S24", "", "", "", "빈 칸", "", "", "", "", L3, "", "시험", "", ""),                                # 필수 칸 빔
        ("S26", "", "53", "2. 8)", "outdoor_unit", "capacity_kw", ">=", "500", "W", "이미지 표(V4)", "그림", "시험", "", ""),
        ("S26", "", "1", "1. 1)", "outdoor_unit", "capacity_kw", ">=", "28", "kW", L3,
         "cooling capacity is 28 kW or more", "시험", "", ""),
        ("S24", NOTICE_NAME, "", "1. 1)", "outdoor_unit", "model", "=", "XY-C120A", "", L3,         # 공고문 행 (파일 칸)
         "The outdoor unit shall be XY-C120A", "시험", "", ""),
        ("S24", "없는 파일.pdf", "", "1. 1)", "outdoor_unit", "model", "=", "XY-K800AB", "", L3, "x", "시험", "", ""),  # 파일 이름 틀림
        ("S24", "", "", "1. 2)", "indoor_unit", "capacity_kw", "범위", "7~9", "kW", L3, "x", "시험", "", "")]           # 6개 밖


@pytest.fixture(scope="module")
def ans(tmp_path_factory):
    """합성 PDF 폴더를 만들고 정답 읽기의 원본 경로를 바꿔 끼운다 (모듈이 끝나면 되돌림)."""
    root = tmp_path_factory.mktemp("l3data")
    specs, notices = {}, {}
    for sid in SPEC_PAGES:
        (root / sid).mkdir()
        write_pdf(root / sid / SPEC_NAME, SPEC_PAGES[sid])
        write_pdf(root / sid / NOTICE_NAME, NOTICE_PAGES[sid])
        specs[sid], notices[sid] = f"{sid}/{SPEC_NAME}", f"{sid}/{NOTICE_NAME}"
    mp = pytest.MonkeyPatch()
    mp.setattr(A, "COLLECT", root)
    mp.setattr(A, "SPECS", specs)
    mp.setattr(A, "NOTICES", notices)
    yield A.load(rows=ROWS)
    mp.undo()


def test_load_answers(ans):
    s24 = ans["S24"]
    assert len(s24.rules) == 5 and s24.incomplete == [7]
    assert s24.rules[1].value == "9000" and ans["S26"].v4_rows == 1 and len(ans["S26"].rules) == 1
    assert s24.bad_file == [11] and s24.role == "SPEC" and s24.bad_operator == [12]
    n = ans["S24-공고"]
    assert n.role == "NOTICE" and n.spec.name == NOTICE_NAME and [r.row for r in n.rules] == [10]
    assert {"S25-공고", "S26-공고"} <= set(ans)


def test_answer_norm_value_matches_module(ans):                             # 1-7, 3-1
    s24 = ans["S24"]
    assert s24.rules[0].norm_value == ("XYK800AB", "")
    assert s24.rules[1].norm_value == (9.0, "kW") and isinstance(s24.rules[1].norm_value[0], float)
    assert s24.rules[2].norm_value == ("REUSE_PIPE", "")


def _doc(ans, sid):
    return DocumentRef(id=uuid4(), role=ans[sid].role, file_name=ans[sid].spec.name,
                       extension=ans[sid].spec.suffix.lstrip("."), revision_label=None)


def test_gt_self_check(ans):
    for sid, n_ok in (("S24", 4), ("S26", 1), ("S24-공고", 1)):
        d = _doc(ans, sid)
        call = gt_caller(ans, {str(d.id): sid})
        tasks, results = run_document(MODULE, FakeContext(paths={d.id: ans[sid].spec},
                                                          role_limits=RoleLimits(chunk_tokens=20_000)), d, call, "gt")
        sc = score_set(ans[sid], tasks, results, "gt")
        assert sc["counter"]["맞음"] == n_ok and sc["counter"]["틀린 PENDING"] == 0, (sid, sc["counter"])
        if sid == "S24":
            assert sc["bad_clause_rows"] == [6] and sc["counter"]["놓침"] == 1    # 없는 조항 정답은 놓침


def test_wrong_value_quote_drop_and_extra(ans):
    sid = "S24"
    d = _doc(ans, sid)
    base = gt_caller(ans, {str(d.id): sid})

    def bad(task, model):
        r = base(task, model)
        for x in r["rules"]:
            if x["value"] == "XY-K800AB":
                x["value"] = "XY-K801AB"                                        # 인용문에 없는 모델 → G2
            if x["attribute"] == "capacity_kw":
                x["quote"] = "cooling capacity is 9,500 W or less"              # 지어낸 인용문
        r["rules"] = [x for x in r["rules"] if x["attribute"] != "piping_mode"]  # 빠뜨림
        r["rules"].append({"clause_no": "2. 2)", "item": "piping", "attribute": "piping_mode", "operator": "=",
                           "value": "NEW_ROUTE", "unit": "", "quote": "Support spacing is 2 m or less"})   # 정답에 없는 조건
        return r
    tasks, results = run_document(MODULE, FakeContext(paths={d.id: ans[sid].spec}), d, bad, "m1")
    c = score_set(ans[sid], tasks, results, "m1")["counter"]
    assert c["보류:AI_NO_EVIDENCE"] == 2 and c["놓침"] == 2 and c["정답에 없는 PENDING"] == 1 and c["맞음"] == 1, c

    def wrong_but_quoted(task, model):        # 인용문에 있는 숫자로 틀린 값 → 교차 확인만 잡을 수 있음
        r = base(task, model)
        for x in r["rules"]:
            if x["attribute"] == "capacity_kw" and model == "m1":
                x["value"] = "7,000"
        return r
    tasks, results = run_document(MODULE, FakeContext(paths={d.id: ans[sid].spec}), d, wrong_but_quoted, "m1")
    assert score_set(ans[sid], tasks, results, "m1")["counter"]["틀린 PENDING"] == 1
    tasks, results = run_document(MODULE, FakeContext(paths={d.id: ans[sid].spec}), d, wrong_but_quoted, "m1", "gt")
    c = score_set(ans[sid], tasks, results, "m1")["counter"]
    assert c["틀린 PENDING"] == 0 and c["보류:AI_DISAGREE"] == 1                    # 교차 확인이 막음


def test_runner_end_to_end(ans, tmp_path):
    args = Namespace(primary="gt", verifier=None, sets="S24,S25,S26", answers=Path("가짜.xlsx"),
                     chunk_tokens=20_000, out=tmp_path)
    run_dir = run_l3_eval.run(args, answers=ans)
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "프롬프트 l3-v7" in report
    assert "| S24 | 5 | 4 | 0 |" in report and "조항 목록에 없는 정답 행 [6]" in report and "이미지 표(V4)' 정답 1줄" in report
    assert "| S24-공고 | 1 | 1 | 0 |" in report and "| S25-공고 | 0 |" in report
    assert "아닌 정답 행 [11]" in report and "밖이라 채점에서 뺀 정답 행 [12]" in report
    assert (run_dir / "S24_L3_조건.csv").exists() and (run_dir / "S24-공고_L3_조건.csv").exists()


def test_runner_cross_check_with_fake_wrong(ans, tmp_path):
    args = Namespace(primary="gt", verifier="fake-wrong", sets="S24", answers=Path("가짜.xlsx"),
                     chunk_tokens=20_000, out=tmp_path)
    report = (run_l3_eval.run(args, answers=ans) / "report.md").read_text(encoding="utf-8")
    s24 = next(line for line in report.splitlines() if line.startswith("| S24 |"))
    assert s24.split("|")[4].strip() == "0"                                     # 틀린 PENDING 0


# ---- 같은 키 결과 중복, 같은 키 정답 중복 ----

def _res(key, status, value, unit="", hold=None, tk="t0"):
    cand = NS(value={"value": value, "unit": unit}, evidence=[NS(quote="q")], hold_code=hold)
    return NS(target_key=tk, pair_key=key, status=status, hold_code=hold, agreed=True, candidates={"m": cand})


KEY = A.answer_key("1. 1)", "outdoor_unit", "model", "=")
TASK = type("T", (), {"private": {"pages": {}, "clauses": {"1. 1)": ""}}})()


def test_duplicate_results_counted_once():
    sa = A.load(rows=ROWS, require_source=False)["S24"]
    sc = score_set(sa, [TASK], [_res(KEY, "PENDING", "XYK800AB", tk="t0"), _res(KEY, "PENDING", "XYK800AB", tk="t1"),
                                _res(KEY, "PENDING", "XYK800AB", tk="t2")], "m")
    assert sc["counter"]["맞음"] == 1 and sc["counter"]["중복 결과"] == 2
    sc = score_set(sa, [TASK], [_res(KEY, "PENDING", "XYK800AB", tk="t0"), _res(KEY, "PENDING", "XYK900AB", tk="t1")], "m")
    assert sc["counter"]["틀린 PENDING"] == 1 and sc["counter"]["맞음"] == 0     # 하나라도 틀리면 틀린 PENDING


def test_duplicate_answer_rows_not_overwritten():
    rows = ROWS + [("S24", "", "", "1. 1)", "outdoor_unit", "model", "=", "XY-K900AB", "", L3,
                    "Outdoor unit model is XY-K800AB", "시험", "", "")]
    sa = A.load(rows=rows, require_source=False)["S24"]
    sc = score_set(sa, [TASK], [_res(KEY, "PENDING", "XYK800AB")], "m")
    assert sc["counter"]["맞음"] == 1 and sc["counter"]["틀린 PENDING"] == 0 and sc["dup_rows"] == [len(rows)]


def test_duplicate_representative_row_matches_judgment():                  # 회귀 R-08, R-09
    sa = A.load(rows=ROWS, require_source=False)["S24"]
    sc = score_set(sa, [TASK], [_res(KEY, "PENDING", "XYK800AB", tk="t0"), _res(KEY, "PENDING", "XYK900AB", tk="t1")], "m")
    by_tk = {r["target_key"]: r["판정"] for r in sc["rows"]}
    assert by_tk == {"t1": "틀린 PENDING", "t0": "중복 결과(맞음)"} and "XYK900AB" in sc["wrong"][0]
    sc = score_set(sa, [TASK], [_res(KEY, "HELD", "XYK800AB", hold="AI_DISAGREE", tk="t0"),
                                _res(KEY, "PENDING", "XYK800AB", tk="t1")], "m")
    by_tk = {r["target_key"]: r["판정"] for r in sc["rows"]}
    assert by_tk == {"t1": "맞음", "t0": "중복 결과(보류:AI_DISAGREE)"}
    other = A.answer_key("1. 1)", "indoor_unit", "model", "=")                     # 정답 없는 키
    for order in (("HELD", "PENDING"), ("PENDING", "HELD")):
        res = [_res(other, st, "X1", hold="AI_DISAGREE" if st == "HELD" else None, tk=f"t{k}") for k, st in enumerate(order)]
        assert score_set(sa, [TASK], res, "m")["counter"]["정답에 없는 PENDING"] == 1, order


def test_answers_scored_with_module_normalization():                       # 1-7: 정답도 모듈 정규화
    rows = [HEAD,
            ("S26", "", "", "2. 1)", "outdoor_unit", "model", "=", "XY-K800AB", "", L3, "q", "시험", "", ""),
            ("S26", "", "", "2. 3)", "indoor_unit", "capacity_kw", "<=", "9,000", "W", L3, "q", "시험", "", ""),
            ("S26", "", "", "3. 1)", "piping", "piping_mode", "=", "reuse pipe", "", L3, "q", "시험", "", "")]
    sa = A.load(rows=rows, require_source=False)["S26"]
    task = type("T", (), {"private": {"pages": {}, "clauses": {"2. 1)": "", "2. 3)": "", "3. 1)": ""}}})()
    res = [_res(A.answer_key("2. 1)", "outdoor_unit", "model", "="), "PENDING", "XYK800AB", tk="t0"),
           _res(A.answer_key("2. 3)", "indoor_unit", "capacity_kw", "<="), "PENDING", 9.0, unit="kW", tk="t1"),
           _res(A.answer_key("3. 1)", "piping", "piping_mode", "="), "PENDING", "REUSE_PIPE", tk="t2")]
    c = score_set(sa, [task], res, "m")["counter"]
    assert c["맞음"] == 3 and c["틀린 PENDING"] == 0


# ---- 실제 호출 함수 (가짜 클라이언트, 네트워크 없음) ----

def _task():
    return AITask(role="L3", target_key="spec:x:0", parts=[Part(kind="text", text="본문")],
                  source=Evidence(kind="PDF", document_id=uuid4(), location={"clause_no": "1.", "page": 1}),
                  affects_output=True, private={})


def test_callers_use_p0_module():
    from l3_eval import callers as C
    assert C.MODULE is MODULE and MODULE.prompt_version == "l3-v7" and not hasattr(C, "PROFILES")


def test_anthropic_caller_thinking_off_and_failed_raw():
    """Haiku 호출은 thinking을 끄고, max_tokens 끊김이면 원래 응답을 FAILED_RAW에 남긴다."""
    from l3_eval import callers as C
    seen = {}

    class Msgs:
        def create(self, **kw):
            seen.update(kw)
            return NS(stop_reason="max_tokens", usage=NS(input_tokens=10, output_tokens=4096),
                      content=[NS(type="thinking"), NS(type="text", text='{"task":"SPEC_RULES","rules":[{"clau')])

    n = len(C.FAILED_RAW)
    assert C.anthropic_caller(client=NS(messages=Msgs()))(_task(), "claude-haiku-5-5") is None
    assert seen["thinking"] == {"type": "disabled"} and seen["max_tokens"] == C.L3_MAX_TOKENS
    assert seen["system"] == MODULE.system_prompt and seen["output_config"]["format"]["schema"] == MODULE.schema
    raw = C.FAILED_RAW[n]
    assert raw["error"] == "stop_reason=max_tokens" and raw["raw"].startswith("[블록 thinking,text]")
    del C.FAILED_RAW[n:], C.CALL_LOG[-1:]


def test_openai_caller_and_router_send_p0_prompt(monkeypatch):
    from l3_eval import callers as C
    seen = {}

    class Resp:
        def create(self, **kw):
            seen.update(kw)
            return NS(status="completed", usage=NS(input_tokens=1, output_tokens=1), output_text='{"task":"SPEC_RULES","rules":[]}')

    assert C.openai_caller(client=NS(responses=Resp()))(_task(), "gpt-6-luna") == {"task": "SPEC_RULES", "rules": []}
    assert seen["instructions"] == MODULE.system_prompt and seen["text"]["format"]["schema"] == MODULE.schema
    item_enum = seen["text"]["format"]["schema"]["properties"]["rules"]["items"]["properties"]["item"]["enum"]
    assert item_enum == ["outdoor_unit", "indoor_unit", "piping", "other"] and seen["store"] is False
    got = {}
    monkeypatch.setattr(C, "anthropic_caller", lambda client=None, module=None: got.setdefault("m", module) and (lambda t, m: None))
    C.make_router({}, {}, MODULE)(_task(), "claude-haiku-5-5")
    assert got["m"] is MODULE
    del C.CALL_LOG[-1:]
