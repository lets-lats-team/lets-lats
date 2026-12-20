"""첨부 문서의 장비와 도면의 판독값을 분리해 검증한다."""
from unittest.mock import Mock
from uuid import uuid4

import pytest

from worker import analysis_docs, jobs
from worker.cad_text import ScheduleRow
from worker.roles.l3_spec.reader import Line, SpecText

SCOPE = {"building": "A", "floors": ["2층"]}
MODEL = "RNW072QT2S"
ROW = f"4-WAY 실내기 {MODEL} (2.5HP) 대 1"


def test_pdf_download_without_ai_route(tmp_path):
    storage = Mock()
    row = {"id": uuid4(), "role": "BOQ", "file_name": "a.PDF", "object_key": "file", "scope_json": SCOPE}
    out = {"optionalDocFailed": False}
    docs = analysis_docs.download_documents(storage, [row], {}, out, tmp_path, lambda: None, "analysis")
    assert len(docs) == storage.download_optional.call_count == 1
    assert not out["optionalDocFailed"]


def run_pdf(monkeypatch, lines, *, model=None, scope=SCOPE, image_pages=(), count=1, unknown=False, plan=True, form='4WAY'):
    from worker import doc_equipment
    value = SpecText("PDF", [Line(line, i + 1) for i, line in enumerate(lines)], len(lines), list(image_pages))
    monkeypatch.setattr(doc_equipment, "read_spec", lambda *args: value)
    job = {"id": uuid4(), "document_id": uuid4(), "input_json": {"scope": SCOPE}}
    doc = {"documentId": uuid4(), "role": "BOQ", "fileName": "a.pdf", "path": "a.pdf", "scope": scope}
    result = {"items": [], "documentValues": [], "optionalDocFailed": False}
    kind = "INDOOR_UNIT"
    row = ScheduleRow(kind, "2.5HP EHP", model, form, 7.1, count, 8)
    items, units = [], []
    for i in range(count):
        loc = {"handle": str(i)}
        items.append({"original": {"valueType": "EQUIPMENT", "elementKind": kind, "model": model}, "evidence": loc})
        units.append({"key": str(i), "kind": kind, "model": model, "location": loc})
    graph = {"comparisonUnits": units, "unknownComparisonUnits": unknown, "schedule": [row], "systems": [{"items": items}],
             "planEquipment": {str(i): row for i in range(count)}}
    if plan:
        graph["planHp"] = {str(i): 2.5 for i in range(count)}
    analysis_docs.compare_documents(job, [], graph, [doc], {}, None, lambda: None, False, result)
    jobs.fit_models(job, graph, None)
    return items[0]["original"], result


def test_drawing_survives_scope_hold(monkeypatch):
    v, _ = run_pdf(monkeypatch, [ROW], model=MODEL, scope={})
    assert v["requirements"]["documentNotes"] and not v["requirements"].get("documentModel")
    assert [c["reason"] for c in v["modelCandidates"]] == ["EXACT_MODEL"]


def test_catalog_way_only_fills_missing_drawing_direction(monkeypatch):
    model = "RNW1101A2S"
    for form in ("듀얼베인 카세트", "1WAY"):
        v, _ = run_pdf(monkeypatch, [ROW.replace(MODEL, model)], model=model, form=form)
        assert bool(v["requirements"].get("documentModel")) == (form != "1WAY")


def test_selected_system_requires_unchanged_equipment():
    from hashlib import sha256
    drawing = str(uuid4())
    key = sha256(f"{drawing}|O|I".encode()).hexdigest()
    nodes = [{"kind": "INDOOR", "handle": "I"}, {"kind": "OUTDOOR", "handle": "O"}]
    units = [{"kind": n["kind"] + "_UNIT", "location": {"handle": n["handle"]}} for n in nodes]
    system = {"graph": {"root": {"type": "INDOOR"}, "nodes": nodes}}
    graph = {"systems": [system], "comparisonUnits": units + [{"kind": "INDOOR_UNIT", "location": {"handle": "X"}}]}
    select = analysis_docs.selected_units
    assert select(graph, drawing, [key]) == units
    assert select(graph, drawing, []) is None
    assert select(graph, drawing, [key, key]) is None
    assert select(graph, str(uuid4()), [key]) is None
    assert select(dict(graph, systems=[system, system]), drawing, [key]) is None
    partial = {"graph": {"root": {"type": "INDOOR"}, "nodes": nodes[:1]}}
    for systems in ([system, partial], [partial, system]):
        assert select(dict(graph, systems=systems), drawing, [key]) is None
    assert select(dict(graph, comparisonUnits=units[:1]), drawing, [key]) is None
    assert select(dict(graph, comparisonUnits=units + units), drawing, [key]) is None
    system["graph"]["root"] = {"type": "BRANCH", "children": [{"type": "INDOOR"}, {"type": "INDOOR"}]}
    assert select(graph, drawing, [key]) is None
    system["graph"]["root"] = {"type": "INDOOR"}
    nodes[0]["handle"] = "X"
    assert select(graph, drawing, [key]) is None


