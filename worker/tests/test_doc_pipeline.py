"""문서 대조 파이프라인을 작은 엑셀과 PDF로 시험한다."""
import json
from uuid import uuid4

import pytest
from openpyxl import Workbook

from worker.doc_pipeline import _document_value, run_doc_compare, suggest_from_docs
from worker.gateway.budget import Budget
from worker.gateway.context import WorkerContext
from worker.gateway.providers.fake import FakeProvider
from worker.roles.contract import AIResult, Candidate, Evidence, RoleLimits
from worker.roles.l2_boq.module import MODULE as L2
from worker.roles.l3_spec.module import MODULE as L3
from worker.roles.l3_spec.tests.l3_minipdf import write_pdf


def _doc(role, path, file_name=None):
    return {"documentId": uuid4(), "role": role, "fileName": file_name or path.name, "path": path}


def _xlsx(path, rows, sheet="내역"):
    workbook = Workbook()
    workbook.active.title = sheet
    for row in rows:
        workbook.active.append(row)
    workbook.save(path)
    return path


@pytest.fixture
def boq(tmp_path):
    path = _xlsx(tmp_path / "download.xlsx", [
        ["품명", "규격", "단위", "수량"],
        ["실내기", "XQ100AB01", "대", 1],
        ["실외기", "XQ200AB01", "대", 2],
        ["실내기", "XQ400AB01", "대", 1],
    ])
    return _doc("BOQ", path, "내역.XLSX")


BOQ_REPLY = {
    "task": "BOQ_MAP", "columns": {"item": "A", "spec": "B", "unit": "C", "qty": "D"},
    "rows": [{"row": row, "class": "ITEM", "kind": "EQUIPMENT"} for row in (2, 3, 4)],
}

UNITS = [
    {"key": "U1", "kind": "INDOOR_UNIT", "model": "XQ100AB01", "capacityKw": 5},
    {"key": "U2", "kind": "OUTDOOR_UNIT", "model": "XQ200AB01", "capacityKw": 20},
    {"key": "U3", "kind": "INDOOR_UNIT", "model": "XQ300AB01", "capacityKw": 7},
]


def _pdf_doc(tmp_path, role, text):
    return _doc(role, write_pdf(tmp_path / f"{role}.pdf", [["1. Work", f"1) {text}"]]))


def _rule(item, attr, op, value, quote, unit=""):
    return {"clause_no": "1. 1)", "item": item, "attribute": attr, "operator": op,
            "value": value, "unit": unit, "quote": quote}


def _spec_reply(*rules):
    return {"task": "SPEC_RULES", "rules": list(rules)}


def _budget(calls=20):
    return Budget(calls, 60, 1.0, {"fake": (0, 0), "check": (0, 0)})


def _ctx(role):
    return WorkerContext(uuid4(), [], RoleLimits())


def test_verified_rows_for_equipment_are_separate_from_drawing(tmp_path, boq):
    from worker import doc_equipment

    quote = "Outdoor unit must use XQ200AB01"
    spec = _pdf_doc(tmp_path, "SPEC", quote)
    reply = _spec_reply(_rule("outdoor_unit", "model", "=", "XQ200AB01", quote))
    verified = []
    run_doc_compare(UNITS, [boq, spec], _ctx, {"L2": FakeProvider([BOQ_REPLY]), "L3": FakeProvider([reply])},
                    _budget(), verified=verified)
    rows = doc_equipment._verified_rows(verified, [])
    assert [r.model for r in rows] == ["XQ100AB01", "XQ200AB01", "XQ400AB01", "XQ200AB01"]
    assert not any(r.uncertain for r in rows)
    assert rows[0].ref["location"] == {"sheet": "내역", "cell": "D2"}
    assert rows[-1].ref["location"]["page"] == 1


def test_compare_returns_items_and_document_values(tmp_path, boq):
    models = "Outdoor unit XQ500AB01, XQ600AB01"
    capacity = "Outdoor unit capacity at least 25 kW"
    notice = _pdf_doc(tmp_path, "NOTICE", models)
    spec = _pdf_doc(tmp_path, "SPEC", capacity)
    model_reply = _spec_reply(_rule("outdoor_unit", "model", "=", "XQ500AB01,XQ600AB01", models))
    capacity_reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", capacity, "kW"))

    def compare():
        budget = _budget()
        providers = {"L2": FakeProvider([BOQ_REPLY]),
                     "L3": FakeProvider([model_reply, model_reply, capacity_reply])}
        result = run_doc_compare(UNITS, [boq, notice, notice, spec], _ctx, providers, budget)
        assert budget.calls == 4
        return result

    result = compare()
    assert result["optionalDocFailed"] is False
    items = {item["targetKey"]: item for item in result["items"]}
    rule_key = "compare:rule:OUTDOOR_UNIT:XQ200AB01"
    assert list(items) == [
        "compare:boq:XQ100AB01", "compare:boq:XQ200AB01", "compare:boq:XQ300AB01", "compare:boq:XQ400AB01",
        rule_key, f"{rule_key}#2",
    ]
    assert list(items) == [item["targetKey"] for item in compare()["items"]]
    assert all(item["status"] == "PENDING" and item["shdRequired"] is False and item["holdCode"] is None
               for item in result["items"])
    xlsx_ref = {"documentId": boq["documentId"], "kind": "XLSX", "location": {"sheet": "내역", "cell": "D2"}}
    assert items["compare:boq:XQ100AB01"] == {
        "targetKey": "compare:boq:XQ100AB01", "kind": "COMPARISON", "status": "PENDING", "shdRequired": False,
        "verdict": "MATCH", "holdCode": None, "unitKeys": ["U1"], "sourceRefs": [xlsx_ref],
        "original": {"valueType": "COMPARISON", "drawingValue": "1", "documentValue": "1", "unit": "대",
                     "difference": None, "kind": "INDOOR_UNIT", "model": "XQ100AB01", "capacityKw": None,
                     "reason": None},
    }
    for model, difference in (("XQ200AB01", "+1"), ("XQ300AB01", "-1"), ("XQ400AB01", "+1")):
        item = items[f"compare:boq:{model}"]
        assert item["verdict"] == "DIFFERENT" and item["original"]["difference"] == difference
        assert item["original"]["model"] == model
    assert items[rule_key]["verdict"] == items[f"{rule_key}#2"]["verdict"] == "CONDITION_UNMET"
    assert items[rule_key]["original"]["documentValue"] == ">= 25"
    assert items[f"{rule_key}#2"]["original"]["documentValue"] == "= XQ500AB01,XQ600AB01"
    notice_ref = {"documentId": notice["documentId"], "kind": "PDF",
                  "location": {"page": 1, "clauseNo": "1. 1)", "area": None}}
    assert items[f"{rule_key}#2"]["sourceRefs"] == [notice_ref]

    values = {value["valueKey"]: value for value in result["documentValues"]}
    assert len(result["documentValues"]) == 7 and all(value["rawValue"] for value in values.values())
    assert values["boq:내역:columns"]["normalized"]["type"] == "COLUMNS"
    row = values["boq:내역:row:2"]
    assert (row["rawValue"], row["sourceRef"], row["condition"]) == ("1", xlsx_ref, None)
    rule = values["spec:outdoor_unit:model"]
    assert (rule["rawValue"], rule["sourceRef"], rule["normalized"]) == (models, notice_ref, None)
    assert rule["condition"]["ai"] == {
        "role": "L3", "status": "PENDING", "hold_code": None, "agreed": None,
        "candidates": {"fake": {
            "value": {"item": "outdoor_unit", "attribute": "model", "operator": "=",
                      "value": "XQ500AB01,XQ600AB01", "unit": ""},
            "raw": model_reply["rules"][0],
            "evidence": [{"kind": "PDF", "document_id": str(notice["documentId"]),
                          "location": {"page": 1, "clause_no": "1. 1)", "chunk": 0}, "quote": models}],
            "hold_code": None,
        }},
    }


