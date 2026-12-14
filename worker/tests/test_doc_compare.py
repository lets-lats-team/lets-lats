"""S5-C 문서 대조 순수 함수. 모델명은 지어낸 이름이다."""
import time
from uuid import uuid4

import pytest

from worker.doc_compare import (capacity_from_spec, check_rules, compare_boq, kind_from_item, model_from_spec,
                                 suggest_piping_mode)
from worker.roles.contract import AIResult, Candidate, Evidence

BOQ, NOTICE, SPEC = uuid4(), uuid4(), uuid4()


def _result(value: dict, ev: Evidence, status="PENDING", hold=None) -> AIResult:
    return AIResult(role="L2", target_key="t", pair_key="p", status=status, hold_code=hold, agreed=None,
                    candidates={"m": Candidate(value=value, raw={}, evidence=[ev], hold_code=hold)},
                    source=ev, calls=[])


def _row(row, spec, qty, cls="ITEM", kind="EQUIPMENT", unit="EA", sheet="내역", item="장비", **kw) -> AIResult:
    ev = Evidence(kind="XLSX", document_id=BOQ, location={"sheet": sheet, "cell": f"F{row}"}, quote=str(qty))
    return _result({"type": "ROW", "sheet": sheet, "row": row, "class": cls, "kind": kind, "item": item,
                    "spec": spec, "unit": unit, "qty": qty}, ev, **kw)


def _rule(role, item, attribute, operator, value, unit="", **kw) -> dict:
    ev = Evidence(kind="PDF", document_id=NOTICE if role == "NOTICE" else SPEC,
                  location={"page": 1, "clause_no": "1."}, quote="조항")
    return {"role": role, "result": _result({"item": item, "attribute": attribute, "operator": operator,
                                             "value": value, "unit": unit}, ev, **kw)}


def _units(model, n, kind="INDOOR_UNIT", kw=None, start=1):
    return [{"key": f"U-{model}-{i}", "kind": kind, "model": model, "capacityKw": kw} for i in range(start, start + n)]


def _by_model(lines):
    return {x["model"]: x for x in lines}


# ---------- compare_boq ----------

def _cap_units(kw, n, kind="INDOOR_UNIT", start=1):
    return [{"key": f"C-{kind}-{kw}-{i}", "kind": kind, "model": None, "capacityKw": kw} for i in range(start, start + n)]


def _by_capacity(lines):
    return {(x["kind"], x["capacityKw"]): x for x in lines if x["capacityKw"] is not None}

def test_count_difference_is_document_minus_drawing():
    lines = _by_model(compare_boq(_units("XQ100AB01", 8), [_row(5, "XQ100AB01", 9)]))
    x = lines["XQ100AB01"]
    assert (x["verdict"], x["drawingValue"], x["documentValue"], x["difference"]) == ("DIFFERENT", "8", "9", "+1")
    assert len(x["unitKeys"]) == 8 and x["evidence"][0].location["cell"] == "F5" and x["kind"] == "INDOOR_UNIT"


def test_model_difference_gives_two_lines():
    lines = _by_model(compare_boq(_units("XQ080OD01", 1, "OUTDOOR_UNIT"), [_row(5, "XQ080OD02", 1)]))
    assert lines["XQ080OD01"]["verdict"] == "DIFFERENT" and lines["XQ080OD01"]["difference"] == "-1"
    assert lines["XQ080OD02"]["verdict"] == "DIFFERENT" and lines["XQ080OD02"]["difference"] == "+1"
    assert lines["XQ080OD02"]["kind"] is None and lines["XQ080OD02"]["unitKeys"] == []


def test_same_model_rows_are_summed_and_subtotal_section_other_skipped():
    rows = [_row(4, "", None, cls="SECTION", kind=None), _row(5, "XQ100AB01", 2), _row(6, "xq-100ab01", 3),
            _row(7, "XQ100AB01", 5, cls="SUBTOTAL", kind=None), _row(8, "XQ100AB01", 4, kind="OTHER"),
            _row(5, "XQ100AB01", 2)]          # 같은 행이 두 번 와도 한 번만 센다
    x = compare_boq(_units("XQ100AB01", 5), rows)
    assert len(x) == 1 and x[0]["verdict"] == "MATCH" and x[0]["documentValue"] == "5" and x[0]["difference"] is None


def test_held_row_blocks_every_model_line():
    units = _units("XQ100AB01", 2) + _units("XQ200AB01", 1) + _units("XQ300AB01", 1)
    rows = [_row(5, "XQ100AB01", 2), _row(6, "XQ300AB01", 3), _row(9, "XQ999ZZ99", 1, status="HELD",
                                                                   hold="AI_OUT_OF_DOMAIN")]
    lines = _by_model(compare_boq(units, rows))
    assert lines["XQ100AB01"]["verdict"] == "NOT_COMPARABLE"          # 보류 행이 같은 모델일 수 있다
    assert (lines["XQ100AB01"]["documentValue"], lines["XQ100AB01"]["difference"]) == ("2", None)
    assert lines["XQ200AB01"]["verdict"] == "NOT_COMPARABLE"          # 문서에 없다고 단정하지 않는다
    assert "보류" in lines["XQ200AB01"]["reason"] and lines["XQ200AB01"]["documentValue"] is None
    assert lines["XQ300AB01"]["verdict"] == "NOT_COMPARABLE"          # 차이의 크기도 확정할 수 없다
    assert "XQ999ZZ99" not in lines                                   # HELD 값은 쓰지 않는다


def test_held_columns_and_held_non_equipment_rows_do_not_block():
    cols = _result({"type": "COLUMNS", "sheet": "원가", "item": "", "spec": "", "unit": "", "qty": ""},
                   Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "원가", "cell": "A1"}),
                   status="HELD", hold="AI_OUT_OF_DOMAIN")
    other = _row(9, "", 3, kind="OTHER", status="HELD", hold="AI_NO_EVIDENCE")
    x = compare_boq(_units("XQ100AB01", 2), [cols, other, _row(5, "XQ100AB01", 2)])
    assert x[0]["verdict"] == "MATCH"
    failed = AIResult(role="L2", target_key="t2", pair_key=None, status="HELD", hold_code="AI_NO_RESPONSE",
                      candidates={}, agreed=None, source=None, calls=[])
    y = compare_boq(_units("XQ100AB01", 2), [failed, _row(5, "XQ100AB01", 2)])
    assert y[0]["verdict"] == "NOT_COMPARABLE"                         # 묶음 실패는 장비 행이 있었을 수 있다