def test_changed_system_does_not_compare_all_units(monkeypatch):
    from worker import doc_pipeline
    compare = Mock()
    monkeypatch.setattr(doc_pipeline, "run_doc_compare", compare)
    job = {"document_id": uuid4(), "input_json": {"comparisonSystemKeys": ["a" * 64]}}
    graph = {"systems": []}
    result = {"items": []}
    analysis_docs.compare_documents(job, [], graph, [{"role": "BOQ", "fileName": "a.pdf"}],
                                    {}, None, None, False, result)
    assert result["items"][0]["targetKey"] == "doc-hold:systems"
    assert graph["documentHold"]
    compare.assert_not_called()


def test_designated_model_keeps_drawing_blank(monkeypatch):
    v, result = run_pdf(monkeypatch, [ROW, "실내기 판넬 RBC-U32PGP-E 대 1", "Y-분기관 RBM-BY305K 개 16"])
    assert not result["optionalDocFailed"] and v["model"] is None
    assert v["requirements"]["documentModel"] == MODEL
    assert [c["reason"] for c in v["modelCandidates"]] == ["EXACT_MODEL"]
    assert len(result["documentValues"]) == 1
    assert result["documentValues"][0]["sourceRef"]["location"]["page"] == 1
    assert "1쪽" in str(v["requirements"]["documentNotes"])


@pytest.mark.parametrize("lines,options", [
    ([ROW, ROW], {}), ([ROW], {"scope": {}}), ([ROW], {"count": 2}),
    ([ROW], {"unknown": True}),
    ([ROW], {"image_pages": [2]}), ([ROW.replace("4-WAY", "1-WAY")], {}),
    ([ROW.replace("대 1", "대 미정")], {}), ([ROW.replace(MODEL, MODEL + " 또는 RNW060QT2S")], {}),
    ([ROW, ROW.replace(MODEL, "RNW060QT2S")], {}),
])
def test_ambiguous_document_is_not_a_designation(monkeypatch, lines, options):
    v, _ = run_pdf(monkeypatch, lines, **options)
    assert not v["requirements"].get("documentModel") and not v["modelCandidates"]
    assert v["requirements"]["documentNotes"]


def test_conflict_and_foreign_model(monkeypatch):
    foreign = "MMU-UP0241H-K"
    v, _ = run_pdf(monkeypatch, [ROW.replace(MODEL, foreign)], model=MODEL)
    assert v["model"] == MODEL and not v["modelCandidates"]
    assert v["requirements"]["modelConflict"]
    assert foreign in str(v["requirements"]["documentNotes"])
    assert v["requirements"]["documentModel"] == foreign
    v, _ = run_pdf(monkeypatch, [ROW.replace(MODEL, foreign)])
    assert v["requirements"]["documentModel"] == foreign and not v["modelCandidates"]


def test_local_specification_is_only_a_recommendation(monkeypatch):
    v, result = run_pdf(monkeypatch, ["실내기(4-WAY) 2.5HP(냉:7.1 / 난:8.0KW) 대 1", "PC자동제어 기존제어에 추가 식 1"])
    assert v["model"] is None and v["modelCandidates"][0]["reason"] == "NEXT_LARGER"
    assert "제어" in str(v["requirements"]["documentNotes"])
    assert result["items"][0]["verdict"] == "MATCH"


def test_unknown_count_holds_total_but_keeps_matching_catalog_options(monkeypatch):
    v, result = run_pdf(monkeypatch, ["실내기(4-WAY) 2.5HP(냉:7.1 / 난:8.0KW) 대 1"], unknown=True)
    assert result["items"][0]["verdict"] == "NOT_COMPARABLE"
    assert v["modelCandidates"] and not v["model"]


def test_hp_difference_has_both_sources_but_no_assignment(monkeypatch):
    from worker import doc_equipment as eq
    ref = {"documentId": uuid4(), "kind": "PDF", "location": {"page": 3}}
    row = eq._body("실내기(1-WAY) 1.25HP(냉:3.6 / 난:4.0KW)", "INDOOR_UNIT", ref, 3)
    schedule = ScheduleRow(row.kind, "1.2HP EHP", None, "1WAY 카세트", 3.6, 3, 4)
    unit = {"kind": row.kind, "row": None, "hp": 1.25, "capacityKw": None, "location": {"handle": "7"}}
    assert eq.hp_difference(unit, row, [schedule]) == (
        "평면도와 내역서 1.25HP / 일람표 1.2HP. 양쪽 모두 1WAY 3대, 냉방 3.6kW, 난방 4kW. 마력 확인 필요")
    assert not eq.hp_difference(unit, row, [schedule, schedule])
    assert eq._body("실외기 (44HP) 44.0HP(냉:124 / 난:138KW)", "OUTDOOR_UNIT", ref, 1).uncertain is False


