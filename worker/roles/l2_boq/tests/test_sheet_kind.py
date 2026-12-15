"""E1 시트 종류 판단 모듈과 L2의 시트 결정 반영. 외부 모델을 부르지 않는다 (가짜 응답)."""
import sys
from pathlib import Path
from uuid import uuid4

import openpyxl
import pytest

APP = Path(__file__).resolve().parents[4]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from worker.roles.contract import AIResult, DocumentRef, RoleInputError, schema_violations  # noqa: E402
from worker.roles.l2_boq import checks, sheet_kind  # noqa: E402
from worker.roles.l2_boq.module import MODULE as L2  # noqa: E402
from worker.roles.l2_boq.sheet_kind import MODULE, decide  # noqa: E402
from worker.roles.testing import FakeContext, run_task  # noqa: E402

DOC = uuid4()
BOQ = [["품 명", "규 격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]]
KNOWN = [["구분", "호 실 명", "면적", "냉방적용부하", "실 내 기"], [None] * 4 + ["모 델 명", "수량"],
         ["1층", "사무실", 30, 5000, "XQ100AB01", 2]]                                     # 알려진 모양 C2
# 표본 B형 머리글 (낱말만 옮김). 실명,실면적,부하량 옆에 선정 칸 형식,수량,규격
LOAD_B = [["구 분", "실 명", "실면적", "건물선정 부하량", "형식", "수량", "규 격"],
          ["1층", "강의실", 30, 5000, "벽걸이", 2, "XQ100AB01"]]
# 리뷰 반례: 호실,면적,냉방부하가 있어도 품목마다 단위와 수량을 적은 내역표
MIXED = [["자재명", "모델명", "단위(대)", "수량", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", "대", 2, "101", 30, 5000]]
NO_UNIT = [["자재명", "모델명", "형식", "수량", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", "벽걸이", 2, "101", 30, 5000]]
# 표본 C형 머리글 (PART). 실명 열이 PART라 알려진 모양이 아니다
LOAD_C = [["층", "PART", "면적", None, "건물선정 부하량", "실내기", None, "실외기"],
          [None] * 5 + ["모델명", "수량", "모델명", "수량"], ["1층", "강의실", 30, None, 5000, "XQ100AB01", 2, "XQ900AB01", 1]]
SHEETS = {"부하B": LOAD_B, "반례": NO_UNIT, "부하C": LOAD_C,
          "단위부하": [["실명", "면적", "단 위 부하 (W)", "규격"], ["강의실", 30, 100, "XQ100AB01"]]}


def _ctx(tmp_path, sheets, decisions=None):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    f = tmp_path / "boq.xlsx"
    wb.save(f)
    doc = DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx")
    return FakeContext(paths={DOC: f}, decisions={DOC: decisions} if decisions else None), doc


def answer(sheet, kind, *evidence):
    return {"sheet": sheet, "kind": kind, "evidence": [{"cell": c, "text": t} for c, t in evidence], "reason": ""}


def _run(task, *answers):
    return run_task(MODULE, task, lambda t, m: {"task": "SHEET_KIND", "sheets": list(answers)}, "haiku")


def test_schema_is_inside_contract_subset():
    assert schema_violations(MODULE.schema) == []
    assert MODULE.role == "E1" and MODULE.prompt_version == "e1-sheet-v1"


def test_only_ambiguous_sheets_become_tasks(tmp_path):
    ctx, doc = _ctx(tmp_path, {"내역": BOQ, "부하": KNOWN, "부하B": LOAD_B, "반례": MIXED, "단가대비표": LOAD_B})
    task, = MODULE.prepare(ctx, doc)
    assert [s["sheet"] for s in task.private["sheets"]] == ["부하B"]
    assert task.target_key == f"sheetkind:{DOC}:0" and task.source.location == {"sheet": "부하B", "cell": "A1"}
    assert "시트 1/1 '부하B'" in task.parts[0].text and "[1행] A1: 구 분 | B1: 실 명" in task.parts[0].text
    assert MODULE.prepare(ctx, doc.model_copy(update={"extension": "xls"})) == []


def test_five_ambiguous_sheets_make_two_tasks(tmp_path):
    ctx, doc = _ctx(tmp_path, {f"시트{i}": LOAD_B for i in range(5)})
    assert [len(t.private["sheets"]) for t in MODULE.prepare(ctx, doc)] == [4, 1]


@pytest.mark.parametrize("rows", [
    [["품명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]],
    [["품명", "규격", "단위", "수량", "호실", "면적", "냉방부하"], *MIXED[1:]],
    MIXED,
])
def test_분명한_내역은_시트_판단_없이_읽는다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"내역": rows})
    assert MODULE.prepare(ctx, doc) == []
    task, = L2.prepare(ctx, doc)
    assert task.private["sheet"] == "내역"


@pytest.mark.parametrize("rows", [
    [["실명", "면적", "부하"]] + [["101호", 30, 5000]] * 7 + [["품명", "규격", "단위", "수량"], BOQ[1]],
    LOAD_B + [["비고"]] * 12 + BOQ,
    LOAD_B + [LOAD_B[1]] * 18 + [["장비명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]],   # 아래쪽 집계표
])
def test_늦은_내역_머리글은_E1에_보내되_제외하지_못한다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"혼합": rows})
    task, = MODULE.prepare(ctx, doc)                       # L2 머리글 후보 밖이라 바로 읽지 않는다
    assert task.private["sheets"][0]["has_boq"]
    result, = _run(task, answer("혼합", "LOAD_CALC", ("C1", "면적"), ("D1", "부하")))
    assert decide([task], [result])[0]["decision"] == "HOLD"
    assert [t.private["sheet"] for t in L2.prepare(ctx, doc)] == ["혼합"]      # E1이 없으면 지금처럼 읽는다


@pytest.mark.parametrize("rows, has_boq", [
    ([["부하계산표", "단위", "kcal/h"]] + LOAD_B, False),                             # 단위 범례 한 칸
    (LOAD_B + [["※ 비고", "명칭 기준", "단위(계산식)", "수량 산출"]], False),         # 비고 행
    ([["공종명: 기계설비공사"]] + LOAD_B + [LOAD_B[1]] * 6 + [["기기", "형식", "수량"], ["실내기", "XQ100AB01", 2]], True),
])
def test_제목과_범례와_비고는_내역_머리글이_아니다(tmp_path, rows, has_boq):
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)
    sheet = task.private["sheets"][0]
    assert sheet["has_boq"] is has_boq
    if has_boq:
        assert {len(rows) - 1, len(rows)} <= sheet["rows"].keys()      # 뒤쪽 장비표 머리글과 다음 행을 보낸다


@pytest.mark.parametrize("rows", [
    [["호실", "면적", "냉방부하", "장비 내역"], [], ["기기", "모델명", "수량"], ["실내기", "XQ100AB01", 2]],   # 가운데 빈 행
])
def test_빈_행_아래_장비표는_통째로_제외하지_않는다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"혼합": rows})
    task, = MODULE.prepare(ctx, doc)
    assert task.private["sheets"][0]["has_boq"]


@pytest.mark.parametrize("rows", [
    [["호실명", "면적", "냉방부하", "실내기"], ["모델명", "수량"], ["사무실", 30, 5000, "XQ100AB01", 2]],
    [["호실", "면적", "부하", "장비"], ["실내기"], ["모델명", "수량"], ["101호", 30, 5000, "XQ100AB01", 2]],
])
def test_두세_줄_선정표는_그대로_제외한다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"부하": rows, "내역": BOQ})
    assert MODULE.prepare(ctx, doc) == []
    assert [t.private["sheet"] for t in L2.prepare(ctx, doc)] == ["내역"]


def test_규격과_수량만으로_부하표_제외를_막지_않는다(tmp_path):
    rows = [["구분", "실명", "실면적", "건물선정부하량", "형식", "수량", "규격"], LOAD_B[1]]
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)
    result, = _run(task, answer("부하", "LOAD_CALC", ("C1", "실면적"), ("D1", "건물선정부하량")))
    assert decide([task], [result])[0]["decision"] == "SKIP"