def test_spec_without_model_is_unknown_row():
    rows = [_row(5, "냉방 5.0kW 판넬포함", 2)]
    x = compare_boq(_units("XQ100AB01", 2), rows)
    assert x[0]["verdict"] == "NOT_COMPARABLE" and "모델을 모르는" in x[0]["reason"]
    assert x[-1]["model"] is None and "모델명을 읽지 못함" in x[-1]["reason"]          # 모르는 행도 줄로 남긴다
    assert x[-1]["evidence"][0].location["cell"] == "F5"
    both_unknown = compare_boq([{"key": "U-1", "kind": "INDOOR_UNIT", "model": None, "capacityKw": None}], rows)
    assert [y["verdict"] for y in both_unknown] == ["NOT_COMPARABLE", "NOT_COMPARABLE"]


def test_drawing_unit_without_model_blocks_document_only():
    units = _units("XQ100AB01", 1) + [{"key": "U-x", "kind": "INDOOR_UNIT", "model": None, "capacityKw": None}]
    lines = _by_model(compare_boq(units, [_row(5, "XQ100AB01", 1), _row(6, "XQ500AB01", 1)]))
    assert lines["XQ500AB01"]["verdict"] == "NOT_COMPARABLE" and "도면" in lines["XQ500AB01"]["reason"]
    assert lines["XQ100AB01"]["verdict"] == "NOT_COMPARABLE"          # 모르는 1대가 이 모델일 수 있다
    assert (lines["XQ500AB01"]["documentValue"], lines["XQ500AB01"]["difference"]) == ("1", None)
    assert lines[None]["unitKeys"] == ["U-x"] and "도면 장비 1대" in lines[None]["reason"]


def test_non_count_unit_and_fraction_are_not_comparable():
    lines = _by_model(compare_boq(_units("XQ100AB01", 1) + _units("XQ200AB01", 1),
                                  [_row(5, "XQ100AB01", 1, unit="식"), _row(6, "XQ200AB01", 1.5, unit="대")]))
    assert lines["XQ100AB01"]["verdict"] == "NOT_COMPARABLE" and "식" in lines["XQ100AB01"]["reason"]
    assert lines["XQ200AB01"]["verdict"] == "NOT_COMPARABLE" and "정수" in lines["XQ200AB01"]["reason"]


def test_count_units_accepted():
    rows = [_row(5, "XQ100AB01", 1, unit="ea"), _row(6, "XQ200AB01", 1, unit="대"), _row(7, "XQ300AB01", 1, unit="개")]
    units = _units("XQ100AB01", 1) + _units("XQ200AB01", 1) + _units("XQ300AB01", 1)
    assert {x["verdict"] for x in compare_boq(units, rows)} == {"MATCH"}


def test_empty_inputs():
    assert compare_boq([], []) == []
    x = compare_boq(_units("XQ100AB01", 1), [])[0]
    assert x["reason"] == "내역서에서 장비 행을 찾지 못함" and x["unitKeys"] == ["U-XQ100AB01-1"]
    y = compare_boq([], [_row(5, "XQ100AB01", 1)])[0]
    assert y["reason"] == "도면 장비 목록이 비어 있음" and y["evidence"][0].location["cell"] == "F5"


def test_boq_hold_code_uses_highest_priority_for_unread_rows():
    units = _units("XQ100AB01", 1)
    ok = _row(5, "XQ100AB01", 1)
    held = [_row(6, "XQ100AB01", 2, status="HELD", hold="AI_DISAGREE"),
            _row(7, "XQ100AB01", 2, status="HELD", hold="AI_NO_EVIDENCE")]
    lines = compare_boq(units, [ok, *held])
    assert [line["holdCode"] for line in lines] == ["AI_NO_EVIDENCE", "AI_NO_EVIDENCE"]
    assert compare_boq(units, [ok])[0]["holdCode"] is None
    assert compare_boq(units, [_row(5, "", 1)])[0]["holdCode"] is None


@pytest.mark.parametrize("spec, model", [
    ("XQ-W381X9H", "XQW381X9H"),
    ("XQUW102X9T 1등급 HP 10(냉방29.2/난방32.8KW)", "XQUW102X9T"),
    ("XQW052PA2S kW 5.2", "XQW052PA2S"),
    ("냉방 5.0kW / 난방 5.6kW", None),
    ("XQ100AB01 + XQ200AB01", None),                 # 둘이면 모름
    ("1PH 220V 60Hz", None),
    ("1PH220V60HZ", None),                            # 숫자와 단위만 이어진 글은 모델이 아니다
    ("AC220V60HZ", None),
    ("AC220V 60Hz 1PH", None),
    ("SUS304", None),
    ("KS C 9306", None),
    ("XQ-W381X9H 1등급 HP10", "XQW381X9H"),
    ("XQ100 AB01", None),                             # 모델 가운데 공백은 나눠 읽혀 모름이 된다 (보수적)
    ("", None),
    ("840x840x204", None),                            # 치수는 모델이 아니다
    ("냉방 6.0kW, 840x840x246mm", None),
    ("W840xD840xH204", None),
    ("1200mmx300mm", None),
    ("KSC8321-2020", None),                           # KS 규격 번호
    ("AB-W381X9H 840x840x204", "ABW381X9H"),          # 모델에도 X가 있다. 치수만 빼고 모델은 남긴다
    ("840x840x 204", None),                           # 공백,소수,×,L과 T 끝 글자,지름이 섞인 치수
    ("840.5 x840x204", None),
    ("840×840x204L", None),
    ("Φ100x200T", None),
    ("KS C-8321-2020", None),
    ("KSCIEC60335-2-40", None),
    ("KS C IEC 60335-2-40:2018", None),
    ("KSQ1234-7", "KSQ12347"),                        # KS로 시작해도 연도가 아닌 꼬리가 붙으면 모델이다
    ("AB-W381X9H W840 x D840 x H204㎜", "ABW381X9H"),
    ("1000Lx500Wx700H", None),
    ("Ø840X204-AB-W381X9H", "840X204ABW381X9H"),      # 붙임표나 점으로 이어진 글은 지우지 않아 모델을 자르지 않는다
    ("AB-W381X9H-KSC8321", "ABW381X9HKSC8321"),
    ("AB-W381X9H.W840X204", None),
])
def test_model_from_spec(spec, model):
    assert model_from_spec(spec) == model


def test_long_dimension_like_cell_is_fast():
    start = time.perf_counter()
    for spec in ("840 x " * 100 + "840Q", "840" + " " * 500 + "x", "KS C IEC 60335" + "-1" * 200 + "Q"):
        model_from_spec(spec)
    assert time.perf_counter() - start < 1                    # 되짚기가 폭증하면 이 길이에서 몇 분이 걸린다


def test_dimension_only_spec_is_not_a_model_difference():
    x = compare_boq(_units("XQ100AB01", 8), [_row(5, "840x840x204", 8)])
    # 도면에만 8대, 문서에만 8대라는 차이 두 줄이 아니라 모델을 몰라 대조할 수 없다고 낸다
    assert {l["verdict"] for l in x} == {"NOT_COMPARABLE"} and x[-1]["model"] is None
    assert x[-1]["evidence"][0].location["cell"] == "F5"
    y = compare_boq(_units("ABW381X9H", 8), [_row(5, "AB-W381X9H 840x840x 204", 8)])
    assert len(y) == 1 and y[0]["verdict"] == "MATCH"