def test_equipment_rules_and_sheet_preserve_verified_evidence():
    from worker import doc_equipment as eq
    ref = {"documentId": uuid4(), "kind": "XLSX", "location": {"sheet": "신설", "cell": "D2"}}
    data = {"class": "ITEM", "kind": "EQUIPMENT", "type": "ROW", "item": "실내기",
            "spec": MODEL, "qty": 1, "unit": "대"}
    rule = {"item": "indoor_unit", "attribute": "model", "operator": "=", "value": MODEL}
    spec = {"documentId": uuid4(), "kind": "PDF", "location": {"page": 2}}
    rows = eq._verified_rows([("BOQ", data, ref, "1"), ("SPEC", rule, spec, f"{MODEL} 지정"),
                              ("SPEC", rule, spec, f"{MODEL} 동등 이상 사용한다"),
                              ("SPEC", rule, spec, f"실내기 {MODEL} 지정 (패널/리모컨 포함)"),
                              ("NOTICE", rule, spec, f"실내기 {MODEL} 지정 (패널 미포함)"),
                              ("NOTICE", rule, spec, f"실내기 패널 {MODEL} 지정")], [])
    assert [r.uncertain for r in rows] == [False, False, True, False, False]
    assert [r.model for r in rows] == [MODEL] * 5
    assert eq._where("BOQ", ref) == "내역서 신설 D2"


def test_spec_limit_applies_to_candidates_not_only_the_drawing():
    from worker import doc_equipment as eq
    ref = {"documentId": uuid4(), "kind": "PDF", "location": {"page": 5}}
    req = {"item": "indoor_unit", "attribute": "capacity_kw", "operator": "<=", "value": "7.2", "unit": "kW"}
    unit = {"kind": "INDOOR_UNIT", "capacityKw": 7.1, "location": {"handle": "2"}}
    info = {}
    eq.capacity_limits(info, [unit], [("SPEC", req, ref, "")], {ref["documentId"]})
    assert eq.meets_limits(info["2"], 7.2)
    assert not eq.meets_limits(info["2"], 8.3)
    assert not info["2"].get("hold")
    eq.capacity_limits(info, [unit], [("SPEC", {**req, "operator": ">="}, ref, "")], {ref["documentId"]})
    assert info["2"]["hold"]


def test_pdf_worker_never_requests_spreadsheet_roles(tmp_path, monkeypatch):
    import ezdxf
    from worker.tests.test_skeleton_worker import FakeDb, FakeStorage
    from pathlib import Path
    from worker.roles.l3_spec.tests.l3_minipdf import write_pdf

    uid = uuid4()
    db = FakeDb(analysis={"id": "a1", "project_id": "p1", "object_key": "drawing.dxf", "ai_enabled": True,
                          "input_json": {"layerRoles": {}, "documentIds": [str(uid)], "scope": SCOPE}})
    db.selected_documents = lambda *_: [{"id": uid, "role": "BOQ", "file_name": "b.pdf",
                                        "object_key": "b.pdf", "scope_json": SCOPE}]
    drawing = ezdxf.new()
    drawing.modelspace().add_line((0, 0), (1, 1))
    drawing.saveas(tmp_path / "drawing.dxf")
    storage = FakeStorage(tmp_path / "drawing.dxf")
    storage.download_optional = lambda _, path: write_pdf(Path(path), [["Unrecognized equipment"]])
    calls = []
    monkeypatch.setattr(jobs, "ai_plan", lambda enabled, role: calls.append(role))
    assert jobs.run_once(db, storage)
    assert calls == ["L4", "L1_NOTE"] and db.documents["optionalDocFailed"]
    assert db.documents["items"][0]["targetKey"] == "doc-hold:pdf-boq"


def test_cost_panel_and_wrong_hp(monkeypatch):
    v, result = run_pdf(monkeypatch, ["실내기 3HP 대 1", "실내기 설치공사비 RNW072QT2S 대 1"])
    assert not v["modelCandidates"] and result["items"][0]["verdict"] == "NOT_COMPARABLE"
    assert len(result["documentValues"]) == 1
    _, result = run_pdf(monkeypatch, ["실내기 2.5HP (패널 별도) 대 2"])
    assert result["items"][0]["original"]["documentValue"] == "2"