@pytest.mark.parametrize("rows, cells", [
    (NO_UNIT, ("F1", "G1")),
    ([KNOWN[0], KNOWN[2], ["기기", "모델명", "수량"], ["실내기", "XQ100AB01", 2]], ("C1", "D1")),
])
def test_내역_머리글이_있으면_부하_근거만으로_제외하지_않는다(tmp_path, rows, cells):
    ctx, doc = _ctx(tmp_path, {"혼합": rows})
    task, = MODULE.prepare(ctx, doc)
    result, = _run(task, answer("혼합", "LOAD_CALC", (cells[0], "면적"), (cells[1], "부하")))
    assert result.hold_code == "AI_NO_EVIDENCE"
    assert decide([task], [result])[0]["decision"] == "HOLD"


def test_기기와_대수는_내역_근거다(tmp_path):
    rows = [["기기", "형식", "대수", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", 2, "101", 30, 5000]]
    ctx, doc = _ctx(tmp_path, {"내역": rows})
    task, = MODULE.prepare(ctx, doc)
    result, = _run(task, answer("내역", "BOQ", ("A1", "기기"), ("C1", "대수")))
    assert decide([task], [result])[0]["decision"] == "READ"
    boq, = L2.prepare(ctx, doc)
    cols = checks.norm_columns({"item": "A", "spec": "B", "qty": "C"})
    assert checks.check_columns(cols, boq.private["cells"], boq.private["header_rows"])[0] is None


@pytest.mark.parametrize("label, decision", [("대수", "READ"), ("예정수량", "READ"), ("개수", "READ"),
                                             ("세대수", "HOLD"), ("수량당 단가", "HOLD"), ("금액(수량×단가)", "HOLD")])
def test_수량_근거는_내역서와_같이_검사한다(tmp_path, label, decision):
    rows = [["구분", "호실", "면적", "부하", "모델명", label], ["1층", "101", 30, 5000, "XQ100AB01", 2]]
    ctx, doc = _ctx(tmp_path, {"내역": rows})
    task, = MODULE.prepare(ctx, doc)
    result, = _run(task, answer("내역", "BOQ", ("F1", label)))
    assert decide([task], [result])[0]["decision"] == decision


@pytest.mark.parametrize("n", [9, 12])
def test_늦은_부하_머리글과_다음_행을_보낸다(tmp_path, n):
    ctx, doc = _ctx(tmp_path, {"부하": [["안내"]] * (n - 1) + LOAD_B})
    task, = MODULE.prepare(ctx, doc)
    assert f"C{n}: 실면적" in task.parts[0].text and f"B{n+1}: 강의실" in task.parts[0].text
    result, = _run(task, answer("부하", "LOAD_CALC", (f"C{n}", "면적"), (f"D{n}", "부하")))
    assert decide([task], [result])[0]["decision"] == "SKIP"


def test_공사개요_뒤의_부하표는_제외할_수_있다(tmp_path):
    rows = [["공사개요"]] * 8 + [["실명", "면적", "부하", "형식", "수량"], ["101호", 30, 5000, "벽걸이", 2]]
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)
    assert "A10: 101호" in task.parts[0].text
    result, = _run(task, answer("부하", "LOAD_CALC", ("B9", "면적"), ("C9", "부하")))
    assert decide([task], [result])[0]["decision"] == "SKIP"


@pytest.mark.parametrize("table, cell", [(NO_UNIT, "D9"), ([["기기", "형식", "수량"], ["실내기", "XQ100AB01", 2]], "C9")])
def test_앞쪽_부하표와_뒤쪽_장비표를_함께_보낸다(tmp_path, table, cell):
    ctx, doc = _ctx(tmp_path, {"혼합": LOAD_B + [LOAD_B[1]] * 6 + table})
    task, = MODULE.prepare(ctx, doc)
    sent = task.private["sheets"][0]["rows"]
    assert {1, 2, 9, 10} <= sent.keys() and len(sent) <= sheet_kind.SENT_ROWS
    result, = _run(task, answer("혼합", "BOQ", (cell, "수량")))
    assert decide([task], [result])[0]["decision"] == "READ"
    result, = _run(task, answer("혼합", "LOAD_CALC", ("C1", "면적"), ("D1", "부하")))
    assert decide([task], [result])[0]["decision"] == "HOLD"


def test_면적과_부하가_다른_행에_있어도_둘_다_보낸다(tmp_path):
    rows = [["안내"]] * 8 + [["면적"], [30], [], ["설계부하"], [5000]]
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)
    sent = task.private["sheets"][0]["rows"]
    assert {9, 10, 12, 13} <= sent.keys() and len(sent) <= sheet_kind.SENT_ROWS