def test_same_model_in_two_sheets_or_disagreement_is_not_comparable():
    x = compare_boq(_units("XQ100AB01", 2), [_row(5, "XQ100AB01", 2, sheet="내역"),
                                             _row(5, "XQ100AB01", 2, sheet="산출")])
    assert x[0]["verdict"] == "NOT_COMPARABLE" and "여러 시트" in x[0]["reason"]
    split = _row(6, "XQ100AB01", 2)
    split.agreed = False                              # 두 모델이 어긋난 값은 쓰지 않는다
    y = compare_boq(_units("XQ100AB01", 2), [split])
    assert y[0]["verdict"] == "NOT_COMPARABLE"


def test_columns_result_blank_unit_and_float_sum():
    cols = _result({"type": "COLUMNS", "sheet": "내역", "item": "A", "spec": "B", "unit": "", "qty": "D"},
                   Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "내역", "cell": "A1"}, quote="품명"))
    rows = [cols, _row(5, "XQ100AB01", 0.1, unit=""), _row(6, "XQ100AB01", 0.2, unit=""),
            _row(7, "XQ200AB01", 1, unit="")]
    lines = _by_model(compare_boq(_units("XQ200AB01", 1), rows))
    assert lines["XQ200AB01"]["verdict"] == "MATCH"                    # 단위 열이 없으면 빈칸이고 대수로 본다
    assert lines["XQ100AB01"]["verdict"] == "NOT_COMPARABLE"           # 0.3대는 정수가 아니다


def test_unit_model_list_or_blank_is_unknown():
    units = [{"key": "U-1", "kind": "INDOOR_UNIT", "model": "XQ100AB01,XQ200AB01", "capacityKw": None},
             {"key": "U-2", "kind": "INDOOR_UNIT", "model": "  ", "capacityKw": None}]
    lines = check_rules(units, [_rule("NOTICE", "indoor_unit", "model", "=", "XQ300AB01")])
    assert len(lines) == 1 and lines[0]["verdict"] == "NOT_COMPARABLE" and lines[0]["unitKeys"] == ["U-1", "U-2"]


def test_conflicting_columns_in_sheet_make_its_rows_unknown():
    def cols(qty_col, cell):
        return _result({"type": "COLUMNS", "sheet": "내역", "item": "A", "spec": "B", "unit": "C", "qty": qty_col},
                       Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "내역", "cell": cell}, quote="품명"))
    x = compare_boq(_units("XQ100AB01", 3), [cols("D", "A1"), cols("E", "A2"), _row(5, "XQ100AB01", 1),
                                             _row(6, "XQ100AB01", 9)])
    assert x[0]["verdict"] == "NOT_COMPARABLE" and x[-1]["model"] is None


def test_held_row_with_any_equipment_candidate_is_unknown():
    held = _row(6, "XQ100AB01", 2, kind="OTHER", status="HELD", hold="AI_DISAGREE")
    second = held.candidates["m"].model_copy(update={"value": {**held.candidates["m"].value, "kind": "EQUIPMENT"}})
    held.candidates = {"m": held.candidates["m"], "v": second}
    x = compare_boq(_units("XQ100AB01", 1), [held, _row(5, "XQ100AB01", 1)])
    assert x[0]["verdict"] == "NOT_COMPARABLE"


@pytest.mark.parametrize("qty", [None, "1", float("nan"), float("inf")])
def test_unusable_qty_is_unknown(qty):
    x = compare_boq(_units("XQ100AB01", 1), [_row(5, "XQ100AB01", 1), _row(6, "XQ100AB01", qty)])
    assert x[0]["verdict"] == "NOT_COMPARABLE"


def test_dotted_model_suffix_is_unknown():
    assert model_from_spec("XQ100AB01.1") is None and model_from_spec("XQ100AB01 1.5kW") == "XQ100AB01"
    for spec in ("XQ100AB01.-1", "XQ1.AB100CD01", "XQ100AB01-.1"):
        assert model_from_spec(spec) is None, spec
    x = compare_boq(_units("XQ100AB01", 1), [_row(5, "XQ100AB01.1", 1)])
    assert x[0]["verdict"] == "NOT_COMPARABLE"


def _cols(target, item="A", spec="B", unit="C", qty="D", **kw):
    r = _result({"type": "COLUMNS", "sheet": "내역", "item": item, "spec": spec, "unit": unit, "qty": qty},
                Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "내역", "cell": "A1"}), **kw)
    r.target_key = target
    return r


def test_held_columns_chunk_without_rows():
    ok = _row(5, "XQ100AB01", 1)
    ok.target_key = "c1"
    units = _units("XQ100AB01", 1) + _units("XQ200AB01", 1)
    unread = _cols("c2", status="HELD", hold="AI_NO_EVIDENCE")                  # 열은 잡았는데 행이 없음
    lines = _by_model(compare_boq(units, [_cols("c1"), ok, unread]))
    assert lines["XQ200AB01"]["verdict"] == "NOT_COMPARABLE"
    no_table = _cols("c3", spec="", unit="", qty="", status="HELD", hold="AI_OUT_OF_DOMAIN")   # 품명 열만 잡힘
    lines = _by_model(compare_boq(_units("XQ100AB01", 1), [_cols("c1"), ok, no_table]))
    assert lines["XQ100AB01"]["verdict"] == "MATCH"                             # 표가 없는 시트는 막지 않는다


def test_blank_unit_cell_when_unit_column_exists():
    row = _row(5, "XQ100AB01", 1, unit="")
    row.target_key = "c1"
    x = compare_boq(_units("XQ100AB01", 1), [_cols("c1", unit="C"), row])
    assert x[0]["verdict"] == "NOT_COMPARABLE" and "빈칸" in x[0]["reason"]
    assert x[0]["holdCode"] is None


def test_blank_unit_cell_carries_column_hold():
    row = _row(5, "XQ100AB01", 1, unit="")
    row.target_key = "c1"
    cols = _cols("c1", unit="", status="HELD", hold="AI_NO_EVIDENCE")
    line, = compare_boq(_units("XQ100AB01", 1), [cols, row])
    assert line["verdict"] == "NOT_COMPARABLE" and "빈칸" in line["reason"]
    assert line["holdCode"] == "AI_NO_EVIDENCE"