@pytest.mark.parametrize("text,marks,expected", [
    ("지정하지 않는다", ["2.5HP"], []),
    ("벽걸이형 지정", ["2.5HP"], []),
    ("지정", ["2.5HP", "3HP"], []),
    ("2.5HP 지정", ["2.5HP", ""], []),
    ("2.5HP 지정", ["2.5HP", "3HP"], [0]),
    ("지정", ["2.5HP"], [0]),
])
def test_spec_assignment_requires_clear_target(text, marks, expected):
    from worker import doc_equipment as eq
    uid = uuid4()
    ref = {"documentId": uid, "kind": "HWP", "location": {"clauseNo": "2"}}
    spec = {"documentId": uid, "role": "SPEC", "fileName": "a.hwp"}
    rule = {"item": "indoor_unit", "attribute": "model", "operator": "=", "value": MODEL}
    verified = [("SPEC", rule, ref, f"실내기 {MODEL} {text}")]
    if expected:
        verified.append(("SPEC", {**rule, "attribute": "grade"}, ref, "실내기 1등급"))
    units = [{"row": ScheduleRow("INDOOR_UNIT", hp, None, "4WAY", 7.1, 1), "kind": "INDOOR_UNIT",
              "model": None, "capacityKw": 7.1, "location": {"handle": i}} for i, hp in enumerate(marks)]
    graph = {}
    eq.apply(graph, units, [spec], verified, {uid}, {"optionalDocFailed": False, "items": []}, None)
    choices = graph["documentEquipment"]
    assert [key for key, value in choices.items() if value.get("model") and not value.get("hold")] == expected


def test_unknown_total_requires_independent_symbol(monkeypatch):
    v, _ = run_pdf(monkeypatch, ["실내기 2.5HP 대 1"], unknown=True, plan=False)
    assert not v["modelCandidates"]


@pytest.mark.parametrize("extra", ["패널 포함", "유선리모컨 포함", "패널/리모컨 포함", "패널 미포함"])
def test_included_accessory_is_part_of_body_row(monkeypatch, extra):
    _, result = run_pdf(monkeypatch, [f"실내기 2.5HP ({extra}) 대 1"])
    assert result["items"][0]["original"]["documentValue"] == "1"


def test_absent_kind_is_not_a_zero_quantity(monkeypatch):
    v, result = run_pdf(monkeypatch, ["실외기 20HP SET 1"])
    assert not v["modelCandidates"]
    assert any(i["original"]["kind"] == "INDOOR_UNIT" and i["verdict"] == "NOT_COMPARABLE"
               and i["original"]["documentValue"] is None for i in result["items"])


def test_equal_total_does_not_mean_each_size_matches(monkeypatch):
    v, result = run_pdf(monkeypatch, ["실내기 2.5HP 대 1", "실내기 3HP 대 1"], count=2)
    assert not v["modelCandidates"] and result["items"][0]["verdict"] == "NOT_COMPARABLE"


@pytest.mark.parametrize("case", ["duplicate", "named", "way", "partial"])
def test_excel_groups_are_separate_by_model_and_type(case):
    from worker import doc_equipment as eq
    uid = uuid4()
    models = ["XQ100AB01", "XQ200AB01"]
    spec = ["4WAY 2.5HP", "1WAY 2.5HP"] if case == "way" else ["2.5HP", "3HP"]
    if case == "named":
        spec = ["", ""]
    rows, units = [], []
    for i in range(2):
        code = models[i]
        ref = {"documentId": uid, "kind": "XLSX", "location": {"sheet": "내역", "cell": f"D{i+2}"}}
        data = {"type": "ROW", "class": "ITEM", "kind": "EQUIPMENT", "item": "실내기",
                "spec": spec[i] if case == "partial" else f"{code} {spec[i]}", "qty": 1, "unit": "대"}
        if case == "duplicate" and i:
            data = rows[0][1]
        if case != "partial" or i:
            rows.append(("BOQ", data, ref, "1"))
        if i and case == "duplicate":
            continue
        model = code if case == "named" else None
        row = ScheduleRow("INDOOR_UNIT", spec[i], model, spec[i], 7.1, 1)
        units.append({"kind": row.kind, "model": model, "capacityKw": 7.1, "row": row, "location": {"handle": i}})
    g = {}
    other = {"targetKey": "compare:boq:other", "original": {"kind": "OUTDOOR_UNIT"}}
    result = {"optionalDocFailed": False, "items": [other]}
    eq.apply(g, units, [{"documentId": uid, "role": "BOQ", "fileName": "a.xlsx"}], rows, {uid}, result, None)
    assert other in result["items"]
    info = g["documentEquipment"]
    if case in ("duplicate", "partial"):
        assert info[0].get("hold")
    else:
        assert [info[i].get("model") for i in range(2)] == models
        assert not any(v.get("hold") for v in info.values())