@pytest.mark.parametrize("has_rule", [True, False])
def test_suggest_uses_only_pdf_roles(tmp_path, boq, has_rule):
    quote = "Reuse existing pipe"
    notice = _pdf_doc(tmp_path, "NOTICE", quote)
    reply = _spec_reply(_rule("piping", "piping_mode", "=", "REUSE_PIPE", quote)) if has_rule else _spec_reply()
    result = suggest_from_docs([boq, notice], _ctx, {"L3": FakeProvider([reply])}, _budget())
    assert result == {
        "pipingMode": {
            "value": "REUSE_PIPE", "evidenceText": quote,
            "sourceRef": {"documentId": notice["documentId"], "kind": "PDF",
                          "location": {"page": 1, "clauseNo": "1. 1)", "area": None}},
        } if has_rule else None,
        "optionalDocFailed": False,
    }


@pytest.mark.parametrize("invalid", ["\x00", "\ud800"])
def test_piping_mode_evidence_drops_invalid_storage_characters(tmp_path, invalid, monkeypatch):
    quote = "Reuse existing pipe"
    notice = _pdf_doc(tmp_path, "NOTICE", quote)
    source_text = L3.source_text
    monkeypatch.setattr(L3, "source_text", lambda priv, no: source_text(priv, no) + invalid)
    reply = _spec_reply(_rule("piping", "piping_mode", "=", "REUSE_PIPE", quote + invalid))
    result = suggest_from_docs([notice], _ctx, {"L3": FakeProvider([reply])}, _budget())

    assert result["pipingMode"]["value"] == "REUSE_PIPE"
    assert result["pipingMode"]["evidenceText"] == quote


def test_held_result_with_and_without_candidates(tmp_path, boq):
    quote = "Outdoor unit capacity 25 HP"
    spec = _pdf_doc(tmp_path, "SPEC", quote)
    reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", quote, "HP"))
    providers = {"L2": FakeProvider([]), "L3": FakeProvider([reply])}
    result = run_doc_compare(UNITS, [spec, boq], _ctx, providers, _budget(calls=2))
    assert result["optionalDocFailed"] is True
    assert providers["L2"].requests == []
    assert {item["holdCode"] for item in result["items"]} == {None, "AI_OUT_OF_DOMAIN"}
    assert all(item["verdict"] == "NOT_COMPARABLE" and item["status"] == "HELD" and item["original"]["reason"]
               for item in result["items"])
    value, = result["documentValues"]
    assert value["rawValue"] == quote and value["valueKey"] == "spec:outdoor_unit:capacity_kw"
    assert value["condition"]["ai"]["status"] == "HELD"
    assert value["condition"]["ai"]["hold_code"] == "AI_OUT_OF_DOMAIN"


def test_exhausted_before_reading_does_not_render_unlocated_holds(tmp_path, boq):
    spec = _pdf_doc(tmp_path, "SPEC", "Indoor unit model XQ100AB01")
    result = run_doc_compare(UNITS, [boq, spec], _ctx, {"L2": FakeProvider([]), "L3": FakeProvider([])}, _budget(calls=0))
    assert result["optionalDocFailed"]
    item, = result["items"]
    assert item["targetKey"] == "doc-hold:boq-incomplete" and item["holdCode"] is None and item["sourceRefs"] == []


def test_incomplete_model_allowlist_does_not_hide_independent_document_rule(tmp_path, monkeypatch):
    spec = _pdf_doc(tmp_path, "SPEC", "Indoor unit model XQ100AB01")
    notice = _pdf_doc(tmp_path, "NOTICE", "Outdoor unit capacity at least 25 kW")
    spec_reply = _spec_reply(_rule("indoor_unit", "model", "=", "XQ100AB01", "Indoor unit model XQ100AB01"))
    notice_reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", "Outdoor unit capacity at least 25 kW", "kW"))
    prepare = L3.prepare

    def split(ctx, doc):
        task, = prepare(ctx, doc)
        return [task, task.model_copy(update={"target_key": task.target_key + ":extra"})] if doc.role == "SPEC" else [task]

    monkeypatch.setattr(L3, "prepare", split)
    result = run_doc_compare(UNITS, [spec, notice], _ctx,
                             {"L3": FakeProvider([spec_reply, None, None, notice_reply])}, _budget())
    assert result["optionalDocFailed"]
    assert {item["original"]["model"] for item in result["items"] if item["verdict"] == "CONDITION_UNMET"} == {"XQ200AB01"}
    assert any(item["verdict"] == "NOT_COMPARABLE" and item["sourceRefs"] for item in result["items"])
    assert len(result["documentValues"]) == 2