def test_blank_unit_cells_use_highest_priority_column_hold():
    rows = [_row(5, "XQ100AB01", 1, unit=""), _row(6, "XQ100AB01", 1, unit=""),
            _row(7, "XQ100AB01", 1)]
    holds = ("AI_NO_EVIDENCE", "AI_DISAGREE", "AI_NO_RESPONSE")
    for row, hold in zip(rows, holds):
        row.target_key = hold
    columns = [_cols(hold, unit="", status="HELD", hold=hold) for hold in holds]
    line, = compare_boq(_units("XQ100AB01", 3), [*columns, *rows])
    assert line["holdCode"] == "AI_NO_EVIDENCE"


@pytest.mark.parametrize("order", [0, 1])
def test_blank_unit_cell_when_unit_column_disputed(order):
    row = _row(5, "XQ100AB01", 1, unit="")
    row.target_key = "c1"
    cols = _cols("c1", unit="C", status="HELD", hold="AI_DISAGREE")
    other = cols.candidates["m"].model_copy(update={"value": {**cols.candidates["m"].value, "unit": ""}})
    pair = [("m", cols.candidates["m"]), ("v", other)]
    cols.candidates = dict(pair if order == 0 else pair[::-1])
    x = compare_boq(_units("XQ100AB01", 1), [cols, row])
    assert x[0]["verdict"] == "NOT_COMPARABLE"                                 # 후보 순서와 상관없이
    assert x[0]["holdCode"] == "AI_DISAGREE"


def test_unread_table_evidence_comes_from_the_table_candidate():
    held = _cols("c2", status="HELD", hold="AI_DISAGREE")
    only_item = held.candidates["m"].model_copy(update={
        "value": {**held.candidates["m"].value, "qty": ""},
        "evidence": [Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "내역", "cell": "B1"})]})
    held.candidates = {"v": only_item, "m": held.candidates["m"]}
    x = compare_boq(_units("XQ100AB01", 1), [held])
    assert [e.location["cell"] for e in x[-1]["evidence"]] == ["A1"]


def _held_indoor(**kw):
    return _row(214, "", None, item="실내기", status="HELD", hold="AI_OUT_OF_DOMAIN", **kw)


KINDS = [("XQ100AB01", "INDOOR_UNIT"), ("XQ200OD01", "OUTDOOR_UNIT")]


def _two_kinds(*extra):
    rows = [_row(5, "XQ100AB01", 2, item="실내기"), _row(6, "XQ200OD01", 3, item="실외기"), *extra]
    return _by_model(compare_boq(_units("XQ100AB01", 2) + _units("XQ200OD01", 3, "OUTDOOR_UNIT"), rows))


def test_held_row_of_known_kind_blocks_only_that_kind():
    held = _held_indoor()
    lines = _two_kinds(_cols(held.target_key), held)
    indoor, outdoor = lines["XQ100AB01"], lines["XQ200OD01"]
    assert (indoor["verdict"], indoor["documentValue"], indoor["holdCode"]) == ("NOT_COMPARABLE", "2", "AI_OUT_OF_DOMAIN")
    assert outdoor["verdict"] == "MATCH"
    assert lines[None]["holdCode"] == "AI_OUT_OF_DOMAIN" and lines[None]["evidence"][0].location["cell"] == "F214"


def test_held_code_is_not_shown_on_other_kind():
    held = _held_indoor()
    lines = _two_kinds(_cols(held.target_key), held, _row(7, "25HP", 1, item="실외기"))
    assert lines["XQ200OD01"]["verdict"] == "NOT_COMPARABLE" and lines["XQ200OD01"]["holdCode"] is None
    assert lines["XQ100AB01"]["holdCode"] == "AI_OUT_OF_DOMAIN"


@pytest.mark.parametrize("cols", [
    [],                                                                     # 열 대응을 모름
    [{"status": "HELD", "hold": "AI_NO_EVIDENCE"}],                         # 열 대응이 보류됨
    [{}, {"item": "E"}],                                                    # 같은 시트의 열 대응이 충돌함
])
def test_held_row_kind_is_not_trusted_without_good_columns(cols):
    held = _held_indoor()
    held.target_key = "c0"
    lines = _two_kinds(*[_cols(f"c{i}", **kw) for i, kw in enumerate(cols)], held)
    assert {lines[m]["verdict"] for m, _ in KINDS} == {"NOT_COMPARABLE"}


def test_held_row_with_disputed_kind_blocks_every_kind():
    held = _held_indoor()
    other = held.candidates["m"].model_copy(update={"value": {**held.candidates["m"].value, "item": "실외기"}})
    held.candidates = {"m": held.candidates["m"], "v": other}
    lines = _two_kinds(_cols(held.target_key), held)
    assert {lines[m]["verdict"] for m, _ in KINDS} == {"NOT_COMPARABLE"}


def test_held_row_outside_the_chunk_does_not_tell_the_kind():
    held = _row(5, "", 2, item="실내기", status="HELD", hold="AI_NO_EVIDENCE")     # 잘못 적은 행 번호의 품명
    lines = _two_kinds(_cols(held.target_key), held)
    assert {lines[m]["verdict"] for m, _ in KINDS} == {"NOT_COMPARABLE"}


@pytest.mark.parametrize("item", ["실내기", "실내기 및 실 외 기"])
def test_held_row_of_same_model_blocks_the_other_kind(item):
    held = _row(9, "XQ200OD01", None, item=item, status="HELD", hold="AI_OUT_OF_DOMAIN")
    assert _two_kinds(_cols(held.target_key), held)["XQ200OD01"]["verdict"] == "NOT_COMPARABLE"


@pytest.mark.parametrize("item, spec", [
    ("실내기", "XQ100AB01 / XQ200OD01"),                                        # 한 행에 모델이 둘
    ("실외/실내기", "공통"), ("실내기 (실외 포함)", "공통"),
])
def test_held_row_that_may_hold_both_kinds_blocks_outdoor(item, spec):
    held = _row(9, spec, None, item=item, status="HELD", hold="AI_OUT_OF_DOMAIN")
    line = _two_kinds(_cols(held.target_key), held)["XQ200OD01"]
    assert line["verdict"] == "NOT_COMPARABLE"


def test_kind_conflict_line_points_to_the_held_row():
    held = _row(9, "XQ200OD01", None, item="실내기", status="HELD", hold="AI_OUT_OF_DOMAIN")
    line = _two_kinds(_cols(held.target_key), held)["XQ200OD01"]
    assert line["holdCode"] == "AI_OUT_OF_DOMAIN"
    assert all(e in line["evidence"] for c in held.candidates.values() for e in c.evidence)


@pytest.mark.parametrize("item", ["실외기(실내 설치형)", "실내기 (실외 포함)", "실내기 및 실 외 기"])
@pytest.mark.parametrize("qty", [1, 2])
def test_counted_row_naming_both_kinds_is_not_compared(item, qty):
    units = _units("XQ100AB01", 1) + _units("", 1, "OUTDOOR_UNIT")
    line = _by_model(compare_boq(units, [_row(5, "XQ100AB01", qty, item=item)]))["XQ100AB01"]
    assert line["verdict"] == "NOT_COMPARABLE"