def test_sent_rows_and_cells_are_cut(tmp_path):
    long_row = [f"칸{i}" + "가" * 50 for i in range(45)]
    rows = LOAD_B[:1] + [long_row] + [[f"{r}행", 1] for r in range(3, 12)]
    ctx, doc = _ctx(tmp_path, {"부하B": rows})
    sent = MODULE.prepare(ctx, doc)[0].private["sheets"][0]["rows"]
    assert list(sent) == list(range(1, 9))                          # 머리글 후보 5행과 그 아래 3행
    assert len(sent[2]) == 40 and all(len(t) == 40 for t in sent[2].values())


@pytest.mark.parametrize("sheet, reply, code, decision", [
    ("부하B", answer("부하B", "LOAD_CALC", ("B1", "실 명"), ("C1", "실면적"), ("D1", "부하량")), None, "SKIP"),
    ("반례", answer("반례", "BOQ", ("A1", "자재명"), ("C1", "형식"), ("D1", "수량")), None, "READ"),
    ("부하C", answer("부하C", "LOAD_CALC", ("B1", "PART"), ("C1", "면적"), ("E1", "부하량")), None, "SKIP"),
    ("부하B", answer("부하B", "LOAD_CALC", ("B1", "실명"), ("C1", "실면적"), ("D1", "부하량")), None, "SKIP"),   # 공백을 지우고 비교
    ("부하B", answer("부하B", "LOAD_CALC", ("D1", "부하량")), "AI_NO_EVIDENCE", "HOLD"),              # 면적 칸이 근거에 없음
    ("부하B", answer("부하B", "LOAD_CALC", *[("C1", "실면적"), ("D1", "부하량")] * 4), "AI_NO_EVIDENCE", "HOLD"),   # 근거 7칸 이상
    ("반례", answer("반례", "BOQ", ("Z9", "수량")), "AI_NO_EVIDENCE", "HOLD"),                       # 보내지 않은 칸
    ("반례", answer("반례", "BOQ", ("D1", "단위")), "AI_NO_EVIDENCE", "HOLD"),                       # 그 칸에 없는 글자
    ("반례", answer("반례", "BOQ", ("D1", "수")), "AI_NO_EVIDENCE", "HOLD"),                         # 한 글자 근거
    ("반례", answer("반례", "BOQ", ("E1", "호실")), "AI_NO_EVIDENCE", "HOLD"),                       # 품목,단위,수량 칸이 없음
    ("단위부하", answer("단위부하", "BOQ", ("C1", "단 위")), "AI_NO_EVIDENCE", "HOLD"),               # '단위부하'는 단위 칸이 아니다
    ("반례", answer("반례", "UNSURE"), "AI_UNREADABLE", "HOLD"),
    ("반례", answer("다른 시트", "BOQ", ("A1", "자재명")), "AI_NO_RESPONSE", "HOLD"),                 # 답에 그 시트가 없음
])
def test_postprocess_checks(tmp_path, sheet, reply, code, decision):
    ctx, doc = _ctx(tmp_path, {sheet: SHEETS[sheet]})
    task, = MODULE.prepare(ctx, doc)
    result, = _run(task, reply)
    assert (result.pair_key, result.hold_code) == (f"sheetkind:{sheet}", code)
    cand = result.candidates["haiku"]
    assert cand.value["decision"] == decision and cand.evidence[0].location == {"sheet": sheet, "cell": "A1"}
    assert len(cand.evidence) == (1 if code else 4)


