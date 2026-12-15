"""L2 계약 1.2 (BOQ_MAP) 단위 시험. 모델, 네트워크 없음. 시험용 엑셀은 openpyxl로 만든다.

기준: AI 설계 v0.8 11.4 '계약 1.2' L2 행.
"""
import json
import re
import sys
from pathlib import Path
from uuid import uuid4

import openpyxl
import pytest

APP = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(APP))

from worker.roles import registry  # noqa: E402
from worker.roles.contract import DocumentRef, RoleInputError, RoleLimits, schema_violations  # noqa: E402
from worker.roles.l2_boq import checks  # noqa: E402
from worker.roles.l2_boq.module import MODULE, ROWS_PER_TASK, columns_conflict, equipment_count  # noqa: E402
from worker.roles.testing import FakeContext, run_task  # noqa: E402

DOC = uuid4()

HEAD = [["공사명 : 시험관 냉난방 개선"], ["품 명", "규 격", "단위", "수량", "재료비"], [None, None, None, None, "단가"]]
BODY = [["1. 장비비"], ["천장형 실내기", "ZX-100A", "대", 4], ["실외기", "ZX-900B", "대", "1,200"],
        ["실내기 설치", "천장형", "대", 4], ["동관", "15.88mm", "m", 60.000000001], ["리모컨", "유선", "개", "별도"],
        [None, "규격만", "대", 1], ["소계"]]


def _xlsx(tmp_path, sheets: dict[str, list[list]], name="boq.xlsx") -> Path:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    f = tmp_path / name
    wb.save(f)
    return f


def _prep(tmp_path, sheets=None):
    f = _xlsx(tmp_path, sheets or {"내역서": HEAD + BODY})
    ctx = FakeContext(paths={DOC: f}, role_limits=RoleLimits())
    doc = DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx", revision_label=None)
    return ctx, doc, MODULE.prepare(ctx, doc)


def reply(cols=None, rows=None):
    return {"task": "BOQ_MAP", "columns": cols or {"item": "A", "spec": "B", "unit": "C", "qty": "D"},
            "rows": rows if rows is not None else [
                {"row": 4, "class": "SECTION", "kind": "NONE"},
                {"row": 5, "class": "ITEM", "kind": "EQUIPMENT"},
                {"row": 6, "class": "ITEM", "kind": "EQUIPMENT"},
                {"row": 7, "class": "ITEM", "kind": "OTHER"},
                {"row": 8, "class": "ITEM", "kind": "PIPE"},
                {"row": 11, "class": "SUBTOTAL", "kind": "NONE"}]}


def _by_row(cands):
    return {c.value.get("row", "COLUMNS"): c for c in cands}


def _check_tasks(tasks, ctx, doc):
    """작업마다 역할과 입력 조각이 있고 시스템 프롬프트를 더한 입력이 한도 안이며 키가 겹치지 않는다.
    같은 문서로 다시 만들면 같은 작업이 나온다(G6)."""
    keys = [t.target_key for t in tasks]
    assert tasks and len(keys) == len(set(keys))
    limit = ctx.limits().max_prompt_tokens
    for t in tasks:
        assert t.role == MODULE.role and t.parts and all(p.kind == "text" and p.text for p in t.parts)
        assert ctx.count_tokens(MODULE.system_prompt) + sum(ctx.count_tokens(p.text) for p in t.parts) <= limit
    assert [t.model_dump() for t in tasks] == [t.model_dump() for t in MODULE.prepare(ctx, doc)]


def _check_module(ctx, docs):
    """엔진이 이 모듈을 L2로 등록하고 문서마다 대상 역할이며 작업이 계약을 지킨다."""
    assert type(registry.discover()["L2"]) is type(MODULE)
    for doc in docs:
        assert doc.role in MODULE.document_roles
        _check_tasks(MODULE.prepare(ctx, doc), ctx, doc)


# ---- 모듈 설정 ----

def test_module_contract_1_2():
    assert MODULE.role == "L2" and MODULE.contract_version == "1.2" and MODULE.prompt_version == "l2-v5"
    assert MODULE.document_roles == ("BOQ",) and MODULE.allow_empty is False
    assert schema_violations(MODULE.schema) == []
    rows = MODULE.schema["properties"]["rows"]["items"]["properties"]
    assert rows["class"]["enum"] == list(checks.ROW_CLASSES)
    assert rows["kind"]["enum"] == [*checks.ROW_KINDS, checks.NO_KIND]
    assert list(MODULE.schema["properties"]["columns"]["properties"]) == list(checks.COLUMN_ROLES)


# ---- prepare ----

def test_prepare_header_and_chunks(tmp_path):
    many = HEAD + [["1. 장비비"]] + [[f"품목 {i}", "규격", "대", i] for i in range(1, 120)]
    ctx, doc, tasks = _prep(tmp_path, {"내역서": many})
    n_rows = len(many)
    assert len(tasks) == -(-n_rows // ROWS_PER_TASK) == 3
    assert [t.target_key for t in tasks] == [f"boq:{DOC}:0:{k}" for k in range(3)]
    for t in tasks:
        assert len(t.private["header_rows"]) == 5 and t.private["header_rows"] == [1, 2, 3, 4, 5]
        assert len(t.private["rows"]) <= ROWS_PER_TASK and "머리글 후보 행:" in t.parts[0].text
        assert t.source.kind == "XLSX" and t.source.location == {"sheet": "내역서", "cell": f"A{t.private['rows'][0]}"}
    assert "[2행] A2: 품 명 | B2: 규 격 | C2: 단위 | D2: 수량" in tasks[2].parts[0].text      # 머리글은 묶음마다
    _check_tasks(tasks, ctx, doc)


def test_prepare_xlsx_only(tmp_path):
    f = _xlsx(tmp_path, {"내역서": HEAD + BODY})
    for ext in ("xls", "csv", "pdf"):
        with pytest.raises(RoleInputError) as e:
            MODULE.prepare(FakeContext(paths={DOC: f}), DocumentRef(id=DOC, role="BOQ", file_name=f"b.{ext}", extension=ext, revision_label=None))
        assert e.value.code == "UNSUPPORTED_FORMAT"
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(RoleInputError) as e:
        MODULE.prepare(FakeContext(paths={DOC: bad}), DocumentRef(id=DOC, role="BOQ", file_name=bad.name, extension="xlsx", revision_label=None))
    assert e.value.code == "PARSE_FAILED"
    empty = _xlsx(tmp_path, {"빈 시트": []}, "empty.xlsx")
    with pytest.raises(RoleInputError) as e:
        MODULE.prepare(FakeContext(paths={DOC: empty}), DocumentRef(id=DOC, role="BOQ", file_name=empty.name, extension="xlsx", revision_label=None))
    assert e.value.code == "EMPTY"


def test_prepare_rejects_whitespace_sheet_name(tmp_path):
    with pytest.raises(RoleInputError) as error:
        _prep(tmp_path, {"   ": HEAD + BODY})
    assert error.value.code == "PARSE_FAILED"


# ---- postprocess: 정상 ----

def test_postprocess_reads_qty_from_cells(tmp_path):
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply()))
    assert c["COLUMNS"].hold_code is None and c["COLUMNS"].value == {
        "type": "COLUMNS", "sheet": "내역서", "item": "A", "spec": "B", "unit": "C", "qty": "D"}
    assert c["COLUMNS"].evidence[0].location == {"sheet": "내역서", "cell": "A2"} and c["COLUMNS"].evidence[0].quote == "품 명"
    assert c[5].value == {"type": "ROW", "sheet": "내역서", "row": 5, "class": "ITEM", "kind": "EQUIPMENT",
                          "item": "천장형 실내기", "spec": "ZX-100A", "unit": "대", "qty": 4.0}
    assert c[5].evidence[0].location == {"sheet": "내역서", "cell": "D5"} and c[5].evidence[0].quote == "4"
    assert c[6].value["qty"] == 1200.0                                         # 글자 '1,200'
    assert c[8].value["qty"] == pytest.approx(60.0)                            # 부동소수 찌꺼기
    assert c[4].value["kind"] is None and c[11].value["kind"] is None          # SECTION, SUBTOTAL: NONE → null
    assert all(x.hold_code is None for x in c.values())