def test_room_name_before_outdoor_unit_is_not_indoor():
    line, = compare_boq(_units("XQ200OD01", 1, "OUTDOOR_UNIT"), [_row(5, "XQ200OD01", 1, item="기계실 내 실외기")])
    assert line["verdict"] == "MATCH"


def test_zero_on_both_sides_gives_no_line():
    out = compare_boq(_units("XQ100AB01", 2), [_row(5, "XQ100AB01", 0), _row(6, "XQ200AB01", 0),
                                               _row(7, "XQ300AB01", 0, unit="식")])
    line, = out                                                             # 도면에 있는 모델만 남는다
    assert (line["model"], line["verdict"], line["documentValue"], line["difference"]) == ("XQ100AB01", "DIFFERENT", "0", "-2")
    assert line["evidence"][0].location["cell"] == "F5"


def test_same_model_of_different_kind_is_not_a_match():
    line, = compare_boq(_units("XQ100AB01", 1), [_row(5, "XQ100AB01", 1, item="실외기")])
    assert (line["verdict"], line["drawingValue"], line["documentValue"]) == ("NOT_COMPARABLE", "1", "1")
    assert "종류" in line["reason"] and line["difference"] is None
    won, = compare_boq(_units("XQ100AB01", 1), [_row(5, "XQ100AB01", 30000, item="실외기", unit="원")])
    assert won["documentValue"] is None and "원" in won["reason"]           # 대수가 아닌 값은 보이지 않는다


def test_kind_conflict_is_found_for_units_counted_by_capacity():
    rows = [_row(5, "XQ200OD01", 1, item="실외기"), _row(6, "냉방 6.0kW", 1, item="실내기")]
    out = compare_boq(_units("XQ200OD01", 1, kw=6.0), rows)
    assert _by_model(out)["XQ200OD01"]["verdict"] == "NOT_COMPARABLE"


# ---------- check_rules ----------

def test_model_list_condition_unmet_grouped():
    units = _units("XQ080OD01", 2, "OUTDOOR_UNIT") + _units("XQ160OD01", 1, "OUTDOOR_UNIT", start=3)
    lines = check_rules(units, [_rule("NOTICE", "outdoor_unit", "model", "=", "XQ160OD01,XQ180OD01")])
    assert len(lines) == 1
    x = lines[0]
    assert (x["verdict"], x["model"], x["kind"], x["drawingValue"]) == ("CONDITION_UNMET", "XQ080OD01",
                                                                       "OUTDOOR_UNIT", "XQ080OD01")
    assert x["documentValue"] == "= XQ160OD01,XQ180OD01" and len(x["unitKeys"]) == 2
    assert x["evidence"][0].kind == "PDF"


def test_model_lists_split_over_clauses_are_merged_per_document():
    units = _units("XQ160OD01", 1, "OUTDOOR_UNIT") + _units("XQ200OD01", 1, "OUTDOOR_UNIT", start=2) \
        + _units("XQ080OD01", 1, "OUTDOOR_UNIT", start=3)
    lines = check_rules(units, [_rule("NOTICE", "outdoor_unit", "model", "=", "XQ160OD01"),
                                _rule("NOTICE", "outdoor_unit", "model", "=", "XQ200OD01")])
    assert len(lines) == 1 and lines[0]["model"] == "XQ080OD01" and len(lines[0]["evidence"]) == 2
    assert lines[0]["documentValue"] == "= XQ160OD01,XQ200OD01"


def test_model_lists_from_different_specs_are_checked_separately():
    units = _units("XQ160OD01", 1, "OUTDOOR_UNIT") + _units("XQ200OD01", 1, "OUTDOOR_UNIT", start=2)
    first = _rule("SPEC", "outdoor_unit", "model", "=", "XQ160OD01")
    second = _rule("SPEC", "outdoor_unit", "model", "=", "XQ200OD01")
    second_doc = uuid4()
    second["result"].source = None
    second["result"].candidates["m"].evidence[0].document_id = second_doc

    lines = check_rules(units, [first, second])
    assert {(x["verdict"], x["model"], x["documentValue"], x["evidence"][0].document_id) for x in lines} == {
        ("CONDITION_UNMET", "XQ200OD01", "= XQ160OD01", SPEC),
        ("CONDITION_UNMET", "XQ160OD01", "= XQ200OD01", second_doc),
    }


@pytest.mark.parametrize("operator, values", [
    ("=", ["XQS2"]),
    ("=", ["XQ160OD01,XQS2"]),
    ("=", ["XQ160OD01", "XQS2"]),
    ("!=", ["XQ080OD01,XQS2"]),
])
def test_rule_with_non_model_value_is_not_comparable(operator, values):
    units = _units("XQ080OD01", 2, "OUTDOOR_UNIT") + _units("XQ160OD01", 1)
    rules = [_rule("SPEC", "outdoor_unit", "model", operator, value) for value in values]
    value = ",".join(values)
    line, = check_rules(units, rules)
    assert (line["verdict"], line["kind"], line["documentValue"], line["holdCode"]) == (
        "NOT_COMPARABLE", "OUTDOOR_UNIT", f"{operator} {value}", None,
    )
    assert line["unitKeys"] == [unit["key"] for unit in units[:2]]
    assert line["evidence"] == [rule["result"].source for rule in rules]
    assert line["reason"] == f"모델 코드가 아닌 값({value})이라 비교할 수 없음"


def test_model_not_equal_and_indoor_not_checked_by_outdoor_rule():
    units = _units("XQ080OD01", 1, "OUTDOOR_UNIT") + _units("XQ080OD01", 1, "INDOOR_UNIT", start=2)
    lines = check_rules(units, [_rule("NOTICE", "outdoor_unit", "model", "!=", "XQ080OD01")])
    assert len(lines) == 1 and lines[0]["unitKeys"] == ["U-XQ080OD01-1"]


def test_capacity_shortfall_and_unknown_capacity():
    units = (_units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=23.3) + _units("XQ160OD01", 2, "OUTDOOR_UNIT", kw=46.4, start=2)
             + _units("XQ999OD01", 1, "OUTDOOR_UNIT", start=4))
    lines = check_rules(units, [_rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 25.0, "kW")])
    unmet = [x for x in lines if x["verdict"] == "CONDITION_UNMET"]
    assert len(unmet) == 1
    assert (unmet[0]["drawingValue"], unmet[0]["documentValue"], unmet[0]["unit"], unmet[0]["difference"]) == \
        ("23.3", ">= 25", "kW", "+1.7")
    nc = [x for x in lines if x["verdict"] == "NOT_COMPARABLE"]
    assert len(nc) == 1 and nc[0]["unitKeys"] == ["U-XQ999OD01-4"] and "용량" in nc[0]["reason"]


