"""역할 모듈 계약 1.2의 타입과 공통 정규화, G2, 스키마 허용 범위 검사."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from worker.roles import contract as C


def test_contract_version():
    assert C.CONTRACT_VERSION == "1.2"


def test_enums_match_design():
    assert len(C.LAYER_ROLES) == 12 and "LEGEND_TABLE" in C.LAYER_ROLES
    assert C.ROW_CLASSES == ("SECTION", "ITEM", "SUBTOTAL")
    assert C.ROW_KINDS == ("EQUIPMENT", "PIPE", "OTHER", "NONE")
    assert C.L3_ATTRIBUTES == ("piping_mode", "model", "capacity_kw")
    assert C.L3_ITEMS == ("outdoor_unit", "indoor_unit", "piping")
    assert C.HOLD_PRIORITY[0] == "AI_DISABLED" and C.HOLD_PRIORITY[-1] == "AI_CONFLICT"


@pytest.mark.parametrize("raw, expected", [
    ("  냉매배관\n  Ø15.88  ", "냉매배관 Ø15.88"),
    ("ＡＢＣ　１２３", "ABC 123"),
    ("φ9.52 ø6.35 Φ12.7 ∅19.05 ϕ22.22", "Ø9.52 Ø6.35 Ø12.7 Ø19.05 Ø22.22"),
    ("□2 ① 배관 25㎜", "□2 ① 배관 25㎜"),        # 전각 말고 다른 호환 문자는 바꾸지 않는다
    ("￦100 ＄", "₩100 $"),            # 전각 원화 기호와 달러 기호
    ("배관", "배관"),     # 분해형(NFD) 한글은 조합형으로
])
def test_normalize_text(raw, expected):
    assert C.normalize_text(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("㎜", "mm"), ("KW", "kW"), ("kw", "kW"), ("㎾", "kW"), ("w", "W"), ("°C", "℃"), ("°c", "℃"), ("℃", "℃"),
    ("mpa", "MPa"),
    (" kg ", "kg"), ("EA", "EA"),
])
def test_normalize_unit(raw, expected):
    assert C.normalize_unit(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("28", 28.0), ("1,500", 1500.0), ("12,345,678.5", 12345678.5), ("-3.5", -3.5), (" ２８ ", 28.0),
    ("1,2", None), ("1,", None), ("1,2,3", None), ("abc", None), ("", None), ("28kW", None), ("9" * 310, None)])
def test_parse_number_accepts_only_thousands_commas(raw, expected):
    assert C.parse_number(raw) == expected


def test_in_domain_uses_normalized_value():
    assert C.in_domain(" REUSE_PIPE ", C.PIPING_MODES)
    assert not C.in_domain("REUSE", C.PIPING_MODES)


def test_quote_in_source_ignores_line_breaks_and_width():
    source = "제3조 실외기는\n기존 배관을   재사용한다."
    assert C.quote_in_source("실외기는 기존 배관을 재사용한다", source)
    assert not C.quote_in_source("실외기는 신규 배관을 설치한다", source)
    assert not C.quote_in_source("", source)
    assert not C.quote_in_source(None, source)


def test_document_ref_revision_label_is_optional():
    doc = C.DocumentRef(id=uuid4(), role="SPEC", file_name="a.pdf", extension="pdf")
    assert doc.revision_label is None


def test_evidence_requires_document_except_manual():
    with pytest.raises(ValidationError):
        C.Evidence(kind="PDF", document_id=None, location={"page": 1, "clause_no": "1"})
    C.Evidence(kind="MANUAL", document_id=None, location={"note": "현장 실측"})


def test_evidence_requires_location_keys():
    with pytest.raises(ValidationError):
        C.Evidence(kind="XLSX", document_id=uuid4(), location={"sheet": "내역"})
    C.Evidence(kind="XLSX", document_id=uuid4(), location={"sheet": "내역", "cell": "E12"})


@pytest.mark.parametrize("location", [
    {"sheet": "", "cell": "E12"}, {"sheet": "내역", "cell": "A0"}, {"sheet": "내역", "cell": "e12"},
    {"sheet": "내역", "cell": "12"}, {"sheet": "내역", "cell": 12}, {"sheet": "내역", "cell": "XFE1"},
    {"sheet": "내역", "cell": "A1048577"}, {"sheet": "내역", "cell": "A1\n"}])
def test_xlsx_evidence_needs_sheet_and_a1_cell(location):
    with pytest.raises(ValidationError):
        C.Evidence(kind="XLSX", document_id=uuid4(), location=location)


def test_xlsx_evidence_accepts_sheet_edge():
    C.Evidence(kind="XLSX", document_id=uuid4(), location={"sheet": "내역", "cell": "XFD1048576"})


def test_task_source_is_required_except_l5_e1():
    part = [C.Part(kind="text", text="x")]
    with pytest.raises(ValidationError):
        C.AITask(role="L3", target_key="t", parts=part, source=None, affects_output=True)
    C.AITask(role="L5", target_key="t", parts=part, source=None, affects_output=False)


def test_role_input_error_keeps_fields():
    doc_id = uuid4()
    e = C.RoleInputError("ENCRYPTED", doc_id, "암호가 걸린 문서")
    assert (e.code, e.document_id, e.detail) == ("ENCRYPTED", doc_id, "암호가 걸린 문서")


def test_schema_violations_accepts_allowed_subset():
    schema = {"type": "object", "properties": {"a": {"type": "string", "enum": ["x"]},
                                               "b": {"type": "array", "items": {"type": "integer"}}},
              "required": ["a", "b"], "additionalProperties": False}
    assert C.schema_violations(schema) == []


def OBJ(sub: dict) -> dict:  # noqa: N802
    return {"type": "object", "properties": {"a": sub}, "required": ["a"], "additionalProperties": False}


@pytest.mark.parametrize("schema, where", [
    ({"type": "object", "properties": {"a": {"type": "string"}}, "required": [], "additionalProperties": False},
     "$.required"),
    ({"type": "object", "properties": {}, "required": []}, "$.additionalProperties"),
    ({"type": "object", "properties": {"a": {"anyOf": [{"type": "string"}]}}, "required": ["a"],
      "additionalProperties": False}, "$.a.anyOf"),
    ({"type": ["string", "null"]}, "$.type"),
    ({"type": "array", "items": {"type": "string"}}, "$.type"),
    (OBJ({"type": "string", "pattern": "^A"}), "$.a.pattern"),
    ({"type": "string", "enum": "ABC"}, "$ JSON Schema"),
    ({"type": "object", "properties": {"a": {"type": "string"}}, "required": "a", "additionalProperties": False},
     "$ JSON Schema"),
    ({"type": "object", "properties": [], "required": [], "additionalProperties": False}, "$ JSON Schema"),
    (OBJ({"type": "array", "items": True}), "$.a[] 불리언"),
    ({"type": "object", "properties": {"a": False}, "required": ["a"], "additionalProperties": False}, "$.a 불리언"),
])
def test_schema_violations_rejects_outside_subset(schema, where):
    assert any(v.startswith(where) for v in C.schema_violations(schema))