def test_room_and_area_in_one_cell_still_count_as_area(tmp_path):
    rows = [["구분", "호실 면적", "냉방부하", "규격"], ["1층", 30, 5000, "XQ100AB01"]]
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)                                             # 부하 신호가 있어 E1에 보낸다
    result, = _run(task, answer("부하", "LOAD_CALC", ("B1", "호실 면적"), ("C1", "냉방부하")))
    assert result.hold_code is None and result.candidates["haiku"].value["decision"] == "SKIP"


def test_names_equal_after_normalizing_are_matched_exactly(tmp_path):
    ctx, doc = _ctx(tmp_path, {"시험Ａ": NO_UNIT, "시험A": NO_UNIT})                # 전각과 반각 이름
    task, = MODULE.prepare(ctx, doc)
    results = _run(task, answer("시험A", "BOQ", ("A1", "자재명")))
    assert {r.pair_key: r.hold_code for r in results} == {"sheetkind:시험Ａ": "AI_NO_RESPONSE", "sheetkind:시험A": None}


def test_first_answer_wins_and_unsent_sheet_answers_are_dropped(tmp_path):
    ctx, doc = _ctx(tmp_path, {"반례": NO_UNIT})
    task, = MODULE.prepare(ctx, doc)
    results = _run(task, answer("남의 시트", "BOQ", ("A1", "자재명")), answer(" 반례 ", "UNSURE"),
                   answer("반례", "BOQ", ("A1", "자재명")))
    assert [(r.pair_key, r.hold_code) for r in results] == [("sheetkind:반례", "AI_UNREADABLE")]