def test_failed_boq_chunk_keeps_good_values_and_other_rules(tmp_path, boq, monkeypatch):
    spec = _pdf_doc(tmp_path, "SPEC", "Outdoor unit capacity at least 25 kW")
    reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", "Outdoor unit capacity at least 25 kW", "kW"))
    prepare = L2.prepare

    def split(ctx, doc):
        task, = prepare(ctx, doc)
        return [task, task.model_copy(update={"target_key": task.target_key + ":extra"})]

    monkeypatch.setattr(L2, "prepare", split)
    result = run_doc_compare(UNITS, [boq, spec], _ctx,
                             {"L2": FakeProvider([BOQ_REPLY, None, None]), "L3": FakeProvider([reply])}, _budget())
    assert result["optionalDocFailed"]
    assert {value["sourceRef"]["kind"] for value in result["documentValues"]} == {"XLSX", "PDF"}
    assert {item["verdict"] for item in result["items"]} == {"NOT_COMPARABLE", "CONDITION_UNMET"}
    held = next(item for item in result["items"] if item["verdict"] == "NOT_COMPARABLE")
    assert held["holdCode"] == "AI_NO_RESPONSE" and held["sourceRefs"][0]["kind"] == "XLSX"


def test_document_postprocessing_exception_preserves_other_results(tmp_path, boq, monkeypatch):
    spec = _pdf_doc(tmp_path, "SPEC", "Outdoor unit capacity at least 25 kW")

    def invalid_response(*_):
        raise ValueError("시험 후처리 실패")

    monkeypatch.setattr(L3, "postprocess", invalid_response)
    reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", "Outdoor unit capacity at least 25 kW", "kW"))
    result = run_doc_compare(UNITS, [spec, boq], _ctx,
                             {"L3": FakeProvider([reply]), "L2": FakeProvider([BOQ_REPLY])}, _budget())
    assert result["optionalDocFailed"]
    assert result["items"] and all(item["targetKey"].startswith("compare:boq:") for item in result["items"])


def test_lease_checkpoint_exception_is_not_a_document_failure(boq):
    from worker.analysis_docs import AnalysisLeaseLost

    checks = iter([True, False])
    provider = FakeProvider([BOQ_REPLY])

    def checkpoint():
        if not next(checks):
            raise AnalysisLeaseLost

    with pytest.raises(AnalysisLeaseLost):
        run_doc_compare(UNITS, [boq], _ctx, {"L2": provider}, _budget(), checkpoint=checkpoint)
    assert provider.requests == []


def test_boq_value_uses_raw_row_when_quote_is_missing(boq):
    missing_row = {"row": 9, "class": "ITEM", "kind": "EQUIPMENT"}
    provider = FakeProvider([{**BOQ_REPLY, "rows": [missing_row]}])
    result = run_doc_compare(UNITS, [boq], _ctx, {"L2": provider}, _budget())
    row = next(value for value in result["documentValues"] if value["valueKey"] == "boq:내역:row:9")
    assert json.loads(row["rawValue"]) == missing_row
    assert row["normalized"]["ai"]["status"] == "HELD"


def _value_result(role, value, raw, quote):
    if role == "L2":
        kind, location = "XLSX", {"sheet": "내역", "cell": "D2"}
    else:
        kind, location = "PDF", {"page": 1, "clause_no": "1."}
    evidence = Evidence(kind=kind, document_id=uuid4(), location=location, quote=quote)
    candidate = Candidate(value=value, raw=raw, evidence=[evidence])
    return AIResult(role=role, target_key="t", pair_key="p", status="PENDING", hold_code=None, agreed=None,
                    candidates={"XQ01": candidate}, source=evidence, calls=[])


@pytest.mark.parametrize("quote", ["   ", "  1  "])
def test_boq_value_uses_raw_json_for_blank_quote(quote):
    raw = {"item": "실내기", "qty": 1}
    result = _value_result("L2", {"type": "ROW", "sheet": "내역", "row": 2}, raw, quote)
    value = _document_value(result)
    assert value is not None
    assert value["rawValue"] == (quote if quote.strip() else json.dumps(raw, ensure_ascii=False))


@pytest.mark.parametrize(("raw_quote", "evidence_quote", "expected"), [
    ("   ", "  25 kW  ", "  25 kW  "),
    ("   ", "   ", None),
    ("  25 kW  ", "capacity 25 kW", "  25 kW  "),
])
def test_rule_value_falls_back_when_raw_quote_is_blank(raw_quote, evidence_quote, expected):
    result = _value_result("L3", {"item": "outdoor_unit", "attribute": "capacity_kw"},
                           {"quote": raw_quote}, evidence_quote)
    value = _document_value(result)
    assert (value["rawValue"] if value is not None else None) == expected


@pytest.mark.parametrize("primary_responds", [True, False])
def test_rule_value_prefers_primary_candidate(tmp_path, primary_responds):
    quote = "Outdoor unit capacity"
    spec = _pdf_doc(tmp_path, "SPEC", f"{quote} 25 kW")
    primary = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", f"{quote} 25 kW", "kW"))
    checked = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", "25 kW", "kW"))
    provider = FakeProvider([primary if primary_responds else RuntimeError("무응답")])
    verifier = FakeProvider([checked], "check")
    result = run_doc_compare(UNITS, [spec], _ctx, {"L3": provider}, _budget(), {"L3": verifier})
    value, = result["documentValues"]
    item, = result["items"]
    assert value["rawValue"] == (f"{quote} 25 kW" if primary_responds else "25 kW")
    assert set(value["condition"]["ai"]["candidates"]) == ({"fake", "check"} if primary_responds else {"check"})
    assert item["holdCode"] == (None if primary_responds else "AI_NO_RESPONSE")


