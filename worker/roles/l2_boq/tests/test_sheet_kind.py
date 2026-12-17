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
    assert [s["sheet"] for s in task.private["sheets"]] == ["부하B", "반례"]
    assert task.target_key == f"sheetkind:{DOC}:0" and task.source.location == {"sheet": "부하B", "cell": "A1"}
    assert "시트 1/2 '부하B'" in task.parts[0].text and "[1행] A1: 구 분 | B1: 실 명" in task.parts[0].text
    assert MODULE.prepare(ctx, doc.model_copy(update={"extension": "xls"})) == []


def test_five_ambiguous_sheets_make_two_tasks(tmp_path):
    ctx, doc = _ctx(tmp_path, {f"시트{i}": LOAD_B for i in range(5)})
    assert [len(t.private["sheets"]) for t in MODULE.prepare(ctx, doc)] == [4, 1]


def test_부하_칸이_없는_내역은_시트_판단_없이_읽는다(tmp_path):
    ctx, doc = _ctx(tmp_path, {"내역": [["품명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]]})
    assert MODULE.prepare(ctx, doc) == []
    task, = L2.prepare(ctx, doc)
    assert task.private["sheet"] == "내역"


@pytest.mark.parametrize("rows", [[["품명", "규격", "단위", "수량", "호실", "면적", "냉방부하"], *MIXED[1:]], MIXED])
def test_부하_칸이_섞인_내역은_E1에_보내되_부하표_답으로_빼지_않는다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"내역": rows})
    task, = MODULE.prepare(ctx, doc)                     # 장비 선정 칸과 모양으로 가를 수 없어 바로 읽지 않는다
    assert task.private["sheets"][0]["has_boq"]
    result, = _run(task, answer("내역", "LOAD_CALC", ("F1", "면적"), ("G1", "냉방부하")))
    assert decide([task], [result])[0]["decision"] == "HOLD"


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
    (LOAD_B + [["※ 비고", "명칭 기준", "단위(계산식)", "수량 산출"]], True),          # ※ 칸만 빼고 본다 ('※ 지급자재 | 품명 | ...' 장비표)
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


# PR 89 검토 1: 부하 머리글 바로 아랫줄의 장비 선정 칸 (면적, 부하 열은 비어 있다)
SELECTION = [["호실", "면적", "냉방부하", "장비 선정"], [None, None, None, "장비명", "단위", "수량", "모델명"],
             ["101호", 30, 5000, "실내기", "대", 1, "XQ100AB01"]]


def test_부하_머리글_아래_선정_칸은_바로_읽지_않고_부하표_답을_받는다(tmp_path):
    ctx, doc = _ctx(tmp_path, {"부하": SELECTION})
    task, = MODULE.prepare(ctx, doc)                                   # L2가 바로 읽지 않고 E1에 보낸다
    assert not task.private["sheets"][0]["has_boq"]
    result, = _run(task, answer("부하", "LOAD_CALC", ("B1", "면적"), ("C1", "냉방부하")))
    assert result.hold_code is None and decide([task], [result])[0]["decision"] == "SKIP"


@pytest.mark.parametrize("rows", [
    [SELECTION[0], [None, None, None, "(실내기 기준)"], *SELECTION[1:]],                       # 사이에 안내 줄
    [SELECTION[0], [None, "(㎡)", "(kW)", "장비명", "단위", "수량", "모델명"], SELECTION[2]],    # 면적, 부하 아래 단위 줄
    [SELECTION[0], [None, None, None, "실내기"], *SELECTION[1:]],                              # 세 줄 머리글
    [SELECTION[0], [None, "(평)", "산정", "장비명", "단위", "수량", "모델명"], SELECTION[2]],   # 부하 열 아래 계산 단위 칸
])
def test_선정_칸_변형도_바로_읽지_않고_부하표_답을_받는다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)                                   # 선정 수량을 내역으로 바로 세지 않는다
    assert not task.private["sheets"][0]["has_boq"]
    result, = _run(task, answer("부하", "LOAD_CALC", ("B1", "면적"), ("C1", "냉방부하")))
    assert decide([task], [result])[0]["decision"] == "SKIP"


@pytest.mark.parametrize("rows, cells", [
    ([["장비 내역서", None, None, None, None, None, "면적 30㎡", "냉방부하 5kW"],                     # 제목 줄의 면적, 부하
      ["품명", "규격", "단위", "수량", "단가", "금액"], ["실내기", "XQ100AB01", "대", 2, 100, 200]], ("G1", "H1")),
    ([["공사명", "냉난방기 설치", None, None, "연면적", "1,200㎡", "냉방부하", "150kW"],               # 개요 줄
      ["품명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]], ("E1", "G1")),
    ([["명칭", "규격", "호실", "면적", "냉방부하", "설치"], [None] * 5 + ["단위", "수량"],            # 두 줄 내역 머리글
      ["실내기", "XQ100AB01", "101", 30, 5000, "대", 2]], ("D1", "E1")),
    ([["연면적: 1,200㎡", "냉방부하: 150kW"], ["번호", "구분", "품명", "규격", "단위", "수량", "단가", "금액"],   # 왼쪽 개요 줄
      [1, "기계", "실내기", "XQ100AB01", "대", 2, 100, 200]], ("A1", "B1")),
    ([["연면적", "1,200㎡", "냉방부하", "150kW"], ["순번", "층별", "공종", "품명", "규격", "단위", "수량", "단가", "금액"],
      [1, "1층", "기계", "실내기", "XQ100AB01", "대", 2, 100, 200]], ("A1", "C1")),
    ([["면적 30㎡", "냉방부하 5kW"], ["공종", "구분", "품명", "규격", "단위", "수량", "단가", "금액"],          # 오른쪽 내역표
      ["냉방", "신설", "실내기", "XQ100AB01", "대", 2, 100, 200]], ("A1", "B1")),
    ([["연면적 1200㎡", "냉방부하 150kW"], ["기기", "형식", "수량", "금액"], ["실내기", "XQ100AB01", 2, 200]], ("A1", "B1")),
    ([["면적 30㎡", "냉방부하 5kW"], ["품명"], [None, "규격", "단위", "수량", "단가", "금액"],                # 품명 한 칸 두 줄 머리글
      ["실내기", "XQ100AB01", "대", 2, 100, 200]], ("A1", "B1")),
])
def test_면적_부하_아래의_내역_머리글은_선정_칸이_아니다(tmp_path, rows, cells):
    ctx, doc = _ctx(tmp_path, {"내역": rows})
    task, = MODULE.prepare(ctx, doc)
    assert task.private["sheets"][0]["has_boq"]
    result, = _run(task, answer("내역", "LOAD_CALC", (cells[0], "면적"), (cells[1], "부하")))
    assert decide([task], [result])[0]["decision"] == "HOLD"           # 부하표 답으로 내역을 빼지 않는다


# PR 89 검토 3: 알려진 부하표 데이터 아래의 합계 줄과 비고 줄은 새 장비표가 아니다
@pytest.mark.parametrize("extra", [
    ["선정 수량 합계", 1], ["※ 수량은 선정 근거"], ["합계", None, None, None, None, 2], ["기기 합계", "수량", 2],
    ["형식별 소계", "대수", 2], ["기기 합계", "총 수량", 2], ["기기", "선정 수량 계(대)", 1], ["기기 합계", "총 수량"],
    ["비고", "※ 수량은 선정 근거"],
])
def test_부하표_아래_합계와_비고_줄은_새_표가_아니다(tmp_path, extra):
    ctx, doc = _ctx(tmp_path, {"부하": KNOWN + [extra]})
    assert MODULE.prepare(ctx, doc) == []                             # 알려진 부하표로 빼고 E1을 부르지 않는다


@pytest.mark.parametrize("extra", [["비고", "기기 선정 기준", "수량 확인"]])
def test_첫_칸이_비고인_줄은_장비표일_수_있어_e1에_묻는다(tmp_path, extra):
    ctx, doc = _ctx(tmp_path, {"부하": KNOWN + [extra]})              # '비고 | 기기 | 형식 | 수량' 장비표와 가를 수 없다
    task, = MODULE.prepare(ctx, doc)
    result, = _run(task, answer("부하", "LOAD_CALC", ("C1", "면적"), ("D1", "냉방적용부하")))
    assert decide([task], [result])[0]["decision"] == "HOLD"          # 안전한 쪽: 부하표로 빼지 않고 보류


# 부하표 아래의 진짜 장비표는 머리글 낱말이 낯설어도 놓치지 않는다 (놓치면 시트 전체가 빠진다)
@pytest.mark.parametrize("table", [
    [["장비", "사양", "수량"], ["실내기", "XQ100AB01", 2]],
    [["장비", "MODEL", "QTY"], ["실내기", "XQ100AB01", 2]],
    [["기기", "형식", "합계수량"], ["실내기", "XQ100AB01", 2]],
    [["기기", "형식", "수량", "※ 지급자재"], ["실내기", "XQ100AB01", 2]],
    [["구분", "수량"], ["실내기", 2]],
    [["기기", "모델명", "신설"], [None, None, "수량", "비고"], ["실내기", "XQ100AB01", 2]],         # 두 줄 머리글
    [["품명", "규격", "설치"], [None, None, "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]],
    [["(아래는 별도 장비)"], ["기기", "모델명", "수량"], ["실외기", "XQ900AB01", 1]],               # 사이에 안내 줄
])
def test_부하표_아래_장비표는_머리글이_낯설어도_e1에_보낸다(tmp_path, table):
    ctx, doc = _ctx(tmp_path, {"혼합": KNOWN + table})
    task, = MODULE.prepare(ctx, doc)
    assert task.private["sheets"][0]["has_boq"]                       # E1이 부하표라고 답해도 빼지 않는다


@pytest.mark.parametrize("rows", [
    KNOWN + [["장비", "형식", "1층 수량", "2층 수량"], ["실내기", "XQ100AB01", 1, 2]],               # 숫자로 시작하는 머리글
    KNOWN + [["장비", "형식", "수량", "합계"], ["실내기", "XQ100AB01", 2, 2]],                       # 오른쪽 합계 열
    KNOWN + [KNOWN[2]] * 6 + [["장비", "형식", "수량", "단가", "합계금액"], ["실내기", "XQ100AB01", 2, 100, 200]],  # 9행 이후
    [["구분", "호실명", "면적(㎡)", "설계조건", None, "실내기"],                                     # 두 줄로 나뉜 면적, 부하 머리글
     [None, None, None, "냉방부하", "난방부하", "모델명", "수량"], ["1층", "사무실", 30, 5000, 6000, "XQ100AB01", 2],
     ["장비", "형식", "수량"], ["실외기", "XQ900AB01", 1]],
    KNOWN + [["합계", None, "총면적 30㎡", "총부하 5000W"], ["장비", "형식", "수량"], ["실외기", "XQ900AB01", 1]],   # 요약 줄
    KNOWN + [["장비", "형식", "냉방부하(kW)", "수량"], ["실외기", "XQ900AB01", 29, 1]],              # 장비표의 부하 열
    [["구분", "장비", "형식", "수량"], ["신설", "실외기", "XQ900AB01", 1]] + KNOWN,                   # 부하표 위의 장비표
    KNOWN + [["기기", "형식", "2차 수량"], ["실내기", "XQ100AB01", 2]],
    KNOWN + [["기기", "형식", "신설 수량", "이설 수량", "합계"], ["실내기", "XQ100AB01", 2, 0, 2]],
    KNOWN + [["비고", "기기", "형식", "수량"], ["신설", "실내기", "XQ100AB01", 2]],                    # 첫 열이 비고
    KNOWN + [["장비", "사양", "수량", "적용면적"], ["실내기", "XQ100AB01", 2, 30]],                    # 적용면적 열
    KNOWN[:2] + [["1층", "사무실", "약 30㎡", "약 5000W", "XQ100AB01", 2], ["기기", "형식", "수량"],     # 글자로 시작하는 부하 데이터
                 ["실내기", "XQ100AB01", 2]],
    [["호실", "면적"], [None, "㎡", "냉방부하"], ["101호", 30, 5000], ["기기", "형식", "수량"], ["실내기", "XQ100AB01", 2]],
])
def test_부하표와_함께_있는_장비표는_시트를_통째로_빼지_않는다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"혼합": rows})
    task, = MODULE.prepare(ctx, doc)                                  # 알려진 부하표로 빼지 않고 E1에 묻는다
    assert task.private["sheets"][0]["has_boq"]


M = "XQ100AB01"
EQUIP = [["기기", "형식", "수량"], ["실외기", "XQ900AB01", 1]]


# PR 89 v8 검토 반례: 부하표 머리글 영역 밖이나 선정 칸이 아닌 수량 머리글 줄은 모두 장비표로 지킨다
@pytest.mark.parametrize("rows", [
    KNOWN + [["냉방부하별 장비 내역"]] + EQUIP,                                                    # 부하 낱말 제목 줄
    KNOWN + [["※ 부하 계산은 참고용"]] + EQUIP,
    [["냉난방 부하 검토 및 장비 현황"], ["구분", "장비", "형식", "수량"], ["신설", "실외기", "XQ900AB01", 1]] + KNOWN,
    KNOWN + [["합계 수량", "기기", "형식"], [2, "실내기", M]],                                    # 첫 칸이 합계 수량
    KNOWN + [["품명", "규격", "설치"], [None, None, "단위", "수량", "적용면적", "냉방부하", "금액"],   # 두 줄 내역 머리글
             ["실내기", M, "대", 2, 30, 5000, 200]],
    [["품명", "규격", "설계조건", None, "설치", None, "공사비"],
     [None, None, "면적", "냉방부하", "단위", "수량", "단가", "금액"], ["실내기", M, 30, 5000, "대", 2, 100, 200]],
    [["호실", "면적", "냉방부하"], ["101호", "미정", "별도"], []] + EQUIP,                           # 숫자 없는 부하 데이터
    [["호실", "면적", "냉방부하"], ["101호", "면적 30㎡", "부하 5kW"], []] + EQUIP,
    [["호실", "면적", "냉방부하"], ["101호", "미정", "별도"], [], ["추가 장비 내역"],               # 빈 행 뒤 오른쪽 장비표
     [None] * 3 + ["품명", "규격", "단위", "수량"], [None] * 3 + ["실내기", M, "대", 2]],
    KNOWN[:2] + [["1층", "사무실", None, None, M, 1]] * 10                                         # 늦은 오른쪽 장비표
    + [[None] * 4 + ["품명", "규격", "단위", "수량"], [None] * 4 + ["실내기", M, "대", 2]],
    KNOWN + [["장비", "형식", "수량", "적용면적", "냉방부하"], ["실내기", M, 2, 30, 5000]],         # 장비표의 면적, 부하 열
    KNOWN + [["장비", "형식", "냉방부하", "신설"], [None, None, "(kW)", "수량"], ["실외기", "XQ900AB01", 29, 1]],
    [["장비", "형식", "단위", "수량", "단가", "금액", "면적", "냉방부하"], ["실내기", M, "대", 2, 100, 200, 30, 5000]],
    KNOWN + [["기기", "형식", "수량", 2025, 2026], ["실내기", M, 2, 1, 1]],                          # 숫자 머리글 칸
    KNOWN + [["장비", "형식", "6kW", "10kW", "수량"], ["실내기", "4WAY", 2, 1, 3]],
    KNOWN + [["※ 지급자재", "기기", "형식", "수량"], ["신설", "실내기", M, 2]],                     # 첫 칸이 ※
    KNOWN + [["※ 지급자재", "품명", "규격", "단위", "수량", "금액"], [None, "실내기", M, "대", 2, 200]],
    [["구분", "호실명", "면적", None, "냉방부하", None, "실내기"],                                   # 병합 칸 아래 글자 데이터
     [None, None, "구분", "㎡", "구분", "W", "모델명", "수량"], ["1층", "사무실", "전용", 30, "냉방", 5000, M, 2]] + EQUIP,
    [["호실별 냉방부하", "전용면적 기준"], ["번호", "구분", "품명", "규격", "단위", "수량"],          # 제목 칸의 호실
     [1, "기계", "실내기", M, "대", 2]],
    [["호실별 냉방부하 기준 장비 내역서"], ["구분", "품명", "규격", "단위", "수량"], ["신설", "실내기", M, "대", 2],
     ["전용면적", "1,200㎡"]],
    [["구분", "호실", "면적", "냉방부하", "장비 선정"], ["기기", "형식", None, None, "수량"], ["실내기", M, None, None, 2]],
    [["공사개요", "연면적", "냉방부하"], ["품명"], [None, "규격", "단위", "수량", "단가", "금액"], ["실내기", M, "대", 2, 100, 200]],
])
def test_선정_칸이_아닌_수량_머리글은_장비표로_지킨다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"혼합": rows})
    task, = MODULE.prepare(ctx, doc)                                  # 알려진 부하표로 빼지 않고 E1에 묻는다
    assert task.private["sheets"][0]["has_boq"]                       # E1이 부하표라고 답해도 빼지 않는다


@pytest.mark.parametrize("rows, cells", [
    ([["호실", "면적(㎡)", "열량", None, "장비 선정"],                                                # 두 줄로 나뉜 면적, 부하
      [None, None, "냉방부하", "난방부하", "장비명", "단위", "수량", "모델명"],
      ["101호", 30, 5000, 6000, "실내기", "대", 1, "XQ100AB01"]], (("B1", "면적"), ("C2", "냉방부하"))),
    ([["호실", "면적", None, "장비 선정"], [None, "㎡", "냉방부하"], [None, None, None, "장비명", "단위", "수량", "모델명"],
      ["101호", 30, 5000, "실내기", "대", 1, "XQ100AB01"]], (("B1", "면적"), ("C2", "냉방부하"))),
])
def test_두_줄_부하_머리글의_선정_칸도_부하표_답을_받는다(tmp_path, rows, cells):
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    task, = MODULE.prepare(ctx, doc)
    assert not task.private["sheets"][0]["has_boq"]
    result, = _run(task, answer("부하", "LOAD_CALC", *cells))
    assert decide([task], [result])[0]["decision"] == "SKIP"


@pytest.mark.parametrize("rows", [
    [["구분", "호실 현황", None, None, "장비 선정"], [None, "실명", "면적", "냉방부하", "장비명", "단위", "수량", "모델명"],
     ["1층", "101호", 30, 5000, "실내기", "대", 1, "XQ100AB01"]],                                   # 묶음 제목 아래 한 줄 머리글
    [["규모", "냉방부하", "장비 선정"], ["바닥면적", None, "장비명", "단위", "수량"], ["30", 5000, "실내기", "대", 1]],
])
def test_부하_칸이_있는_선정표는_바로_읽지_않는다(tmp_path, rows):
    ctx, doc = _ctx(tmp_path, {"부하": rows})
    assert len(MODULE.prepare(ctx, doc)) == 1                         # 선정 수량을 내역으로 바로 세지 않고 E1에 묻는다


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