def test_equivalent_clause_is_not_a_closed_list():
    r = _rule("NOTICE", "outdoor_unit", "model", "=", "XQ160OD01")
    r["result"].candidates["m"].evidence[0].quote = "실외기는 XQ-160OD01 또는 동등 이상의 제품으로 한다"
    lines = check_rules(_units("XQ080OD01", 1, "OUTDOOR_UNIT"), [r])
    assert len(lines) == 1 and lines[0]["verdict"] == "NOT_COMPARABLE" and "동등" in lines[0]["reason"]


def test_same_model_different_capacities_one_line():
    units = _units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=20.0) + _units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=23.0, start=2)
    x = check_rules(units, [_rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 25.0, "kW")])
    assert len(x) == 1 and x[0]["drawingValue"] == "20, 23" and x[0]["difference"] is None and len(x[0]["unitKeys"]) == 2


def test_grouped_capacities_shown_at_compare_precision():
    units = (_units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=116.312)
             + _units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=116.3121, start=2))
    x = check_rules(units, [_rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 116.3122, "kW")])
    assert x[0]["drawingValue"] == "116.312, 116.3121" and x[0]["documentValue"] == ">= 116.3122"


def test_capacity_threshold_precision():
    rule = [_rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 11.6312, "kW")]
    assert check_rules(_units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=11.6312), rule) == []
    x = check_rules(_units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=11.631), rule)
    assert x[0]["verdict"] == "CONDITION_UNMET" and x[0]["difference"] == "+0.0002"


@pytest.mark.parametrize("bad", [float("nan"), 0, -3.0, "23.3"])
def test_unusable_capacity_is_unknown_not_unmet(bad):
    units = [{"key": "U-1", "kind": "OUTDOOR_UNIT", "model": "XQ080OD01", "capacityKw": bad}]
    lines = check_rules(units, [_rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 25.0, "kW")])
    assert [x["verdict"] for x in lines] == ["NOT_COMPARABLE"]


def test_unknown_model_and_no_units_of_kind():
    units = [{"key": "U-1", "kind": "OUTDOOR_UNIT", "model": None, "capacityKw": None}]
    lines = check_rules(units, [_rule("NOTICE", "outdoor_unit", "model", "=", "XQ160OD01"),
                                _rule("NOTICE", "indoor_unit", "model", "=", "XQ100AB01")])
    assert [x["verdict"] for x in lines] == ["NOT_COMPARABLE", "NOT_COMPARABLE"]
    assert "모델" in lines[0]["reason"] and "장비가 없음" in lines[1]["reason"]


def test_held_rule_and_out_of_scope_rules():
    held = _rule("SPEC", "outdoor_unit", "capacity_kw", ">=", "25", "kW", status="HELD", hold="AI_NO_EVIDENCE")
    other = _rule("SPEC", "other", "other", "=", "x", status="HELD", hold="AI_OUT_OF_DOMAIN")
    piping = _rule("NOTICE", "piping", "piping_mode", "=", "REUSE_PIPE")
    lines = check_rules(_units("XQ080OD01", 1, "OUTDOOR_UNIT", kw=23.3), [held, other, piping])
    assert len(lines) == 1 and lines[0]["verdict"] == "NOT_COMPARABLE" and "AI_NO_EVIDENCE" in lines[0]["reason"]
    assert lines[0]["holdCode"] == "AI_NO_EVIDENCE"
    missing_capacity = _rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 25, "kW")
    assert check_rules(_units("XQ080OD01", 1, "OUTDOOR_UNIT"), [missing_capacity])[0]["holdCode"] is None


def test_out_of_domain_rule_shows_the_quote_not_the_value():
    series = _rule("SPEC", "outdoor_unit", "model", "=", "ZX 프라임", status="HELD", hold="AI_OUT_OF_DOMAIN")
    unread = _rule("SPEC", "outdoor_unit", "model", "=", "XQ999OD01", status="HELD", hold="AI_NO_EVIDENCE")
    split = _rule("SPEC", "outdoor_unit", "model", "=", "XQ200OD01", status="HELD", hold="AI_OUT_OF_DOMAIN")
    good = split["result"].candidates["m"]
    quote = good.evidence[0].model_copy(update={"quote": "실외기는 ZX 프라임"})
    split["result"].candidates = {"m": good.model_copy(update={"hold_code": None}),
                                  "v": good.model_copy(update={"evidence": [quote]})}
    lines = check_rules(_units("XQ080OD01", 1, "OUTDOOR_UNIT"), [series, unread, split])
    assert {(x["verdict"], x["documentValue"]) for x in lines} == {("NOT_COMPARABLE", None)}
    assert ["원문" in x["reason"] for x in lines] == [True, False, True]         # 근거 검사를 통과한 것만 보여 준다
    assert lines[2]["reason"].endswith("원문: 실외기는 ZX 프라임")
    assert not any("XQ" in x["reason"] for x in lines)


@pytest.mark.parametrize("held, verdict", [
    (("SPEC", "indoor_unit", "="), "NOT_COMPARABLE"),
    (("SPEC", "indoor_unit", "!="), "CONDITION_UNMET"),
    (("SPEC", "outdoor_unit", "="), "CONDITION_UNMET"),
    (("SPEC", "other", "="), "NOT_COMPARABLE"),                             # 종류를 모르면 어느 목록이든 열어 둔다
    (("NOTICE", "indoor_unit", "="), "CONDITION_UNMET"),                    # 다른 문서의 보류는 상관없다
])
def test_held_allowed_model_keeps_the_list_open(held, verdict):
    role, item, operator = held
    rules = [_rule("SPEC", "indoor_unit", "model", "=", "XQ200AB01"),
             _rule(role, item, "model", operator, "XQ100AB01", status="HELD", hold="AI_OUT_OF_DOMAIN")]
    line, = [x for x in check_rules(_units("XQ100AB01", 1), rules) if x["model"] == "XQ100AB01"]
    assert line["verdict"] == verdict


def test_passing_units_give_no_lines_and_empty_inputs():
    assert check_rules(_units("XQ160OD01", 1, "OUTDOOR_UNIT", kw=46.4),
                       [_rule("SPEC", "outdoor_unit", "capacity_kw", ">=", 25.0, "kW")]) == []
    assert check_rules([], []) == []


# ---------- suggest_piping_mode ----------

def test_piping_mode_notice_first():
    s = suggest_piping_mode([_rule("SPEC", "piping", "piping_mode", "=", "REPLACE_AFTER_DEMO"),
                             _rule("NOTICE", "piping", "piping_mode", "=", "REUSE_PIPE")])
    assert s["value"] == "REUSE_PIPE" and s["evidence"][0].document_id == NOTICE