def _held(target_key):
    return AIResult(role="E1", target_key=target_key, pair_key=None, status="HELD", hold_code="AI_BUDGET", candidates={},
                    agreed=None, source=None, calls=[])


def test_decide_holds_whole_task_without_response_or_budget(tmp_path):
    ctx, doc = _ctx(tmp_path, {f"시트{i}": LOAD_B for i in range(6)})
    tasks = MODULE.prepare(ctx, doc)
    failed = run_task(MODULE, tasks[0], lambda t, m: {"task": "다른 일"}, "haiku")      # 형식 오류 두 번
    out = decide(tasks, failed + [_held(tasks[1].target_key)])                       # 둘째 작업은 상한에 걸림
    assert {i: (s["decision"], s["hold_code"]) for i, s in out.items()} == {
        **{i: ("HOLD", "AI_NO_RESPONSE") for i in range(4)}, 4: ("HOLD", "AI_BUDGET"), 5: ("HOLD", "AI_BUDGET")}
    assert out[5]["evidence"][0].location == {"sheet": "시트5", "cell": "A1"}
    assert {s["hold_code"] for s in decide(tasks, [_held("E1")]).values()} == {"AI_BUDGET"}   # 첫 작업 전에 예산이 끝남


def test_decide_keeps_passed_decision(tmp_path):
    ctx, doc = _ctx(tmp_path, {"부하B": LOAD_B})
    tasks = MODULE.prepare(ctx, doc)
    reply = answer("부하B", "LOAD_CALC", ("C1", "실면적"), ("D1", "부하량"))
    sheet, = decide(tasks, _run(tasks[0], reply)).values()
    assert (sheet["decision"], sheet["hold_code"], sheet["evidence"][1].quote) == ("SKIP", None, "실면적")


@pytest.mark.parametrize("decisions, sheets", [
    (None, ["내역", "반례"]),                                    # 결정 없음: 알려진 모양만 건너뜀
    ({1: "READ", 2: "SKIP"}, ["내역", "부하"]),                   # READ면 부하표 모양이어도 읽는다
    ({2: "HOLD"}, ["내역"]),
])
def test_l2_follows_sheet_decisions(tmp_path, decisions, sheets):
    ctx, doc = _ctx(tmp_path, {"내역": BOQ, "부하": KNOWN, "반례": MIXED}, decisions)
    assert [t.private["sheet"] for t in L2.prepare(ctx, doc)] == sheets


def test_l2_without_remaining_sheet_is_empty(tmp_path):
    ctx, doc = _ctx(tmp_path, {"부하": KNOWN, "반례": MIXED}, {1: "SKIP"})
    with pytest.raises(RoleInputError) as e:
        L2.prepare(ctx, doc)
    assert e.value.code == "EMPTY"


def test_cap_constants_fit_design():
    assert (sheet_kind.SHEETS_PER_TASK, sheet_kind.MAX_CALLS, sheet_kind.SENT_ROWS) == (4, 3, 8)