@pytest.mark.parametrize("quote", ["", "\x00", "\ud800"])
def test_blank_rule_quote_is_not_stored(tmp_path, quote):
    spec = _pdf_doc(tmp_path, "SPEC", "Outdoor unit capacity 25 kW")
    reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", quote, "kW"))
    result = run_doc_compare(UNITS, [spec], _ctx, {"L3": FakeProvider([reply])}, _budget())
    assert result["documentValues"] == []


@pytest.mark.parametrize("invalid", ["\x00", "\ud800"])
def test_comparison_values_drop_invalid_storage_characters(tmp_path, invalid):
    quote = "Outdoor unit capacity 25 kW"
    spec = _pdf_doc(tmp_path, "SPEC", quote)
    reply = _spec_reply(_rule("outdoor_unit", "capacity_kw", ">=", "25", quote + invalid, "kW"))
    result = run_doc_compare(UNITS, [spec], _ctx, {"L3": FakeProvider([reply])}, _budget())

    value, = result["documentValues"]
    candidate = value["condition"]["ai"]["candidates"]["fake"]
    assert value["rawValue"] == candidate["raw"]["quote"] == candidate["evidence"][0]["quote"] == quote
    assert invalid not in json.dumps(value["condition"], ensure_ascii=False)


def test_comparison_item_keys_drop_invalid_storage_characters(boq):
    units = [{**UNITS[0], "key": "U\x001\ud800"}]
    result = run_doc_compare(units, [boq], _ctx, {"L2": FakeProvider([BOQ_REPLY])}, _budget())
    assert result["items"][0]["unitKeys"] == ["U1"]


@pytest.mark.parametrize("problem", ["broken", "empty", "blank_sheet"])
def test_bad_document_does_not_drop_other_results(tmp_path, boq, problem):
    path = tmp_path / "bad.xlsx"
    if problem == "broken":
        path.write_bytes(b"broken")
    elif problem == "blank_sheet":
        _xlsx(path, [["품명", "수량"]], sheet="   ")
    else:
        _xlsx(path, [])
    providers = {"L2": FakeProvider([BOQ_REPLY])}
    result = run_doc_compare(UNITS, [_doc("BOQ", path), boq], _ctx, providers, _budget())
    assert result["optionalDocFailed"] is True
    assert len(result["items"]) == 4 and len(result["documentValues"]) == 4


def test_bad_notice_does_not_drop_spec_suggestion(tmp_path):
    quote = "Reuse existing pipe"
    spec = _pdf_doc(tmp_path, "SPEC", quote)
    broken = tmp_path / "bad.pdf"
    broken.write_bytes(b"broken")
    provider = FakeProvider([_spec_reply(_rule("piping", "piping_mode", "=", "REUSE_PIPE", quote))])
    result = suggest_from_docs([_doc("NOTICE", broken), spec], _ctx, {"L3": provider}, _budget())
    assert result["optionalDocFailed"] is True and result["pipingMode"]["value"] == "REUSE_PIPE"


@pytest.mark.parametrize("roles", [[], ["DRAWING"]])
def test_no_document_for_either_role(roles):
    docs = [{"role": role} for role in roles]
    assert run_doc_compare(UNITS, docs, _ctx, {}, _budget()) == {
        "items": [], "documentValues": [], "optionalDocFailed": False,
    }
    assert suggest_from_docs(docs, _ctx, {}, _budget()) == {"pipingMode": None, "optionalDocFailed": False}


def test_role_context_uses_document_path_and_delegates(tmp_path, boq, monkeypatch):
    spec = _pdf_doc(tmp_path, "SPEC", "Reuse existing pipe")
    doc_id = boq["documentId"]
    boq["documentId"] = str(doc_id)
    docs = {"L2": boq, "L3": spec}
    contexts = {role: WorkerContext(uuid4(), [{"role": role}], RoleLimits(timeout_s=i))
                for i, role in enumerate(docs, start=1)}
    called = []

    def factory(role):
        called.append(role)
        return contexts[role]

    def inspect(module):
        prepare = module.prepare

        def checked(ctx, doc):
            role = module.role
            original = contexts[role]
            assert (doc.id, doc.file_name, doc.extension) == (
                doc_id if role == "L2" else spec["documentId"], docs[role]["fileName"], "xlsx" if role == "L2" else "pdf",
            )
            assert ctx.document_path(doc.id) == docs[role]["path"]
            assert ctx.analysis_id == original.analysis_id
            assert ctx.limits() is original.limits()
            assert ctx.layer_summary() is original.layer_summary()
            assert ctx.count_tokens("장비") == original.count_tokens("장비")
            with pytest.raises(NotImplementedError):
                ctx.put_image(b"", "시험")
            return prepare(ctx, doc)

        monkeypatch.setattr(module, "prepare", checked)

    inspect(L2)
    inspect(L3)
    run_doc_compare(UNITS, list(docs.values()), factory,
                    {"L2": FakeProvider([BOQ_REPLY]), "L3": FakeProvider([_spec_reply()])}, _budget())
    assert called == ["L2", "L3"]


def test_capacity_lines_keep_capacity_in_key_and_original(tmp_path):
    path = _xlsx(tmp_path / "capacity.xlsx", [
        ["품명", "규격", "단위", "수량"],
        ["시스템 냉난방기 실내기", "냉난방용 / 4way / 냉방기준: 6.0kw", "대", 2],
        ["GHP 실외기", "25HP", "대", 1],
    ])
    reply = {"task": "BOQ_MAP", "columns": {"item": "A", "spec": "B", "unit": "C", "qty": "D"},
             "rows": [{"row": row, "class": "ITEM", "kind": "EQUIPMENT"} for row in (2, 3)]}
    units = [{"key": f"I{i}", "kind": "INDOOR_UNIT", "model": None, "capacityKw": 6.0} for i in (1, 2)]
    result = run_doc_compare(units, [_doc("BOQ", path)], _ctx, {"L2": FakeProvider([reply])}, _budget())
    items = {item["targetKey"]: item for item in result["items"]}
    six = items["compare:boq:INDOOR_UNIT:6kW"]
    assert (six["verdict"], six["status"], six["unitKeys"]) == ("MATCH", "PENDING", ["I1", "I2"])
    assert six["original"]["capacityKw"] == 6.0 and six["original"]["model"] is None
    assert items["compare:boq:unknown"]["status"] == "HELD"          # 마력 행