def test_piping_mode_conflict_in_notice_is_none_and_spec_fallback():
    assert suggest_piping_mode([_rule("NOTICE", "piping", "piping_mode", "=", "REUSE_PIPE"),
                                _rule("NOTICE", "piping", "piping_mode", "=", "NEW_ROUTE"),
                                _rule("SPEC", "piping", "piping_mode", "=", "REUSE_PIPE")]) is None
    s = suggest_piping_mode([_rule("SPEC", "piping", "piping_mode", "=", "REUSE_ROUTE"),
                             _rule("SPEC", "piping", "piping_mode", "=", "REUSE_ROUTE")])
    assert s["value"] == "REUSE_ROUTE" and len(s["evidence"]) == 2


def test_unreadable_notice_blocks_spec_fallback():
    failed = AIResult(role="L3", target_key="t", pair_key=None, status="HELD", hold_code="AI_NO_RESPONSE",
                      candidates={}, agreed=None, source=None, calls=[])
    spec = _rule("SPEC", "piping", "piping_mode", "=", "REUSE_PIPE")
    assert suggest_piping_mode([{"role": "NOTICE", "result": failed}, spec]) is None
    other_held = _rule("NOTICE", "other", "other", "=", "x", status="HELD", hold="AI_OUT_OF_DOMAIN")
    assert suggest_piping_mode([other_held, spec])["value"] == "REUSE_PIPE"   # 범위 밖 보류는 막지 않는다


def test_piping_mode_ignores_held_and_not_equal():
    assert suggest_piping_mode([]) is None
    assert suggest_piping_mode([_rule("NOTICE", "piping", "piping_mode", "=", "REUSE_PIPE", status="HELD",
                                      hold="AI_NO_EVIDENCE"),
                                _rule("NOTICE", "piping", "piping_mode", "!=", "NEW_ROUTE")]) is None


# ---------- 용량별 대조 (모델 코드 없는 내역서, 설계 밖) ----------

@pytest.mark.parametrize("spec,kw", [
    ("냉난방용 / 4way / 냉방기준: 6.0kw", 6.0),
    ("냉방용량: 57kw/난방용량: 63kw", 57.0),             # 냉방과 난방이 함께 있으면 냉방
    ("정격냉방: 8.3kw / 정격난방: 9.3kw / 판넬포함", 8.3),
    ("4WAY, 냉방 5.2kW", 5.2),
    ("천장형 23.3 ㎾", 23.3),
    ("25HP", None),                                     # 마력은 환산 기준이 없다
    ("16HP / 대기배출 저감장치부착 장비", None),
    ("1등급 HP 10(냉방29.2)", None),                     # 단위 없는 숫자
    ("6.0kW / 7.1kW", None),                            # 냉방 표시 없이 둘
    ("냉방 5~7kW", None),                               # 범위
    ("냉방 4kW 이상", None),                            # 조건
    ("냉방 0kW", None),
    ("", None),
    # 검토에서 나온 오판정 (난방, 소비전력, 섞인 단위, 긴 붙임표 범위, 토막)
    ("냉방/난방 7.2/8.0 kW", None),
    ("냉방 7,200 W / 난방 8.0 kW", None),
    ("냉방 소비전력 2.4kW", None),
    ("냉방능력 6.0kW / 소비전력 1.8kW", 6.0),
    ("냉방 5–7kW", None),
    ("연간 24kWh", None),
    ("AB12KWX01.1 냉방", None),
    ("XQ100AB01 / XQ200AB01 / 냉방 6 kW", None),        # 모델이 모호한 행은 용량으로 넘기지 않는다
    ("XQ100AB01 냉방 6 kW", None),
    ("ZX-100A / ZX-100B / 냉방 7.2 kW", None),          # 8자보다 짧은 모델 토막
    ("냉방 7200 W / HEATING 8.0 kW", None),
    ("냉방 5kW – 7kW / 난방 8kW", None),
    ("연간 6 kW·h", None),
    ("천장형 4WAY 냉방 6.0kW", 6.0),                    # 숫자가 하나인 형식 글자는 모델이 아니다
    ("천장형 4WAY R410A 냉방 6.0kW", None),             # 영문과 숫자가 둘 이상 섞인 토막은 모델일 수 있어 보류
    ("XQ72 냉방 7.2 kW", None),
    ("냉방 Input 2.5 kW / 난방 8.1 kW", None),
    ("냉방 2.5 kW (입력) / 난방 8.1 kW", None),
    ("냉방 6.0/8.0 kW", None),
    ("냉방 ≤ 7.2 kW / 난방 8.1 kW", None),
    ("냉방 > 6.0kW", None), ("냉방 < 6.0kW", None),
    ("냉방 7200 W (난방 8.0 kW)", None),          # 냉방 칸에 난방 값이 함께 있다
    ("냉방출력 6.0kW / 난방출력 6.8kW", 6.0),           # 처음 보는 꼬리말도 같은 규칙으로 읽는다
    ("정격 냉방 (표준) 7.2kW / 난방 8.1kW", 7.2),
    ("냉방 입력 1.9kW / 난방 8.1kW", None),
    ("냉방 9.0kW / 냉방 소비전력 2.5kW", 9.0),
])
def test_capacity_from_spec(spec, kw):
    assert capacity_from_spec(spec) == kw


@pytest.mark.parametrize("item,kind", [
    ("GHP 실외기", "OUTDOOR_UNIT"), ("시스템 냉난방기 실내기", "INDOOR_UNIT"), ("멀티 실외기(에너지효율 1등급)", "OUTDOOR_UNIT"),
    ("천장형 냉난방기(4way)", None), ("실내기 및 실외기", None), ("", None),
    ("실외기 제외 냉난방기", None), ("실내기(판넬 별도)", "INDOOR_UNIT"),
    ("기계실 내 실외기", "OUTDOOR_UNIT"), ("실 외 / 실 내 기", None),
    ("실 외 기", "OUTDOOR_UNIT"), ("기계실 내 기존 실외기", "OUTDOOR_UNIT"), ("기계실 내 기존 장비", None),
])
def test_kind_from_item(item, kind):
    assert kind_from_item(item) == kind


