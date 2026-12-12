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