@pytest.mark.parametrize(("location", "section"), [
    ({"clause_no": "1.", "chunk": 0}, None),
    ({"clause_no": "1.", "section": "설치", "chunk": 0}, "설치"),
])
def test_hwp_source_ref_uses_clause_and_section(location, section):
    from worker.doc_pipeline import _source_ref

    document_id = uuid4()
    evidence = Evidence(kind="HWP", document_id=document_id, location=location)
    assert _source_ref(evidence) == {
        "documentId": document_id, "kind": "HWP", "location": {"clauseNo": "1.", "section": section},
    }


# ---------- E1 시트 종류 판단 (설계 밖 제안: 내역서 부하 계산표 판정과 AI 판단) ----------

LOAD_SHEET = [["구 분", "실 명", "실면적", "건물선정 부하량", "형식", "수량", "규 격"],     # 표본 B형 머리글 낱말
              ["1층", "강의실", 30, 5000, "벽걸이", 2, "XQ100AB01"]]
BOQ_ROWS = [["품명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 1], ["실외기", "XQ200AB01", "대", 2],
            ["실내기", "XQ400AB01", "대", 1]]


def _workbook(tmp_path, sheets):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    tmp_path.mkdir(exist_ok=True)
    path = tmp_path / "sheets.xlsx"
    workbook.save(path)
    return _doc("BOQ", path)


def _sheet_reply(*sheets, kind="LOAD_CALC"):
    evidence = [{"cell": "C1", "text": "실면적"}, {"cell": "D1", "text": "부하량"}]
    return {"task": "SHEET_KIND", "sheets": [{"sheet": s, "kind": kind, "evidence": evidence, "reason": ""} for s in sheets]}


def _sheet_items(result):
    return {item["targetKey"]: item for item in result["items"] if item["targetKey"].endswith(":sheet_kind")}


def test_e1_skips_load_sheet_before_l2(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([_sheet_reply("부하")], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 1 and len(providers["L2"].requests) == 1      # L2는 내역 시트만 읽는다
    item = _sheet_items(result)["boq:부하:sheet_kind"]
    assert item["status"] == "HELD" and item["holdCode"] is None
    assert item["original"]["reason"] == "AI가 부하 계산표로 보고 대조에서 뺀 시트 '부하' (근거 C1 '실면적',D1 '건물선정 부하량')"
    assert [ref["location"]["cell"] for ref in item["sourceRefs"]] == ["A1", "C1", "D1"]
    assert not result["optionalDocFailed"]
    assert any(i["targetKey"] == "compare:boq:XQ100AB01" and i["verdict"] == "MATCH" for i in result["items"])


@pytest.mark.parametrize("code", [None, "AI_UNREADABLE", "AI_BUDGET", "AI_NO_RESPONSE"])
def test_추가_시트가_보류되면_모델별_수량은_비교_불가다(tmp_path, code):
    sheets = {"내역": BOQ_ROWS[:2]}
    replies = []
    if code == "AI_BUDGET":
        for i in range(3):
            names = [f"부하{i}{j}" for j in range(4)]
            sheets.update(dict.fromkeys(names, LOAD_SHEET))
            replies.append(_sheet_reply(*names))
    elif code == "AI_UNREADABLE":
        replies.append(_sheet_reply("추가", kind="UNSURE"))
    sheets["추가"] = [["기기", "형식", "대수", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", 2, "101", 30, 5000]]
    if code is None:
        sheets["추가"] = LOAD_SHEET
        replies.append(_sheet_reply("추가"))
    doc = _workbook(tmp_path, sheets)
    reply = {**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}
    providers = {"L2": FakeProvider([reply]), "E1": FakeProvider(replies, name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert result["documentValues"] and _sheet_items(result)["boq:추가:sheet_kind"]["holdCode"] == code
    item, = [i for i in result["items"] if i["targetKey"] == "compare:boq:XQ100AB01"]
    assert (item["original"]["drawingValue"], item["original"]["documentValue"]) == ("1", "1")
    if code is None:
        assert item["verdict"] == "MATCH"
    else:
        assert (item["verdict"], item["holdCode"]) == ("NOT_COMPARABLE", code)
        assert "추가" in item["original"]["reason"] and item["original"]["difference"] is None
        assert [ref["location"]["sheet"] for ref in item["sourceRefs"]] == ["내역", "추가"]


def test_보류된_시트가_있으면_다른_모델도_차이를_표시하지_않는다(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "추가": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([_sheet_reply("추가", kind="UNSURE")], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    lines = [i for i in result["items"] if i["targetKey"].startswith("compare:boq:")]
    assert len(lines) == 4
    assert all(i["verdict"] == "NOT_COMPARABLE" and i["original"]["difference"] is None for i in lines)
    assert all("추가" in i["original"]["reason"] for i in lines)


def test_명확한_내역에는_부하표_응답을_쓰지_않는다(tmp_path):
    rows = [BOQ_ROWS[0] + ["호실", "면적", "냉방부하"], BOQ_ROWS[1] + ["101", 30, 5000]]
    doc = _workbook(tmp_path, {"내역": rows})
    reply = _sheet_reply("내역")
    reply["sheets"][0]["evidence"] = [{"cell": "F1", "text": "면적"}, {"cell": "G1", "text": "냉방부하"}]
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]), "E1": FakeProvider([reply])}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 1 and providers["L2"].requests == []      # 부하표 답은 내역 머리글 근거로 보류
    assert _sheet_items(result)["boq:내역:sheet_kind"]["holdCode"] == "AI_NO_EVIDENCE"
    assert not any(i["verdict"] == "MATCH" for i in result["items"])


def test_without_e1_l2_reads_ambiguous_sheet_as_before(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY, BOQ_REPLY])}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert len(providers["L2"].requests) == 2 and _sheet_items(result) == {}


def test_e1_format_errors_hold_the_sheet(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([{"task": "X"}, {"task": "X"}], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 2 and len(providers["L2"].requests) == 1
    item = _sheet_items(result)["boq:부하:sheet_kind"]
    assert (item["holdCode"], item["verdict"]) == ("AI_NO_RESPONSE", "NOT_COMPARABLE")
    lines = [i for i in result["items"] if i["targetKey"].startswith("compare:boq:")]
    assert lines and all(i["verdict"] == "NOT_COMPARABLE" for i in lines)            # 응답이 잘려도 일부 시트로 일치를 내지 않는다


def test_여러_시트가_보류되면_우선순위가_높은_보류_코드를_쓴다(tmp_path):
    from worker.roles.contract import HOLD_PRIORITY
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하1": LOAD_SHEET, "부하2": LOAD_SHEET})
    reply = _sheet_reply("부하1", kind="UNSURE")                                           # 부하2는 답이 없다
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([reply], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    codes = {_sheet_items(result)[f"boq:{s}:sheet_kind"]["holdCode"] for s in ("부하1", "부하2")}
    assert codes == {"AI_UNREADABLE", "AI_NO_RESPONSE"}
    expected = next(c for c in HOLD_PRIORITY if c in codes)
    lines = [i for i in result["items"] if i["targetKey"].startswith("compare:boq:")]
    assert lines and all(i["holdCode"] == expected for i in lines if i["verdict"] == "NOT_COMPARABLE" and not i["original"]["difference"])


def test_e1_calls_stop_at_three_tasks(tmp_path):
    sheets = {"내역": BOQ_ROWS, **{f"부하{i:02d}": LOAD_SHEET for i in range(13)}}       # 4개씩 묶으면 작업 4개
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([], name="check")}    # 응답 없음 (호출 예외)
    result = run_doc_compare(UNITS, [_workbook(tmp_path, sheets)], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 3
    codes = {key: item["holdCode"] for key, item in _sheet_items(result).items()}
    assert codes == {**{f"boq:부하{i:02d}:sheet_kind": "AI_NO_RESPONSE" for i in range(12)}, "boq:부하12:sheet_kind": "AI_BUDGET"}


def test_e1_cap_spans_documents(tmp_path):
    first = _workbook(tmp_path / "a", {"내역": BOQ_ROWS, **{f"부하{i:02d}": LOAD_SHEET for i in range(12)}})   # 작업 3개
    second = _workbook(tmp_path / "b", {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY, BOQ_REPLY]), "E1": FakeProvider([], name="check")}
    result = run_doc_compare(UNITS, [first, second], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 3 and len(providers["L2"].requests) == 2    # 둘째 문서의 부하 시트는 읽지 않는다
    assert _sheet_items(result)["boq:부하:sheet_kind"]["holdCode"] == "AI_BUDGET"


def test_e1_format_retries_count_toward_the_call_cap(tmp_path):
    first = _workbook(tmp_path / "a", {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    second = _workbook(tmp_path / "b", {"내역": BOQ_ROWS, "부하2": LOAD_SHEET})
    e1 = FakeProvider([{"task": "X"}, _sheet_reply("부하"), {"task": "X"}, _sheet_reply("부하2")], name="check")
    budget = _budget()
    result = run_doc_compare(UNITS, [first, second], _ctx, {"L2": FakeProvider([BOQ_REPLY] * 2), "E1": e1}, budget)
    assert len(e1.requests) == 3 and budget.calls == 5                               # 재요청까지 3회에서 멈추고 분석 예산에도 센다
    items = _sheet_items(result)
    assert items["boq:부하:sheet_kind"]["holdCode"] is None and items["boq:부하2:sheet_kind"]["holdCode"] == "AI_BUDGET"


def test_e1_failure_keeps_l2_reading(tmp_path, monkeypatch):
    from worker.roles.l2_boq import sheet_kind

    def broken(ctx, doc):
        raise ValueError("시험용 고장")

    monkeypatch.setattr(sheet_kind.MODULE, "prepare", broken)
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY, BOQ_REPLY]), "E1": FakeProvider([], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert len(providers["L2"].requests) == 2 and _sheet_items(result) == {}         # 준비 단계 고장은 결정 없이 지금처럼 읽는다
    assert not result["optionalDocFailed"]


def test_e1_호출이_실패하면_시트를_보류하고_수량을_비교하지_않는다(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([TimeoutError("시간 초과")], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 1 and len(providers["L2"].requests) == 1   # 보류 시트는 L2가 읽지 않는다
    assert _sheet_items(result)["boq:부하:sheet_kind"]["holdCode"] == "AI_NO_RESPONSE"
    lines = [i for i in result["items"] if i["targetKey"].startswith("compare:boq:")]
    assert lines and all(i["verdict"] == "NOT_COMPARABLE" and "부하" in i["original"]["reason"] for i in lines)


PRICE_BELOW = ([["구분", "실명", "실면적", "건물선정 부하량", "형식", "수량", "규격"]]
               + [["1층", f"{i}호", 30, 5000, "벽걸이", 1, "XQ100AB01"] for i in range(7)]
               + [["구분", "규격", "수량", "금액"], ["실내기", "XQ100AB01", 2, 200000]])


@pytest.mark.parametrize("rows, cells", [
    (PRICE_BELOW, (("C1", "실면적"), ("D1", "건물선정 부하량"))),                                       # 뒤쪽 금액 내역표
    ([["호실", "면적", "냉방부하", "장비 내역"], ["101호", 30, 5000], ["기기", "형식", "대수"], ["실내기", "XQ100AB01", 2]],
     (("B1", "면적"), ("C1", "냉방부하"))),                                                            # 모델명 대신 형식
    ([["호실", "면적", "냉방부하", "장비 내역"], ["101호", "30㎡", "5kW"], ["기기", "모델명", "수량"], ["실내기", "XQ100AB01", 2]],
     (("B1", "면적"), ("C1", "냉방부하"))),                                                            # 단위가 붙은 부하 데이터
])
def test_부하_데이터_아래_장비표는_부하_근거만으로_빼지_않는다(tmp_path, rows, cells):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "추가": rows})
    reply = _sheet_reply("추가")
    reply["sheets"][0]["evidence"] = [{"cell": c, "text": t} for c, t in cells]
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]), "E1": FakeProvider([reply], name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 1 and _sheet_items(result)["boq:추가:sheet_kind"]["holdCode"] == "AI_NO_EVIDENCE"
    item, = [i for i in result["items"] if i["targetKey"] == "compare:boq:XQ100AB01"]
    assert item["verdict"] == "NOT_COMPARABLE"                                              # 추가 2대를 빼고 일치로 보지 않는다


def test_시트_보류와_장비_미확인_사유를_함께_남긴다(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([TimeoutError("시간 초과")], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget(), unknown_equipment=True)
    keys = {i["targetKey"] for i in result["items"]}
    assert {"doc-hold:boq-incomplete", "doc-hold:boq-equipment", "boq:부하:sheet_kind"} <= keys


def test_내역_묶음_실패와_시트_보류_사유를_함께_남긴다(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([TimeoutError("시간 초과")]), "E1": FakeProvider([TimeoutError("시간 초과")], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    held, = [i for i in result["items"] if i["targetKey"] == "doc-hold:boq-incomplete"]
    assert "일부 묶음을 읽지 못해" in held["original"]["reason"] and "'부하' 보류" in held["original"]["reason"]


def test_spent_budget_holds_e1_sheets(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([]), "E1": FakeProvider([], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget(calls=0))
    assert providers["E1"].requests == [] and _sheet_items(result)["boq:부하:sheet_kind"]["holdCode"] == "AI_BUDGET"
    held, = [i for i in result["items"] if i["targetKey"] == "doc-hold:boq-incomplete"]
    assert held["holdCode"] == "AI_BUDGET" and "부하" in held["original"]["reason"]
    assert held["sourceRefs"][0]["location"]["sheet"] == "부하"


def test_held_sheets_stay_when_no_sheet_is_left_for_l2(tmp_path):
    doc = _workbook(tmp_path, {"부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([]), "E1": FakeProvider([_sheet_reply("부하", kind="UNSURE")], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert result["optionalDocFailed"] and providers["L2"].requests == []          # L2는 EMPTY
    assert _sheet_items(result)["boq:부하:sheet_kind"]["holdCode"] == "AI_UNREADABLE"
    held, = [i for i in result["items"] if i["targetKey"] == "doc-hold:boq-incomplete"]
    assert held["verdict"] == "NOT_COMPARABLE" and held["sourceRefs"][0]["location"]["sheet"] == "부하"


def test_read_decision_adds_no_item(tmp_path):
    doc = _workbook(tmp_path, {"부하": LOAD_SHEET})
    reply = {"task": "SHEET_KIND", "sheets": [{"sheet": "부하", "kind": "BOQ", "reason": "",
                                               "evidence": [{"cell": "F1", "text": "수량"}]}]}
    providers = {"L2": FakeProvider([BOQ_REPLY]), "E1": FakeProvider([reply], name="check")}
    result = run_doc_compare(UNITS, [doc], _ctx, providers, _budget())
    assert len(providers["L2"].requests) == 1 and _sheet_items(result) == {}


def test_e1_plan_needs_l2_and_key(monkeypatch):
    from worker import analysis_docs, jobs
    from worker.roles.l2_boq import sheet_kind

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert jobs.ai_plan(True, "E1", sheet_kind.MODULE) is None                     # 키가 없으면 E1 호출 0번
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    module, routing = jobs.ai_plan(True, "E1", sheet_kind.MODULE)
    assert module is sheet_kind.MODULE and routing.limits("E1").max_tokens == 1024

    seen = {}

    def compare(units, docs, context, providers, *args, **kwargs):
        seen["roles"] = set(providers)
        return {"items": [], "documentValues": [], "optionalDocFailed": False}

    monkeypatch.setattr(analysis_docs.doc_pipeline, "run_doc_compare", compare)

    class Route:
        provider = verifier_provider = staticmethod(lambda role: role)
        limits = staticmethod(lambda role: RoleLimits())

    plans = {"L2": (None, Route()), "E1": (None, Route())}
    result = {"items": [], "documentValues": [], "optionalDocFailed": False}
    job = {"id": uuid4(), "document_id": uuid4()}
    analysis_docs.compare_documents(job, [], {}, [{"role": "BOQ"}], plans, None, None, False, result)
    assert seen["roles"] == {"L2", "E1"}
    seen.clear()
    analysis_docs.compare_documents(job, [], {}, [{"role": "SPEC"}], {"L3": (None, Route()), "E1": (None, Route())},
                                    None, None, False, result)
    assert seen["roles"] == {"L3"}                                               # 내역서가 없으면 E1을 만들지 않는다


# PR 89 검토 반례
SELECTION_LOAD = [["호실", "면적", "냉방부하", "장비 선정"], [None, None, None, "장비명", "단위", "수량", "모델명"],
                  ["101호", 30, 5000, "실내기", "대", 1, "XQ100AB01"]]


def _compare_lines(result):
    return {i["targetKey"]: i for i in result["items"] if i["targetKey"].startswith("compare:boq:")}


def test_부하표_선정_칸은_내역으로_세지_않는다(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "부하": SELECTION_LOAD})
    reply = _sheet_reply("부하")
    reply["sheets"][0]["evidence"] = [{"cell": "B1", "text": "면적"}, {"cell": "C1", "text": "냉방부하"}]
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]), "E1": FakeProvider([reply], name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 1 and len(providers["L2"].requests) == 1   # 선정 칸 시트는 L2가 읽지 않는다
    assert _sheet_items(result)["boq:부하:sheet_kind"]["holdCode"] is None
    item = _compare_lines(result)["compare:boq:XQ100AB01"]
    assert (item["verdict"], item["original"]["documentValue"]) == ("MATCH", "1")


LATE_BOQ = ([["호실", "면적", "냉방부하"], ["101호", 30, 5000]] + [[f"안내 {i}"] for i in range(6)]
            + [["품명", "규격", "단위", "수량"], ["실내기", "XQ100AB01", "대", 2]])                 # 9행 내역 머리글


def test_e1이_읽으라고_한_시트의_열을_못_잡으면_수량을_비교하지_않는다(tmp_path):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "추가": LATE_BOQ})
    e1 = _sheet_reply("추가", kind="BOQ")
    e1["sheets"][0]["evidence"] = [{"cell": "A9", "text": "품명"}, {"cell": "D9", "text": "수량"}]
    empty = {"task": "BOQ_MAP", "columns": {"item": "", "spec": "", "unit": "", "qty": ""}, "rows": []}
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}, empty]),
                 "E1": FakeProvider([e1], name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert len(providers["L2"].requests) == 2 and "boq:추가:sheet_kind" not in _sheet_items(result)   # E1은 READ
    item = _compare_lines(result)["compare:boq:XQ100AB01"]
    assert (item["verdict"], item["holdCode"], item["original"]["difference"]) == ("NOT_COMPARABLE", "AI_OUT_OF_DOMAIN", None)
    assert "추가" in item["original"]["reason"] and item["original"]["documentValue"] == "1"
    assert {("추가", "D9"), ("추가", "A9")} <= {(r["location"]["sheet"], r["location"]["cell"]) for r in item["sourceRefs"]}


KNOWN_LOAD = [["구분", "호 실 명", "면적", "냉방적용부하", "실 내 기"], [None] * 4 + ["모 델 명", "수량"],
              ["1층", "사무실", 30, 5000, "XQ100AB01", 2]]                                # 규칙으로 빼는 알려진 부하표 (C2)


@pytest.mark.parametrize("extra", [["선정 수량 합계", 1], ["※ 수량은 선정 근거"]])
def test_부하표_아래_합계와_비고는_e1을_부르지_않는다(tmp_path, extra):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "부하": KNOWN_LOAD + [extra]})
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]), "E1": FakeProvider([], name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 0 and len(providers["L2"].requests) == 1
    assert _compare_lines(result)["compare:boq:XQ100AB01"]["verdict"] == "MATCH"


def test_l2_보류와_e1_보류가_겹치면_공통_우선순위로_코드를_고른다(tmp_path):
    rows = [BOQ_ROWS[0], ["실내기", "XQ100AB01", "대", -1]]                                    # L2: 음수 수량 AI_OUT_OF_DOMAIN
    doc = _workbook(tmp_path, {"내역": rows, "부하": LOAD_SHEET})
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]),
                 "E1": FakeProvider([TimeoutError("시간 초과")], name="check")}                  # E1: AI_NO_RESPONSE
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    lines = _compare_lines(result)
    assert lines and all((i["verdict"], i["holdCode"]) == ("NOT_COMPARABLE", "AI_NO_RESPONSE") for i in lines.values())


def test_제목_줄의_면적_부하로_아래_내역을_빼지_않는다(tmp_path):
    rows = [["장비 내역서", None, None, None, None, None, "면적 30㎡", "냉방부하 5kW"],
            ["품명", "규격", "단위", "수량", "단가", "금액"], ["실내기", "XQ100AB01", "대", 2, 100, 200]]
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "추가": rows})
    reply = _sheet_reply("추가")
    reply["sheets"][0]["evidence"] = [{"cell": "G1", "text": "면적"}, {"cell": "H1", "text": "냉방부하"}]
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]), "E1": FakeProvider([reply], name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert _sheet_items(result)["boq:추가:sheet_kind"]["holdCode"] == "AI_NO_EVIDENCE"
    assert _compare_lines(result)["compare:boq:XQ100AB01"]["verdict"] == "NOT_COMPARABLE"   # 추가 2대를 빼고 일치로 보지 않는다


@pytest.mark.parametrize("header", [["장비", "사양", "수량"], ["장비", "MODEL", "QTY"], ["기기", "형식", "합계수량"],
                                    ["기기", "형식", "수량", "※ 지급자재"], ["기기", "형식", "1층 수량", "2층 수량"],
                                    ["비고", "기기", "형식", "수량"], ["기기", "형식", "수량", "합계"],
                                    ["합계 수량", "기기", "형식"], ["기기", "형식", "수량", 2025, 2026],
                                    ["※ 지급자재", "기기", "형식", "수량"], ["장비", "형식", "수량", "적용면적", "냉방부하"]])
def test_부하표_아래_장비표가_있으면_시트를_통째로_빼지_않는다(tmp_path, header):
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "추가": KNOWN_LOAD + [header, ["실내기", "XQ100AB01", 2]]})
    providers = {"L2": FakeProvider([{**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}]),
                 "E1": FakeProvider([TimeoutError("시간 초과")], name="check")}
    result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
    assert len(providers["E1"].requests) == 1                                               # 알려진 부하표로 빼지 않고 E1에 묻는다
    assert _compare_lines(result)["compare:boq:XQ100AB01"]["verdict"] == "NOT_COMPARABLE"