def test_capacity_rows_compared_per_kind():
    rows = [_row(5, "냉방기준: 4.0kw", 6, item="시스템 냉난방기 실내기"),
            _row(6, "냉방기준: 6.0kw", 16, item="시스템 냉난방기 실내기"),
            _row(7, "냉방기준: 11.0kw", 4, item="시스템 냉난방기 실내기"),
            _row(8, "25HP", 2, item="GHP 실외기")]
    units = (_cap_units(4.0, 5) + _cap_units(6.0, 16) + _cap_units(11.02, 4)     # 11.02는 허용치 안이라 11.0
             + _cap_units(7.2, 1) + _units(None, 2, "OUTDOOR_UNIT"))
    out = compare_boq(units, rows)
    lines = _by_capacity(out)
    four = lines[("INDOOR_UNIT", 4.0)]
    assert (four["verdict"], four["drawingValue"], four["documentValue"], four["difference"]) == ("DIFFERENT", "5", "6", "+1")
    assert four["model"] is None and four["evidence"][0].location["cell"] == "F5" and len(four["unitKeys"]) == 5
    assert lines[("INDOOR_UNIT", 6.0)]["verdict"] == "MATCH"
    assert lines[("INDOOR_UNIT", 11.0)]["verdict"] == "MATCH" and len(lines[("INDOOR_UNIT", 11.0)]["unitKeys"]) == 4
    extra = lines[("INDOOR_UNIT", 7.2)]                 # 도면에만 있는 용량
    assert (extra["verdict"], extra["documentValue"], extra["difference"]) == ("DIFFERENT", "0", "-1")
    # 실외기 마력 행과 모델 모르는 실외기는 실내기 줄을 막지 않고 따로 남는다
    rest = [x for x in out if x["capacityKw"] is None]
    assert [x["verdict"] for x in rest] == ["NOT_COMPARABLE", "NOT_COMPARABLE"]
    assert "모델명이나 용량을 읽지 못함" in rest[0]["reason"] and rest[0]["evidence"][0].location["cell"] == "F8"
    assert "도면 장비 2대의 모델을 모름" == rest[1]["reason"]


def test_drawing_units_without_capacity_hold_only_their_kind():
    rows = [_row(5, "냉방기준: 6.0kw", 3, item="실내기"), _row(6, "XQ200OD01", 1, item="실외기")]
    units = _units(None, 3) + _units("XQ200OD01", 1, "OUTDOOR_UNIT")
    out = compare_boq(units, rows)
    six = _by_capacity(out)[("INDOOR_UNIT", 6.0)]
    assert six["verdict"] == "NOT_COMPARABLE" and "용량을 모르는 장비가 3대" in six["reason"]
    assert (six["documentValue"], six["difference"]) == ("3", None)
    assert _by_model(out)["XQ200OD01"]["verdict"] == "MATCH"
    assert out[-1]["kind"] == "INDOOR_UNIT" and out[-1]["reason"].startswith("도면 실내기 3대의 용량을 모르")
    assert len(out[-1]["unitKeys"]) == 3


@pytest.mark.parametrize("model_item", ["실내기", "장비"])     # 종류를 모르는 모델 행은 어느 종류든 될 수 있다
def test_capacity_rows_mixed_with_model_rows_are_unknown(model_item):
    rows = [_row(5, "XQ100AB01", 1, item=model_item), _row(6, "냉방 6.0kW", 2, item="실내기")]
    out = compare_boq(_units("XQ100AB01", 1) + _cap_units(6.0, 2), rows)
    assert not _by_capacity(out)
    assert _by_model(out)["XQ100AB01"]["verdict"] == "NOT_COMPARABLE"
    assert [x["reason"] for x in out[1:]] == ["내역서 장비 행 1개가 보류되었거나 모델명을 읽지 못함",
                                               "도면 장비 2대의 모델을 모름"]


def test_unknown_row_of_known_kind_does_not_block_other_kind_models():
    rows = [_row(5, "XQ100AB01", 2, item="실내기"), _row(6, "25HP", 1, item="GHP 실외기")]
    lines = _by_model(compare_boq(_units("XQ100AB01", 2) + _units(None, 1, "OUTDOOR_UNIT"), rows))
    assert lines["XQ100AB01"]["verdict"] == "MATCH"
    assert lines[None]["verdict"] == "NOT_COMPARABLE"


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("caps,units", [((6.0, 6.025), (6.0, 6.01)), ((3.20, 3.23), (3.22,))])   # 3.22-3.20은 경계값
def test_capacities_within_tolerance_of_each_other_are_held(order, caps, units):
    rows = [_row(5 + i, f"냉방 {c}kW", 1, item="실내기") for i, c in enumerate(caps)][::order]
    out = compare_boq([u for i, c in enumerate(units) for u in _cap_units(c, 1, start=i)], rows)
    assert all(x["verdict"] == "NOT_COMPARABLE" for x in out if x["capacityKw"] in caps)
    assert out[-1]["kind"] == "INDOOR_UNIT" and "용량" in out[-1]["reason"]


def test_ambiguous_model_row_is_not_capacity():
    rows = [_row(5, "XQ100AB01 / XQ200AB01 / 냉방 6 kW", 1, item="실내기")]
    out = compare_boq(_units("XQ300AB01", 1, kw=6.0), rows)
    assert not _by_capacity(out) and {x["verdict"] for x in out} == {"NOT_COMPARABLE"}


def test_conflicted_sheet_row_kind_is_unknown():
    cols = [_result({"type": "COLUMNS", "sheet": "갑", "item": col, "spec": "B", "unit": "C", "qty": "D"},
                    Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "갑", "cell": "A1"})) for col in ("A", "E")]
    rows = [*cols, _row(5, "25HP", 1, item="실외기", sheet="갑"), _row(6, "XQ100AB01", 1, item="실내기", sheet="을")]
    lines = _by_model(compare_boq(_units("XQ100AB01", 1), rows))
    assert lines["XQ100AB01"]["verdict"] == "NOT_COMPARABLE"          # 충돌 시트 행은 어느 종류든 될 수 있다


def test_kindless_drawing_unit_holds_capacity_lines():
    units = _cap_units(6.0, 1) + [{"key": "K", "kind": None, "model": "XQ300AB01", "capacityKw": 6.0}]
    out = compare_boq(units, [_row(5, "냉방 6.0kW", 1, item="실내기")])
    six = _by_capacity(out)[("INDOOR_UNIT", 6.0)]
    assert six["verdict"] == "NOT_COMPARABLE" and "종류를 모르는 장비가 1대" in six["reason"]
    model = _by_model(out)["XQ300AB01"]                 # 그 장비가 용량 행의 1대일 수 있다
    assert model["verdict"] == "NOT_COMPARABLE" and model["difference"] is None


def test_conflicted_sheet_without_equipment_rows_still_blocks():
    cols = [_result({"type": "COLUMNS", "sheet": "갑", "item": col, "spec": "B", "unit": "C", "qty": "D"},
                    Evidence(kind="XLSX", document_id=BOQ, location={"sheet": "갑", "cell": f"{col}1"}))
            for col in ("A", "E")]
    rows = [*cols, _row(5, "XQ100AB01", 1, kind="OTHER", sheet="갑"), _row(6, "XQ100AB01", 1, sheet="을")]
    out = compare_boq(_units("XQ100AB01", 1), rows)
    assert _by_model(out)["XQ100AB01"]["verdict"] == "NOT_COMPARABLE"
    assert {e.location["cell"] for e in out[-1]["evidence"]} == {"A1", "E1"}
