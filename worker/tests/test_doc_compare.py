"""S5-C 문서 대조 순수 함수. 모델명은 지어낸 이름이다."""
import time
from uuid import uuid4

import pytest

from worker.doc_compare import check_rules, compare_boq, model_from_spec, suggest_piping_mode
from worker.roles.contract import AIResult, Candidate, Evidence

BOQ, NOTICE, SPEC = uuid4(), uuid4(), uuid4()


def _result(value: dict, ev: Evidence, status="PENDING", hold=None) -> AIResult:
    return AIResult(role="L2", target_key="t", pair_key="p", status=status, hold_code=hold, agreed=None,
                    candidates={"m": Candidate(value=value, raw={}, evidence=[ev], hold_code=hold)},
                    source=ev, calls=[])


def _row(row, spec, qty, cls="ITEM", kind="EQUIPMENT", unit="EA", sheet="내역", **kw) -> AIResult:
    ev = Evidence(kind="XLSX", document_id=BOQ, location={"sheet": sheet, "cell": f"F{row}"}, quote=str(qty))
    return _result({"type": "ROW", "sheet": sheet, "row": row, "class": cls, "kind": kind, "item": "장비",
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