def test_row_evidence_cell_by_class(tmp_path):                                # 1-5: SECTION, SUBTOTAL은 품명 열 셀
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply()))
    assert c[4].evidence[0].location == {"sheet": "내역서", "cell": "A4"} and c[4].evidence[0].quote == "1. 장비비"
    assert c[11].evidence[0].location == {"sheet": "내역서", "cell": "A11"} and c[11].evidence[0].quote == "소계"
    assert c[5].evidence[0].location == {"sheet": "내역서", "cell": "D5"} and c[5].evidence[0].quote == "4"   # ITEM은 수량 열
    assert c[8].evidence[0].location["cell"] == "D8"
    # 품명 열이 A가 아니어도 그 열을 가리킨다 (B열 품명 시트)
    shifted = [["공사명"], ["번호", "품 명", "단위", "수량"], [None, "1. 장비비"], [1, "실외기", "대", 2], [None, "소계"]]
    _, _, (t2,) = _prep(tmp_path, {"내역서": shifted})
    c2 = _by_row(MODULE.postprocess(t2, reply(cols={"item": "B", "spec": "", "unit": "C", "qty": "D"}, rows=[
        {"row": 3, "class": "SECTION", "kind": "NONE"}, {"row": 4, "class": "ITEM", "kind": "EQUIPMENT"},
        {"row": 5, "class": "SUBTOTAL", "kind": "NONE"}])))
    assert [c2[r].evidence[0].location["cell"] for r in (3, 4, 5)] == ["B3", "D4", "B5"]
    assert c2[3].evidence[0].quote == "1. 장비비" and c2[5].evidence[0].quote == "소계"


def test_number_text_non_finite():                                            # 1-3: inf 입력 크래시
    from worker.roles.l2_boq import sheets
    assert sheets.number_text(float("inf")) == "" and sheets.number_text(float("-inf")) == ""
    assert sheets.number_text(float("nan")) == ""
    assert sheets.number_text(2.5) == "2.5" and sheets.number_text(3) == "3" and sheets.number_text(4.0) == "4"


def test_section_kind_forced_null(tmp_path):
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply(rows=[{"row": 4, "class": "SECTION", "kind": "EQUIPMENT"}])))
    assert c[4].value["kind"] is None and c[4].hold_code is None


# ---- G2, G3 ----

def test_columns_header_row_skips_title(tmp_path):                           # G2: 공사명 줄(1행)이 아니라 머리글 행(2행)
    _, _, (t,) = _prep(tmp_path)
    assert checks.check_columns(checks.norm_columns(reply()["columns"]), t.private["cells"], t.private["header_rows"])[2] == 2
    # 공사명 줄에만 글자가 있는 열(E1은 없음, A1만)을 품명으로 고르고 수량 열이 그 행에 없으면 머리글 행을 못 찾음
    out = MODULE.postprocess(t, reply(cols={"item": "A", "spec": "", "unit": "", "qty": "F"}))
    assert all(x.hold_code == "AI_NO_EVIDENCE" for x in out)


MERGED_BODY = [["1. 장비비"], ["1.1 실내기"], ["천장형 실내기", "ZX-100A", "대", 4], ["동관", "15.88mm", "m", 60], ["소계"]]