def test_한_시트의_여러_묶음_보류_코드도_우선순위로_고른다(tmp_path):
    rows = [["기기", "형식", "대수", "호실", "면적", "냉방부하"], ["실내기", "XQ100AB01", 2, "101", 30, 5000]]
    rows += [["비고"]] * 48 + [["1. 장비비"]]                                                  # 51행: L2 묶음 둘
    doc = _workbook(tmp_path, {"내역": BOQ_ROWS[:2], "추가": rows})
    e1 = _sheet_reply("추가", kind="BOQ")
    e1["sheets"][0]["evidence"] = [{"cell": "C1", "text": "대수"}]
    empty = {"task": "BOQ_MAP", "columns": {"item": "", "spec": "", "unit": "", "qty": ""}, "rows": []}
    no_header = {"task": "BOQ_MAP", "columns": {"item": "A", "spec": "", "unit": "", "qty": "Z"},
                 "rows": [{"row": 51, "class": "SECTION", "kind": "NONE"}]}
    first = {**BOQ_REPLY, "rows": BOQ_REPLY["rows"][:1]}
    for replies in ([first, empty, no_header], [first, no_header, empty]):                   # 묶음 순서와 상관없다
        providers = {"L2": FakeProvider(replies), "E1": FakeProvider([e1], name="check")}
        result = run_doc_compare(UNITS[:1], [doc], _ctx, providers, _budget())
        item = _compare_lines(result)["compare:boq:XQ100AB01"]
        assert (item["verdict"], item["holdCode"]) == ("NOT_COMPARABLE", "AI_NO_EVIDENCE")