def _merged_header_xlsx(tmp_path, body=None, name="merged.xlsx", qty_label="수량") -> Path:
    """한국 공공 내역서식 2줄 병합 머리글: A2:A3='품명', B2:B3='규격', C2:F2='내역' 아래 C3 단위, D3 수량, E3 단가, F3 금액.
    openpyxl은 병합 영역의 왼쪽 위 칸에만 값을 두므로 A3, B3, D2는 빈 칸으로 읽힌다.
    기본 본문은 4, 5행이 공종 제목이라 머리글 후보 5행(1~5행)에 품목 행이 없다 (수정 전 코드가 AI_NO_EVIDENCE로 보류하던 모양)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "내역서"
    ws["A1"] = "공사명 : 시험관 냉난방 개선"
    ws["A2"], ws["B2"], ws["C2"] = "품명", "규격", "내역"
    ws["C3"], ws["D3"], ws["E3"], ws["F3"] = "단위", qty_label, "단가", "금액"
    for rng in ("A2:A3", "B2:B3", "C2:F2"):
        ws.merge_cells(rng)
    for r in (body or MERGED_BODY):
        ws.append(r)
    f = tmp_path / name
    wb.save(f)
    return f


def test_columns_two_line_merged_header(tmp_path):                            # 1-1: 2줄 병합 머리글 (G2)
    f = _merged_header_xlsx(tmp_path)
    ctx = FakeContext(paths={DOC: f}, role_limits=RoleLimits())
    (t,) = MODULE.prepare(ctx, DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx", revision_label=None))
    cells = t.private["cells"]
    assert "A3" not in cells and "D2" not in cells and cells["D3"] == "수량"     # 병합 칸은 빈 칸으로 읽힘 (재현 조건)
    cols = checks.norm_columns({"item": "A", "spec": "B", "unit": "C", "qty": "D"})
    assert checks.header_row(cols, cells, t.private["header_rows"]) == 2       # 1행 공사명 줄이 아니라 2행
    assert checks.check_columns(cols, cells, t.private["header_rows"]) == (None, "", 2)
    out = _by_row(MODULE.postprocess(t, reply(cols=cols, rows=[
        {"row": 4, "class": "SECTION", "kind": "NONE"}, {"row": 5, "class": "SECTION", "kind": "NONE"},
        {"row": 6, "class": "ITEM", "kind": "EQUIPMENT"}, {"row": 7, "class": "ITEM", "kind": "PIPE"},
        {"row": 8, "class": "SUBTOTAL", "kind": "NONE"}])))
    assert all(x.hold_code is None for x in out.values()), {k: x.hold_code for k, x in out.items()}
    assert out["COLUMNS"].evidence[0].location["cell"] == "A2" and out["COLUMNS"].evidence[0].quote == "품명"
    assert out[6].value["qty"] == 4.0


def test_merged_header_with_item_row_in_candidates(tmp_path):                 # 1-1 보강: 후보 5행 안에 품목 행
    """1행 공사명 / 2~3행 병합 머리글 / 4행 공종 / 5행 품목(수량 4). 5행(1순위)과 4행+D5(2순위)는 수량 칸이 숫자라 머리글이 아님."""
    body = [["1. 장비비"], ["천장형 실내기", "ZX-100A", "대", 4], ["동관", "15.88mm", "m", 60], ["소계"]]
    f = _merged_header_xlsx(tmp_path, body, "merged_item5.xlsx")
    (t,) = MODULE.prepare(FakeContext(paths={DOC: f}, role_limits=RoleLimits()),
                          DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx", revision_label=None))
    cells, header = t.private["cells"], t.private["header_rows"]
    assert header == [1, 2, 3, 4, 5] and cells["A5"] == "천장형 실내기" and cells["D5"] == "4"   # 품목 행이 후보 안에
    cols = checks.norm_columns({"item": "A", "spec": "B", "unit": "C", "qty": "D"})
    assert checks.header_row(cols, cells, header) == 2                          # 5행, 4행이 아니라 2행
    assert checks.check_columns(cols, cells, header) == (None, "", 2)
    out = _by_row(MODULE.postprocess(t, reply(cols=cols, rows=[
        {"row": 4, "class": "SECTION", "kind": "NONE"}, {"row": 5, "class": "ITEM", "kind": "EQUIPMENT"},
        {"row": 6, "class": "ITEM", "kind": "PIPE"}, {"row": 7, "class": "SUBTOTAL", "kind": "NONE"}])))
    assert all(x.hold_code is None for x in out.values()), {k: x.hold_code for k, x in out.items()}
    assert out["COLUMNS"].evidence[0].location["cell"] == "A2" and out["COLUMNS"].evidence[0].quote == "품명"
    assert out[5].value["qty"] == 4.0 and out[5].evidence[0].location["cell"] == "D5"


def _prep_file(f: Path):
    (t,) = MODULE.prepare(FakeContext(paths={DOC: f}, role_limits=RoleLimits()),
                          DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx", revision_label=None))
    return t


def test_merged_header_beats_text_qty_item_row(tmp_path):                     # 0순위: 수량 머리글 단어 우선
    """1행 공사명 / 2~3행 병합 품명, 수량 / 4행 공종 / 5행 리모컨 수량 '별도'. 5행이 아니라 2행이 머리글."""
    body = [["1. 장비비"], ["리모컨", "유선", "개", "별도"], ["천장형 실내기", "ZX-100A", "대", 4], ["소계"]]
    t = _prep_file(_merged_header_xlsx(tmp_path, body, "merged_remote.xlsx"))
    cells, header = t.private["cells"], t.private["header_rows"]
    assert header == [1, 2, 3, 4, 5] and cells["A5"] == "리모컨" and cells["D5"] == "별도" and "D2" not in cells
    cols = checks.norm_columns({"item": "A", "spec": "B", "unit": "C", "qty": "D"})
    assert checks.header_row(cols, cells, header) == 2
    assert checks.check_columns(cols, cells, header) == (None, "", 2)
    out = _by_row(MODULE.postprocess(t, reply(cols=cols, rows=[
        {"row": 4, "class": "SECTION", "kind": "NONE"}, {"row": 5, "class": "ITEM", "kind": "OTHER"},
        {"row": 6, "class": "ITEM", "kind": "EQUIPMENT"}, {"row": 7, "class": "SUBTOTAL", "kind": "NONE"}])))
    assert all(x.hold_code is None for x in out.values()), {k: x.hold_code for k, x in out.items()}
    assert out["COLUMNS"].evidence[0].location["cell"] == "A2" and out["COLUMNS"].evidence[0].quote == "품명"
    assert out[5].value["qty"] is None and out[6].value["qty"] == 4.0          # '별도'는 숫자 아님 (OTHER라 보류 안 함)


@pytest.mark.parametrize("label", ["수량", "물량", "Q'TY", "qty", "Quantity", "수 량", "수량(대)"])
def test_is_qty_header_words(label):
    assert checks.is_qty_header(label)


@pytest.mark.parametrize("label", ["대수", "개수", "단위", "", "별도", "4"])
def test_is_qty_header_rejects(label):
    assert not checks.is_qty_header(label)


@pytest.mark.parametrize("merged", [False, True])
def test_qty_header_outside_words_falls_back(tmp_path, merged):              # 0순위 밖 '대수'도 기존 폴백으로 통과
    if merged:      # 1행 공사명 / 2~3행 병합, D3 '대수' / 4, 5행 공종 → 2순위 폴백
        t = _prep_file(_merged_header_xlsx(tmp_path, name="merged_daesu.xlsx", qty_label="대수"))
        rows = [{"row": 4, "class": "SECTION", "kind": "NONE"}, {"row": 6, "class": "ITEM", "kind": "EQUIPMENT"}]
        item_row, qty = 6, 4.0
    else:           # 1행 공사명 / 2행 한 줄 머리글 D2 '대수' → 1순위 폴백
        sheet = [["공사명 : 시험관"], ["품 명", "규 격", "단위", "대수"], ["1. 장비비"], ["실외기", "ZX-900B", "대", 2], ["소계"]]
        _, _, (t,) = _prep(tmp_path, {"내역서": sheet})
        rows = [{"row": 3, "class": "SECTION", "kind": "NONE"}, {"row": 4, "class": "ITEM", "kind": "EQUIPMENT"}]
        item_row, qty = 4, 2.0
    cells, header = t.private["cells"], t.private["header_rows"]
    assert not any(checks.is_qty_header(cells.get(f"D{r}", "")) for r in header)   # 0순위로는 못 찾는 시트
    cols = checks.norm_columns({"item": "A", "spec": "B", "unit": "C", "qty": "D"})
    assert checks.header_row(cols, cells, header) == 2
    assert checks.check_columns(cols, cells, header) == (None, "", 2)
    out = _by_row(MODULE.postprocess(t, reply(cols=cols, rows=rows)))
    assert all(x.hold_code is None for x in out.values()), {k: x.hold_code for k, x in out.items()}
    assert out[item_row].value["qty"] == qty


def test_header_row_skips_numeric_qty_rows():                                 # 1-1 보강: 숫자 수량 칸은 머리글 아님
    cols = checks.norm_columns({"item": "A", "qty": "D"})
    # 머리글이 후보에 없고 공종, 품목 행만 있으면 1순위(5행 품목)도 2순위(4행 공종 + D5 '4')도 고르지 않는다
    assert checks.header_row(cols, {"A1": "공사명", "A4": "1. 장비비", "A5": "실내기", "D5": "4"}, [1, 2, 3, 4, 5]) is None
    assert checks.header_row(cols, {"A4": "1. 장비비", "A5": "실내기", "D5": "1,200"}, [4, 5]) is None   # 글자 숫자
    # 한계: 수량 머리글 단어(0순위)가 후보에 없을 때만, 수량 칸이 글자('별도')인 품목 행이 폴백 1순위로 잡힌다
    # (진짜 '수량' 머리글이 있으면 0순위가 먼저 잡는다 → test_merged_header_beats_text_qty_item_row)
    assert checks.header_row(cols, {"A4": "1. 장비비", "A5": "실내기", "D5": "별도"}, [4, 5]) == 5


def test_header_row_prefers_same_row_over_title(tmp_path):                    # 1-1: 1순위가 있으면 2순위를 보지 않음
    cells = {"A1": "공사명 : 시험관", "A2": "품 명", "D2": "수량", "A3": "천장형 실내기", "D3": "4"}
    cols = checks.norm_columns({"item": "A", "qty": "D"})
    assert checks.header_row(cols, cells, [1, 2, 3]) == 2
    # 제목 줄(1행)만 품명 열에 글자가 있고 아래 행에도 수량 머리글이 없으면 2순위로도 1행을 고르지 않는다
    assert checks.header_row(cols, {"A1": "공사명 : 시험관", "A3": "품명"}, [1, 2, 3]) is None


def test_columns_header_missing_holds_all(tmp_path):                         # G2
    _, _, (t,) = _prep(tmp_path)
    out = MODULE.postprocess(t, reply(cols={"item": "A", "spec": "B", "unit": "C", "qty": "H"}))
    assert all(x.hold_code == "AI_NO_EVIDENCE" for x in out)                    # 열 대응 보류 → 행도 보류


@pytest.mark.parametrize("cols", [
    {"item": "A", "spec": "B", "unit": "C", "qty": ""},                       # 수량 열 없음
    {"item": "", "spec": "B", "unit": "C", "qty": "D"},                       # 품명 열 없음
    {"item": "A", "spec": "B", "unit": "C", "qty": "A"},                      # 수량 열이 품명 열과 겹침
    {"item": "A", "spec": "B", "unit": "C", "qty": "4"},                      # 열 문자가 아님
])
def test_columns_g3(tmp_path, cols):
    _, _, (t,) = _prep(tmp_path)
    out = MODULE.postprocess(t, reply(cols=cols))
    assert all(x.hold_code == "AI_OUT_OF_DOMAIN" for x in out)


@pytest.mark.parametrize("cols", [
    {"item": "A", "spec": "A", "unit": "C", "qty": "D"},                       # 품명 = 규격
    {"item": "A", "spec": "B", "unit": "A", "qty": "D"},                       # 품명 = 단위
    {"item": "A", "spec": "B", "unit": "B", "qty": "D"},                       # 규격 = 단위
    {"item": "A", "spec": "A", "unit": "A", "qty": "D"},                       # 재현 사례 (전에는 hold_code None)
])
def test_columns_duplicate_roles_held(tmp_path, cols):                        # 1-4: 역할 열 중복 (G3)
    _, _, (t,) = _prep(tmp_path)
    code, note, _ = checks.check_columns(checks.norm_columns(cols), t.private["cells"], t.private["header_rows"])
    assert code == "AI_OUT_OF_DOMAIN" and "겹침" in note
    assert all(x.hold_code == "AI_OUT_OF_DOMAIN" for x in MODULE.postprocess(t, reply(cols=cols)))


def test_columns_lowercase_and_spaces_normalized(tmp_path):
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply(cols={"item": " a", "spec": "b ", "unit": "c", "qty": "d"})))
    assert c["COLUMNS"].hold_code is None and c["COLUMNS"].value["qty"] == "D"


@pytest.mark.parametrize("row,cls,kind,code", [
    (7, "ITEM", "NONE", "AI_OUT_OF_DOMAIN"),                                  # ITEM에 kind 없음
    (9, "ITEM", "EQUIPMENT", "AI_OUT_OF_DOMAIN"),                             # 장비 수량 '별도' (숫자 아님)
    (10, "ITEM", "OTHER", "AI_OUT_OF_DOMAIN"),                                # 품명 칸 빔
    (99, "ITEM", "OTHER", "AI_NO_EVIDENCE"),                                  # 이 묶음에 없는 행
])
def test_row_checks(tmp_path, row, cls, kind, code):
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply(rows=[{"row": row, "class": cls, "kind": kind}])))
    assert c[row].hold_code == code and c["COLUMNS"].hold_code is None


@pytest.mark.parametrize("item_col, row, held_key", [("A", 1048577, "ROW|1048577"), ("XFE", 5, "COLUMNS")])
def test_out_of_range_cell_is_held(tmp_path, item_col, row, held_key):
    _, _, (task,) = _prep(tmp_path)
    response = reply(cols={**reply()["columns"], "item": item_col},
                     rows=[{"row": row, "class": "ITEM", "kind": "EQUIPMENT"}])
    results = {r.pair_key: r for r in run_task(MODULE, task, lambda _task, _model: response, "test")}
    result = results[f"내역서|{held_key}"]
    assert result.status == "HELD" and result.hold_code == "AI_NO_EVIDENCE"
    assert result.candidates["test"].evidence[0].location["cell"] == "A1"


def test_negative_qty(tmp_path):                                              # 공제 행 (S25 정답 -912)
    neg = HEAD + [["1. 장비비"], ["고재 공제", "철거품", "m", -912], ["실외기", "ZX-900B", "대", "-1"]]
    _, _, (t,) = _prep(tmp_path, {"내역서": neg})
    c = _by_row(MODULE.postprocess(t, reply(rows=[{"row": 5, "class": "ITEM", "kind": "OTHER"},
                                                  {"row": 6, "class": "ITEM", "kind": "EQUIPMENT"}])))
    assert c[5].hold_code is None and c[5].value["qty"] == -912.0                  # 원본 그대로
    assert c[6].hold_code == "AI_OUT_OF_DOMAIN" and c[6].value["qty"] == -1.0      # 장비 음수는 보류
    assert checks.parse_qty(None, "nan") is None and checks.parse_qty(float("inf"), "") is None


def test_non_equipment_text_qty_kept_as_none(tmp_path):
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply(rows=[{"row": 9, "class": "ITEM", "kind": "OTHER"}])))
    assert c[9].hold_code is None and c[9].value["qty"] is None


def test_non_qty_sheet_skipped_in_prepare(tmp_path):
    sheets = {
        "원가계산서": HEAD + BODY,
        "공종별 집계표": HEAD + BODY,
        "집계표": HEAD + BODY,
        "일위대가": HEAD + BODY,
        "일위대가목록": HEAD + BODY,
        "단가대비표": HEAD + BODY,
        "내역서": HEAD + BODY,
        "장비수량집계": HEAD + BODY,
        "물량집계": HEAD + BODY,
    }
    _, _, tasks = _prep(tmp_path, sheets)
    by_sheet = {t.private["sheet"]: t for t in tasks}
    # 일위대가, 단가대비, 원가계산, 집계표는 prepare에서 작업 제외. 장비수량집계, 물량집계는 정상 포함
    assert set(by_sheet) == {"내역서", "장비수량집계", "물량집계"}
    for t in by_sheet.values():
        assert all(x.hold_code is None for x in MODULE.postprocess(t, reply()))
    # 모든 시트가 단가나 집계표뿐이면 EMPTY
    with pytest.raises(RoleInputError) as e:
        _prep(tmp_path, {"원가계산서": HEAD + BODY, "집계표": HEAD + BODY})
    assert e.value.code == "EMPTY"


LOAD = [["공사명 : 시험관"], ["구분", "호 실 명", "면적", "냉방적용부하", "실 내 기 선 정"],
        [None, None, None, None, "모 델 명", "수량"], ["1층", "사무실", 30, 5000, "XQ100AB01", 2]]


@pytest.mark.parametrize("load", [
    LOAD,
    [LOAD[0], LOAD[1] + ["단위부하", "단위면적당 부하"], *LOAD[2:]],               # '단위'로 시작해도 단위 열이 아니다
    [["호실", "면적", "설계부하", None, "실내기 선정"], [None, None, "냉방부하", "난방부하", "모델명", "수량"],
     ["101", 30, 5000, 6000, "XQ100AB01", 2]],                                   # 아랫줄에도 부하가 있다
    [["단위(m²)", "단위(㎉/h)", "단위(kW)"], ["호실", "세대수", "면적", "냉방부하", "장비선정"], [None, None, None, None, "모델명", "대수"],
     ["101호실", 1, 50, 7.2, "모델미정", 1]],                                     # 부하 단위, 세대수, 데이터 행의 '모델'
])
def test_load_calculation_sheet_skipped_by_header(tmp_path, load):
    _, _, tasks = _prep(tmp_path, {"시트A": load, "내역서": HEAD + BODY})
    assert {t.private["sheet"] for t in tasks} == {"내역서"}
    with pytest.raises(RoleInputError) as e:
        _prep(tmp_path, {"시트A": load})
    assert e.value.code == "EMPTY"


MAY_HOLD_ITEMS = [
    [["강의실 호실별 면적과 냉방부하 개선 공사"], *HEAD[1:], *BODY],          # 제목 줄에만 있는 낱말
    [["구분", "호실명", "면적", "수량"], ["1층", "사무실", 30, 2]],          # 부하 열이 없음
    LOAD + [["품 명", "규 격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]],   # 아래에 내역표가 섞임
    LOAD + [["품명/규격", "내역"], [None, "단위", "수량"], ["실내기", "대", 2]],     # 두 줄 머리글 내역표
    LOAD + [["장비명", "규격", "대수"], ["실내기", "XQ100AB01", 2]],
    LOAD + [["자재명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]],   # 낯선 품명 표기
    [["공사명", "호실별 면적 및 냉방부하 개선공사"], ["구분", "모델", "수량"], ["실내기", "XQ100AB01", 2]],   # 두 칸 제목 줄
    LOAD + [["자재명", "내역"], ["실내기", 2]],
    LOAD + [["구분", "단위(대)"], ["실내기", 2]],
    [["기기", "모델명", "수량", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", 2, "101", 30, 5000]],   # 한 행에 모델명, 수량
    [["기기", "형식", "대수", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", 2, "101", 30, 5000]],
    [["호실", "면적", "냉방부하"], ["101", 30, 5000], ["기기", "모델명", "수량", "단가", "금액"],
     ["실내기", "XQ100AB01", 2, 10000, 20000]],                                  # 부하표 아래 장비 내역이 같은 시트에 있음
]


@pytest.mark.parametrize("rows", MAY_HOLD_ITEMS)
def test_sheet_that_may_hold_items_is_not_skipped(tmp_path, rows):
    _, _, tasks = _prep(tmp_path, {"시트A": rows})
    assert tasks


def _qty_header_code(top, bottom, item_below=None):
    """A열 품명, B열 수량의 2줄 머리글(1~2행)과 3행 품목 한 줄로 수량 열 판정을 본다."""
    cells = {"A1": "품명", "B1": top, "A2": item_below, "B2": bottom, "A3": "실내기", "B3": "1"}
    cells = {a: t for a, t in cells.items() if t}
    return checks.check_columns(checks.norm_columns({"item": "A", "qty": "B"}), cells, [1, 2, 3])[0]


@pytest.mark.parametrize("top, bottom, item_below, code", [
    ("합계", "부가세 포함 금액", None, "AI_OUT_OF_DOMAIN"), ("합계", "부가세 별도 단가", None, "AI_OUT_OF_DOMAIN"),
    ("합계", "부가세 포함 금액 합계", None, "AI_OUT_OF_DOMAIN"), ("합계", "부가세 별도 단가/대", None, "AI_OUT_OF_DOMAIN"),
    ("합계", "부가세 포함 금액(천원)", None, "AI_OUT_OF_DOMAIN"), ("합계", "부가세 포함 금액(원/대)", None, "AI_OUT_OF_DOMAIN"),
    ("합계", "부가세 별도 단가/EA", None, "AI_OUT_OF_DOMAIN"), ("합계", "금액", None, "AI_OUT_OF_DOMAIN"),
    ("합계", "금액", "구분", "AI_OUT_OF_DOMAIN"), ("합계", "금액", "규격", "AI_OUT_OF_DOMAIN"),   # 품명 아래 칸의 글자는 데이터 행의 증거가 아니다
    ("수량 및 금액", "대수", None, None), ("수량 및 금액", "개수", None, None), ("수량/금액", "대수", None, None),
    ("수량 및 금액", "수량", None, None), ("합계", "수량(단가 별도)", None, None),
    ("수량당 단가", "대수", None, "AI_OUT_OF_DOMAIN"), ("수량당 단가", "수량", None, "AI_OUT_OF_DOMAIN"),
    ("금액(수량×단가)", "수량", None, "AI_OUT_OF_DOMAIN"), ("수량당 단가", None, None, "AI_OUT_OF_DOMAIN"),
])
def test_two_line_qty_header_under_total(top, bottom, item_below, code):
    assert _qty_header_code(top, bottom, item_below) == code


@pytest.mark.parametrize("qty_cell", ["별도 견적 금액", "금액"])
def test_second_row_without_number_in_qty_cell_is_a_header(qty_cell):
    # 수량 칸이 숫자가 아니면 다른 칸에 숫자가 있어도 머리글 줄로 보고 보류한다 (안전한 쪽)
    cells = {"A1": "품명", "B1": "합계", "A2": "실내기", "B2": qty_cell, "C2": "10000", "A3": "실외기", "B3": "1"}
    assert checks.check_columns(checks.norm_columns({"item": "A", "qty": "B"}), cells, [1, 2, 3])[0] == "AI_OUT_OF_DOMAIN"


def test_room_numbers_in_second_header_row_do_not_make_it_a_data_row():
    cells = {"A1": "품명", "B1": "호실별 수량", "D1": "수량", "E1": "합계", "A2": "구분", "B2": "101", "C2": "102", "E2": "금액",
             "A3": "실내기", "B3": "1", "D3": "1", "E3": "10000"}
    cols = checks.norm_columns({"item": "A", "qty": "E"})
    assert checks.check_columns(cols, cells, [1, 2, 3])[0] == "AI_OUT_OF_DOMAIN"


def test_sheet_with_quantity_and_amount_header_is_not_skipped(tmp_path):
    rows = [["호실", "면적", "냉방부하", "기기", "수량 및 금액"], [None, None, None, None, "수량", "공급가액", "부가세"],
            ["101", 30, 5000, "실내기", 2, 20000, 2000]]
    _, _, tasks = _prep(tmp_path, {"시트A": rows})
    assert tasks


@pytest.mark.parametrize("qty_cell", ["단가별도", "별도 견적 금액"])
def test_first_data_row_value_is_not_a_header(qty_cell):
    cells = {"A1": "품명", "B1": "규격", "C1": "단위", "D1": "대수", "A2": "실내기", "D2": qty_cell}
    cols = checks.norm_columns({"item": "A", "qty": "D"})
    assert checks.check_columns(cols, cells, [1, 2])[0] is None


LOAD_TOP = [["호실", "면적", "냉방부하"], ["101", 30, 5000]]


EQUIPMENT_IN_LOAD = [
    [*LOAD_TOP, ["기기", "형식", "수량", "금액"], ["실내기", "XQ100AB01", 2, 20000]],              # 수량과 금액 칸만 (모델명 없음)
    [*LOAD_TOP, ["기기", "모델명", "수량"], ["실내기", "XQ100AB01", 2]],                          # 수량과 모델명 칸만 (금액 없음)
    [*LOAD_TOP, ["기기", "형식", "수량", "금액(수량×단가)"], ["실내기", "XQ100AB01", 2, 20000]],  # 금액 칸 안의 수량 낱말
    [["호실", "면적", "냉방부하"], ["101", 30, 5000], ["102", 31, 5100], ["103", 32, 5200], ["104", 33, 5300],
     ["기기", "모델명", "수량", "단가", "금액"], ["실내기", "XQ100AB01", 2, 10000, 20000]],       # 내역표 머리글이 6번째 행
]


@pytest.mark.parametrize("rows", EQUIPMENT_IN_LOAD)
def test_equipment_table_in_load_sheet_is_not_skipped(tmp_path, rows):
    _, _, tasks = _prep(tmp_path, {"시트A": rows})
    assert tasks


def _shape(tmp_path, rows):
    from worker.roles.l2_boq import sheets
    sh = sheets.read_xlsx(_xlsx(tmp_path, {"시트A": rows}))[0]
    header = sh.nonempty_rows()[:5]
    return checks.sheet_shape(sh.rows, header), checks.load_calculation_sheet(sh.rows, header)


SEL = [None] * 4      # 부하표 앞 네 칸 (구분,호실,면적,부하) 아래의 빈 칸
DATA = ["1층", "사무실", 30, 5000, "XQ100AB01", 2]
C4 = [*LOAD[:2], SEL + ["모 델 명", "수량", "개략금액"], DATA + [1000000]]          # C4 선정 칸의 금액 열 (E1에 맡김)
KNOWN_VARIANTS = [    # 설계 밖 제안 C2,C3,C5,C6: K1(LOAD)에서 한 군데씩 바꾼 가정 모양
    [LOAD[0], LOAD[1][:4] + ["실 내 기"], *LOAD[2:]],                                         # C2 '선정' 없는 제목
    [LOAD[0], LOAD[1][:4] + ["장비 선정"], SEL + ["실 내 기"], SEL + ["모 델 명", "수량"], DATA],   # C3 세 줄 머리글
    LOAD + [["※ 수량 및 금액은 내역서를 따름"]],                                               # C5 비고 행
    LOAD + [DATA] * 3 + LOAD[1:],                                                            # C6 두 번째 머리글이 6행 뒤
]


@pytest.mark.parametrize("rows", [LOAD, *KNOWN_VARIANTS])
def test_known_load_shapes(tmp_path, rows):
    shape, strict = _shape(tmp_path, rows)
    assert shape == "LOAD_KNOWN"
    assert strict == (rows is LOAD)      # 결정이 없을 때 쓰던 지금 규칙은 변형을 내역으로 읽는다 (그대로 둔다)


@pytest.mark.parametrize("rows", [
    [["호실", "면적", "냉방부하", "장비 내역"], ["101호", 30, 5000], ["기기", "모델명", "수량"], ["실내기", "XQ100AB01", 2]],
    [["호실", "면적", "부하", "실내기"], ["101호", 30, 5000, "벽걸이"], ["모델명", "수량"], ["XQ100AB01", 2]],
])
def test_부하_데이터_아래_장비표는_선정표가_아니다(tmp_path, rows):
    assert _shape(tmp_path, rows)[0] == "AMBIGUOUS"
    assert _prep(tmp_path, {"혼합": rows})[2]


@pytest.mark.parametrize("rows", [
    [["구 분", "실 명", "실면적", "건물선정 부하량 (kcal/h)", None, None, None, "실 내 기", None, None, None, None, "실 외 기"],
     [None] * 7 + ["형식", "수량", "규 격", "냉방능력"], ["(R/N)", None, "(m²)"] + [None] * 6 + ["모 델 명"],
     ["1층", "강의실", 30, 5000, None, None, None, "벽걸이", 2, "XQ100AB01", 7.2]],                                 # 표본 B형 머리글
    [["층", "PART", "면적", None, "건물선정 부하량", "실내기", None, "실외기"], [None] * 5 + ["모델명", "수량", "모델명", "수량"],
     ["1층", "강의실", 30, None, 5000, "XQ100AB01", 2, "XQ900AB01", 1]],                                          # 표본 C형 머리글 (PART)
    *EQUIPMENT_IN_LOAD,
    C4,
    [["호실", "면적", "부하", "실내기", None, None, "별도 내역"],                                  # 오른쪽에 금액 내역표가 붙은 부하표
     [None, None, None, "모델명", "수량", None, "모델명", "수량", "금액"], ["시험실", 2, 3, "XQ100AB01", 1, None, "XQ900AB01", 1, 3]],
])
def test_ambiguous_load_shapes(tmp_path, rows):
    assert _shape(tmp_path, rows)[0] == "AMBIGUOUS"


@pytest.mark.parametrize("rows", [HEAD + BODY, *MAY_HOLD_ITEMS, *EQUIPMENT_IN_LOAD])
def test_sheet_that_may_hold_items_is_never_known_load(tmp_path, rows):
    assert _shape(tmp_path, rows)[0] != "LOAD_KNOWN"


def test_room_and_area_in_one_cell_is_a_load_signal(tmp_path):
    assert _shape(tmp_path, [["호실 면적", "냉방부하", "규격"], [30, 5000, "XQ100AB01"]])[0] == "AMBIGUOUS"


@pytest.mark.parametrize("rows", [
    [["호실", "면적", "냉방부하", "장비 선정"], [None, None, None, 1, 2], [None, None, None, "모델명", "대수"],
     ["101호", 30, 5000, "XQ100AB01", 1]],                                                   # 선정 칸의 그룹 번호는 부하 데이터가 아니다
    [["호실", "면적", "부하", "실내기"], ["모델명", "수량"], ["101호", 30, 5000, "XQ100AB01", 2],
     ["호실", "면적", "부하", "실내기"], ["모델명", "수량"], ["102호", 30, 5000, "XQ100AB01", 1]],   # 층별로 되풀이한 머리글
])
def test_부하_데이터가_아닌_숫자_아래_선정_칸은_그대로_제외한다(tmp_path, rows):
    assert _shape(tmp_path, rows)[0] == "LOAD_KNOWN"


def test_부하_칸이_섞인_내역은_E1이_판단한다(tmp_path):
    rows = [["자재명", "모델명", "단위(대)", "수량", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", "대", 2, "101", 30, 5000]]
    assert _shape(tmp_path, rows)[0] == "AMBIGUOUS"


@pytest.mark.parametrize("rows", [HEAD + BODY, MAY_HOLD_ITEMS[0], MAY_HOLD_ITEMS[1], [["면적당 부하"], ["101", 30]]])
def test_plain_without_load_signal(tmp_path, rows):
    assert _shape(tmp_path, rows)[0] == "PLAIN"      # 제목 한 칸에 모인 낱말,부하 열 없음은 부하 신호가 아니다


def test_load_signal_only_in_front_rows(tmp_path):
    rows = [["품 명", "규 격", "단위", "수량"]] + [["실내기", "XQ100AB01", "대", 1]] * 12 + [["면적", "냉방부하"]]
    assert _shape(tmp_path, rows)[0] == "PLAIN"


def test_price_header_alone_is_not_a_quantity_label_in_load_sheet(tmp_path):
    rows = [["호실", "면적", "냉방부하", "금액(수량×단가)"], ["101", 30, 5000, 1]]
    with pytest.raises(RoleInputError) as e:
        _prep(tmp_path, {"시트A": rows})
    assert e.value.code == "EMPTY"


def test_equipment_header_past_candidate_rows_is_held_not_skipped(tmp_path):
    rows = [["호실", "면적", "냉방부하"], *(["10%d" % i, 30, 5000] for i in range(4)),
            ["기기", "모델명", "단가", "금액", "수량"], ["실내기", "XQ100AB01", 10000, 20000, 2]]
    _, _, (t,) = _prep(tmp_path, {"시트A": rows})
    cols = checks.norm_columns({"item": "A", "spec": "B", "qty": "E"})
    assert checks.check_columns(cols, t.private["cells"], t.private["header_rows"])[0] == "AI_NO_EVIDENCE"


@pytest.mark.parametrize("label, ok", [("단 가", False), ("금액", False), ("재료비", False), ("노무비", False),
                                       ("경 비", False), ("경비(원)", False), ("금액(수량×단가)", False), ("수량×단가", False),
                                       ("경비실", True), ("대수", True), ("수량(단가 별도)", True),
                                       ("수량당 단가", False), ("수량/단가", False), ("물량 금액(원)", False),
                                       ("수량(단가)", False), ("대수(단가 별도)", True), ("수량[단가 별도]", True)])
def test_price_column_is_not_quantity(tmp_path, label, ok):
    sheet = [["품 명", "규 격", "단위", "수량", label], ["실내기", "XQ100AB01", "대", 1, 10000]]
    _, _, (t,) = _prep(tmp_path, {"내역서": sheet})
    out = MODULE.postprocess(t, reply(cols={"item": "A", "spec": "B", "unit": "C", "qty": "E"},
                                      rows=[{"row": 2, "class": "ITEM", "kind": "EQUIPMENT"}]))
    assert {c.hold_code for c in out} == ({None} if ok else {"AI_OUT_OF_DOMAIN"})


@pytest.mark.parametrize("below, price", [(None, "금액"), ("품 명", "금액"), ("세부품명", "금액"), (None, "금액 합계"), (None, "단가/대"),
                                          (None, "금액(부가세 별도)")])
def test_price_column_under_merged_total_is_not_quantity(tmp_path, below, price):
    sheet = [["품 명", "규 격", "단위", "수량", "합계"], [below, None, None, None, price], ["실내기", "XQ100AB01", "대", 1, 10000]]
    _, _, (t,) = _prep(tmp_path, {"내역서": sheet})
    for qty, code in (("E", "AI_OUT_OF_DOMAIN"), ("D", None)):
        out = MODULE.postprocess(t, reply(cols={"item": "A", "spec": "B", "unit": "C", "qty": qty},
                                          rows=[{"row": 3, "class": "ITEM", "kind": "EQUIPMENT"}]))
        assert {c.hold_code for c in out} == {code}


def test_quantity_under_merged_quantity_and_price_header(tmp_path):
    sheet = [["품 명", "규 격", "단위", "수량 및 금액", None], [None, None, None, "수량", "금액"], ["실내기", "XQ100AB01", "대", 1, 10000]]
    _, _, (t,) = _prep(tmp_path, {"내역서": sheet})
    for qty, code in (("D", None), ("E", "AI_OUT_OF_DOMAIN")):
        out = MODULE.postprocess(t, reply(cols={"item": "A", "spec": "B", "unit": "C", "qty": qty},
                                          rows=[{"row": 3, "class": "ITEM", "kind": "EQUIPMENT"}]))
        assert code in {c.hold_code for c in out}, qty


@pytest.mark.parametrize("label", ["수량", "대수", "개수", "예정수량"])
def test_price_word_in_first_data_row_keeps_the_quantity_column(tmp_path, label):
    sheet = [["품 명", "규 격", "단위", label], ["동관", "15.88", "m", "단가별도"], ["실내기", "XQ100AB01", "대", 1]]
    _, _, (t,) = _prep(tmp_path, {"내역서": sheet})
    out = MODULE.postprocess(t, reply(cols={"item": "A", "spec": "B", "unit": "C", "qty": "D"},
                                      rows=[{"row": 3, "class": "ITEM", "kind": "EQUIPMENT"}]))
    assert {c.hold_code for c in out} == {None}


# ---- pair_key, 엔진 흐름 (시연: 교차 확인 끔) ----

def test_pair_key_and_single_model(tmp_path):
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply()))
    assert MODULE.pair_key(c["COLUMNS"]) == "내역서|COLUMNS" and MODULE.pair_key(c[5]) == "내역서|ROW|5"
    res = run_task(MODULE, t, lambda _t, m: reply(), "gpt-6-luna", None)
    assert len(res) == 7 and all(r.status == "PENDING" and r.agreed is None for r in res)


def test_duplicate_row_in_one_reply_held(tmp_path):
    _, _, (t,) = _prep(tmp_path)
    dup = reply(rows=[{"row": 5, "class": "ITEM", "kind": "EQUIPMENT"}, {"row": 5, "class": "ITEM", "kind": "OTHER"}])
    res = {r.pair_key: r for r in run_task(MODULE, t, lambda _t, m: dup, "gpt-6-luna", None)}
    assert res["내역서|ROW|5"].hold_code == "AI_OUT_OF_DOMAIN" and res["내역서|COLUMNS"].status == "PENDING"


def test_schema_violation_no_response(tmp_path):                              # G1 (엔진)
    _, _, (t,) = _prep(tmp_path)
    bad = reply(rows=[{"row": 5, "class": "품목", "kind": "EQUIPMENT"}])
    res = run_task(MODULE, t, lambda _t, m: bad, "gpt-6-luna", None)
    assert res and all(r.hold_code == "AI_NO_RESPONSE" for r in res)


# ---- S5가 부르는 순수 함수 ----

def test_columns_conflict_and_equipment_count(tmp_path):
    a = {"item": "A", "spec": "B", "unit": "C", "qty": "D"}
    assert not columns_conflict([a, dict(a)]) and columns_conflict([a, {**a, "qty": "E"}])
    _, _, (t,) = _prep(tmp_path)
    vals = [x.value for x in MODULE.postprocess(t, reply()) if x.hold_code is None]
    assert equipment_count(vals) == 4 + 1200                                   # ITEM∧EQUIPMENT만, 소계, 작업, 배관 제외
    vals.append({"type": "ROW", "class": "SUBTOTAL", "kind": "EQUIPMENT", "qty": 9999})
    assert equipment_count(vals) == 1204


# ---- 프롬프트 예 ----

def test_prompt_example_passes_checks():
    blocks = re.findall(r"```(?:json)?\n(.*?)```", MODULE.system_prompt, re.S)
    src, out = blocks[0], json.loads(blocks[1])
    cells, rows = {}, []
    part = src.split("분류할 행:")[1]
    for line in part.strip().splitlines():
        m = re.match(r"\[(\d+)행\] (.*)", line)
        r = int(m.group(1))
        rows.append(r)
        for cell in m.group(2).split(" | "):
            addr, text = cell.split(": ", 1)
            cells[addr] = text
    header = [int(x) for x in re.findall(r"\[(\d+)행\]", src.split("분류할 행:")[0])]
    from worker.roles.contract import AITask, Evidence, Part
    t = AITask(role="L2", target_key="boq:x:0:0", parts=[Part(kind="text", text=src)],
               source=Evidence(kind="XLSX", document_id=DOC, location={"sheet": "내역", "cell": "A1"}), affects_output=True,
               private={"sheet": "내역", "sheet_index": 0, "chunk": 0, "header_rows": header, "rows": rows,
                        "cells": cells, "raw": {}})
    res = MODULE.postprocess(t, out)
    assert all(c.hold_code is None for c in res), [(c.value, getattr(c, "note", "")) for c in res if c.hold_code]
    kinds = {c.value["row"]: c.value["kind"] for c in res if c.value["type"] == "ROW"}
    assert kinds == {4: None, 5: "EQUIPMENT", 6: "EQUIPMENT", 7: "OTHER", 8: "PIPE", 9: None}


# ---- 계약 적합성, 정식 계약 호환 ----

def test_conformance(tmp_path):
    ctx, doc, _ = _prep(tmp_path)
    _check_module(ctx, [doc])


def test_candidate_without_note_field(tmp_path, monkeypatch):
    from pydantic import BaseModel, ConfigDict
    from worker.roles.contract import Evidence as Ev
    from worker.roles.l2_boq import module as M

    class StrictCandidate(BaseModel):
        model_config = ConfigDict(extra="forbid")
        value: dict
        raw: dict
        evidence: list[Ev]
        hold_code: str | None = None

    monkeypatch.setattr(M, "Candidate", StrictCandidate)
    monkeypatch.setattr(M, "HAS_NOTE", False)
    _, _, (t,) = _prep(tmp_path)
    out = MODULE.postprocess(t, reply(rows=[{"row": 9, "class": "ITEM", "kind": "EQUIPMENT"}]))
    assert all(isinstance(x, StrictCandidate) for x in out) and out[1].hold_code == "AI_OUT_OF_DOMAIN"



# ---- 2026-11-30 R2R3 1단계 선행 수정 회귀 (2-1 ~ 2-5) ----

A1 = re.compile(r"^[A-Z]{1,3}[1-9]\d*$")


def _task_cells(tmp_path, rows, name="g2.xlsx"):
    f = _xlsx(tmp_path, {"내역서": rows}, name)
    (t,) = MODULE.prepare(FakeContext(paths={DOC: f}, role_limits=RoleLimits()),
                          DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx", revision_label=None))
    return t


def test_title_row_not_joined_with_header_below(tmp_path):                 # 2-1 재현 1: 잘못된 품명 열
    rows = [["공사명 : 시험관"], [None, "품명", "규격", "단위", "수량"], [None, "실외기", "ZX-900B", "대", 2],
            [None, "실내기", "ZX-100A", "대", 4]]
    t = _task_cells(tmp_path, rows)
    cols = checks.norm_columns({"item": "A", "spec": "", "unit": "", "qty": "E"})
    code, _, _ = checks.check_columns(cols, t.private["cells"], t.private["header_rows"])
    assert code == "AI_NO_EVIDENCE"
    out = MODULE.postprocess(t, reply(cols=cols, rows=[{"row": 3, "class": "ITEM", "kind": "EQUIPMENT"}]))
    assert all(x.hold_code == "AI_NO_EVIDENCE" for x in out)
    ok = checks.norm_columns({"item": "B", "spec": "C", "unit": "D", "qty": "E"})       # 바른 대응은 통과
    assert checks.check_columns(ok, t.private["cells"], t.private["header_rows"]) == (None, "", 2)


def test_single_line_header_does_not_read_data_row(tmp_path):               # 2-1 재현 2: 머리글 없는 열
    rows = [["공사명 : 시험관"], ["품명", "규격", "단위", "수량"], ["실외기", "ZX-900B", "대", 2, "1,500,000"]]
    t = _task_cells(tmp_path, rows)
    cells, header = t.private["cells"], t.private["header_rows"]
    assert cells["E3"] == "1,500,000" and "E2" not in cells
    cols = checks.norm_columns({"item": "A", "spec": "E", "unit": "C", "qty": "D"})
    assert checks.find_header_row(cols, cells, header) == (2, False)                  # 한 줄 머리글
    assert checks.header_text(cells, 2, "E", header, two_line=False) == ""            # 아래 행(데이터)을 보지 않음
    code, _, hr = checks.check_columns(cols, cells, header)
    assert code == "AI_NO_EVIDENCE" and hr == 2


def test_two_line_header_conditions():                                       # 2-1: 2줄 판별 조건
    cols = checks.norm_columns({"item": "A", "qty": "D"})
    merged = {"A2": "품명", "B2": "규격", "C2": "내역", "C3": "단위", "D3": "수량", "E3": "단가"}
    assert checks.find_header_row(cols, merged, [1, 2, 3]) == (2, True)
    data_below = {"A2": "품명", "B2": "규격", "C3": "대", "D3": "4"}                  # 아래 행에 숫자 칸
    assert checks.find_header_row(cols, data_below, [2, 3]) == (None, False)
    title_only = {"A1": "공사명", "D2": "수량", "C2": "단위"}                          # 단독 셀 제목 줄
    assert checks.find_header_row(cols, title_only, [1, 2]) == (None, False)
    section_below = {"A2": "품명", "B2": "규격", "A3": "1. 장비비"}                     # 아래 행이 공종 제목 한 칸
    assert checks.find_header_row(checks.norm_columns({"item": "A", "qty": "B"}), section_below, [2, 3])[1] is False


@pytest.mark.parametrize("text,want", [("1,2", None), ("1,2,3", None), ("1,", None), (",100", None),
                                       ("1,200", 1200.0), ("-1,234.5", -1234.5), ("1234", 1234.0), ("12,345,678", 12345678.0)])
def test_parse_qty_thousands_commas_only(text, want):                      # 2-2
    assert checks.parse_qty(None, text) == want


@pytest.mark.parametrize("row", [{"row": 5, "class": "INVALID", "kind": "NONE"},
                                 {"row": 5, "class": "ITEM", "kind": "UNKNOWN"},
                                 {"row": 5, "class": "ITEM", "kind": "NONE"}])
def test_row_class_kind_out_of_domain(tmp_path, row):                       # 2-3
    _, _, (t,) = _prep(tmp_path)
    c = _by_row(MODULE.postprocess(t, reply(rows=[row])))
    assert c["COLUMNS"].hold_code is None and c[5].hold_code == "AI_OUT_OF_DOMAIN"


@pytest.mark.parametrize("cols,rows", [
    ({"item": "4", "spec": "", "unit": "", "qty": "99"}, [{"row": 5, "class": "ITEM", "kind": "EQUIPMENT"}]),
    ({"item": "A", "spec": "B", "unit": "C", "qty": "D"}, [{"row": 0, "class": "ITEM", "kind": "EQUIPMENT"},
                                                           {"row": -5, "class": "SECTION", "kind": "NONE"},
                                                           {"row": "abc", "class": "SUBTOTAL", "kind": "NONE"}]),
    ({"item": "ABCD", "spec": "", "unit": "", "qty": "D"}, [{"row": 5, "class": "SECTION", "kind": "NONE"}]),
])
def test_evidence_cell_always_valid_a1(tmp_path, cols, rows):              # 2-4
    _, _, (t,) = _prep(tmp_path)
    out = MODULE.postprocess(t, reply(cols=cols, rows=rows))
    assert all(A1.match(x.evidence[0].location["cell"]) for x in out), [x.evidence[0].location for x in out]
    assert all(x.hold_code is not None for x in out if x.value["type"] == "ROW")      # 행 보류 판정은 그대로


def test_value_normalized_and_empty_qty_evidence_falls_back(tmp_path):      # 2-5 (1), (2)
    rows = HEAD + [["1. 장비비"], ["천장형　실내기  2WAY", "ＺＸ－100Ａ", "㎜", 4], ["리모컨", "유선", "개", None]]
    _, _, (t,) = _prep(tmp_path, {"내역서": rows})
    c = _by_row(MODULE.postprocess(t, reply(rows=[{"row": 5, "class": "ITEM", "kind": "EQUIPMENT"},
                                                  {"row": 6, "class": "ITEM", "kind": "OTHER"}])))
    assert c[5].value["item"] == "천장형 실내기 2WAY" and c[5].value["spec"] == "ZX-100A" and c[5].value["unit"] == "mm"
    assert c[5].evidence[0].location["cell"] == "D5" and c[5].evidence[0].quote == "4"
    assert c[6].evidence[0].location["cell"] == "A6" and c[6].evidence[0].quote == "리모컨"   # 수량 빈 칸 → 품명 셀
    assert c[6].hold_code is None and c[6].value["qty"] is None


def test_prepare_shrinks_chunks_to_token_limit(tmp_path):                  # 2-5 (3)
    many = HEAD + [["1. 장비비"]] + [[f"품목 {i}", "규격", "대", i] for i in range(1, 40)]
    f = _xlsx(tmp_path, {"내역서": many})
    doc = DocumentRef(id=DOC, role="BOQ", file_name=f.name, extension="xlsx", revision_label=None)
    big = MODULE.prepare(FakeContext(paths={DOC: f}, role_limits=RoleLimits()), doc)
    assert len(big) == 1
    # 토큰을 글자 수와 다르게 세는 컨텍스트로 돌려야 모듈이 len 대신 count_tokens로 한도를 재는지 확인된다
    class DoubleTokens(FakeContext):
        def count_tokens(self, text):
            return 2 * len(text)

    probe = DoubleTokens(paths={DOC: f})
    limit = probe.count_tokens(MODULE.system_prompt) + 1200
    ctx = DoubleTokens(paths={DOC: f}, role_limits=RoleLimits(max_prompt_tokens=limit))
    small = MODULE.prepare(ctx, doc)
    assert len(small) > 1
    assert all(ctx.count_tokens(MODULE.system_prompt) + ctx.count_tokens(t.parts[0].text) <= limit for t in small)
    assert [r for t in small for r in t.private["rows"]] == big[0].private["rows"]   # 빠진 행 없음
    _check_tasks(small, ctx, doc)
    tight = RoleLimits(max_prompt_tokens=probe.count_tokens(MODULE.system_prompt) + 100)
    with pytest.raises(RoleInputError) as e:
        MODULE.prepare(DoubleTokens(paths={DOC: f}, role_limits=tight), doc)
    assert e.value.code == "PARSE_FAILED"
