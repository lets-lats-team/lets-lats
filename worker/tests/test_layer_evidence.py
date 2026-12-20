import json
from uuid import uuid4

import ezdxf

from worker.cad import layer_summary
from worker import cad_text, jobs, role_check
from worker.layer_evidence import (auxiliary_area_layer, auxiliary_reason, connected_fitting_hint, control_detail_layers, drain_path_role, enrich_layers, equipment_tag_layers,
                                   equipment_text_layers,
                                   mixed_title_schedule_layers, outside_unit_layers, pipe_specification_layer, unrelated_demolition,
                                   recorded_dvm_pipe_role, recorded_riser_hole_role, typed_unit_role,
                                   verified_refrigerant_role, verified_unit_role)
from worker.roles.contract import AIResult, Candidate, DocumentRef, Evidence, RoleLimits
from worker.roles.l1_layer.checks import role_hold
from worker.roles.l1_layer.module import L1LayerModule, diagram_copies
from worker.gateway.context import WorkerContext
from worker.gateway.routing import Routing


def test_control_detail_only_excludes_a_shared_block_definition():
    doc = ezdxf.new()
    detail = doc.blocks.new("detail_shape")
    detail.add_line((0, 0), (1, 0), dxfattribs={"layer": "PIPE_A"})
    control = doc.blocks.new("CONTROL")
    control.add_blockref("detail_shape", (0, 0))
    doc.modelspace().add_blockref("CONTROL", (0, 0))
    rows = enrich_layers(doc, layer_summary(doc))
    assert control_detail_layers(doc, rows) == {"PIPE_A"}
    doc.modelspace().add_blockref("detail_shape", (10, 0))
    rows = enrich_layers(doc, layer_summary(doc))
    assert control_detail_layers(doc, rows) == set()


def test_equipment_marker_and_its_room_attribute_have_equipment_role():
    doc = ezdxf.new()
    doc.appids.add("DVM")
    block = doc.blocks.new("mark")
    for tag in ("CAP", "MNAME", "NO"):
        block.add_attdef(tag, (0, 0), dxfattribs={"layer": "LABELS"})
    block.add_attdef("INAME", (0, 0), dxfattribs={"layer": "ROOM_TEXT"})
    marker = doc.modelspace().add_blockref("mark", (0, 0), dxfattribs={"layer": "LABELS"})
    marker.add_auto_attribs({"CAP": "060", "MNAME": "4WAY", "NO": "2", "INAME": "복도"})
    marker.set_xdata("DVM", [(1000, "INDOOR_HANDLE"), (1000, "9")])
    rows = enrich_layers(doc, layer_summary(doc))
    assert equipment_tag_layers(doc, rows) == {"LABELS", "ROOM_TEXT"}
    doc.modelspace().add_text("회의실", dxfattribs={"layer": "ROOM_TEXT"})
    rows = enrich_layers(doc, layer_summary(doc))
    assert equipment_tag_layers(doc, rows) == {"LABELS"}


def test_manufacturer_border_text_and_equipment_pad_are_auxiliary():
    border = {"name": "A", "entityCounts": {"TEXT": 2}, "textSamples": ["1층", "2층"],
              "cadEvidence": {"modelspaceCounts": {"TEXT": 2}, "xdata": {"LATS_BORDER": 2}}}
    pad = {"name": "B", "entityCounts": {"LINE": 5, "TEXT": 1}, "textSamples": ["실외기패드(H=100)"],
           "cadEvidence": {"modelspaceCounts": {"LINE": 5, "TEXT": 1}}}
    assert auxiliary_reason(border)[0] == "SURE"
    assert auxiliary_reason(pad)[0] == "UNSURE"
    assert auxiliary_reason({**pad, "cadEvidence": {"blocks": {"outdoor": 1}}}) is None


def test_auxiliary_area_requires_all_source_text_and_sheet_evidence():
    doc = ezdxf.new()
    space = doc.modelspace()
    layer = "A"
    space.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], dxfattribs={"layer": layer})
    text = space.add_text("㎡: 3.84", dxfattribs={"layer": layer})
    row = {"name": layer, "entityCounts": {"LWPOLYLINE": 1, "TEXT": 1}, "textSamples": ["㎡: 3.84"],
           "cadEvidence": {"modelspaceCounts": {"LWPOLYLINE": 1, "TEXT": 1},
                           "sheetPaths": {"auxiliaryPlan": 1}, "sheetTexts": {"auxiliaryPlan": 1}}}
    assert auxiliary_area_layer(doc, row)
    assert not auxiliary_area_layer(doc, {**row, "cadEvidence": {**row["cadEvidence"], "dvmTypes": {"PIPE": 1}}})
    assert not auxiliary_area_layer(doc, {**row, "cadEvidence": {**row["cadEvidence"], "xdata": {"LATS_PIPEINDEX": 1}}})
    text.dxf.text = "냉매배관 철거"
    assert not auxiliary_area_layer(doc, row)
    text.dxf.text = "3.84 ㎡"
    assert not auxiliary_area_layer(doc, {**row, "cadEvidence": {**row["cadEvidence"], "sheetPaths": {"newPlan": 1}}})
    text.plain_text = lambda: 1 / 0
    assert not auxiliary_area_layer(doc, row)


def test_mixed_text_role_requires_two_distinct_nearby_devices():
    doc = ezdxf.new()
    space = doc.modelspace()
    layer = "INDOOR_TEXT"
    for x in (0, 100):
        for text, y in (("EHP", 12), ("7.2", 0), ("설치 주기", -10)):
            space.add_text(text, dxfattribs={"layer": layer, "height": 8, "insert": (x, y)})
    rows = [{"name": layer, "entityCounts": {"TEXT": 6}, "cadEvidence": {"modelspaceCounts": {"TEXT": 6}}}]
    candidates = {layer: {"role": "UNKNOWN", "status": "UNSURE"}}
    units = [{"handle": str(x), "kind": "INDOOR", "x": x, "y": 0} for x in (0, 100)]
    graph = {"systems": [{"graph": {"candidates": units}}],
             "physicalUnitCandidates": [(c["handle"],c["x"],c["y"],c["kind"]) for c in units]}
    assert equipment_text_layers(doc, rows, graph, candidates) == {layer}
    for text in space.query("TEXT"):
        if text.dxf.text == "EHP":
            text.dxf.text = "GHPS"
    assert equipment_text_layers(doc, rows, graph, candidates) == set()
    for text in space.query("TEXT"):
        if text.dxf.text == "GHPS":
            text.dxf.text = "EHP"
    graph["physicalUnitCandidates"].pop()
    assert equipment_text_layers(doc, rows, graph, candidates) == set()


def test_equipment_text_failure_keeps_existing_unreached_pipe_check(monkeypatch):
    rows = [{"name": name, "entityCounts": {"LINE": 1}, "textSamples": []} for name in ("P1", "P2")]
    candidates = {name: {"role": "REFRIGERANT_PIPE", "status": "SURE"} for name in ("P1", "P2")}
    monkeypatch.setattr(role_check.layer_evidence, "equipment_text_layers", lambda *args: 1 / 0)
    monkeypatch.setattr(jobs.cad_graph, "build", lambda *args, **kwargs: {"indoorPipeLayers": ["p1"], "outdoorPipeLayers": []})
    jobs.drop_unreached_pipe_layers("test", None, candidates, {}, rows)
    assert candidates["P2"]["status"] == "HELD"


def test_mixed_title_requires_actual_equipment_schedule(monkeypatch):
    row = {"name": "A", "cadEvidence": {"titleKinds": {"table": 1}, "sheetTexts": {"newPlan": 5, "table": 7}}}
    monkeypatch.setattr(cad_text, "labels", lambda doc, roles: [])
    monkeypatch.setattr(cad_text, "equipment_schedule", lambda labels: [])
    assert mixed_title_schedule_layers(None, [row]) == set()
    schedule = cad_text.ScheduleRow("INDOOR_UNIT", "1", None, None, 5.0, 2)
    monkeypatch.setattr(cad_text, "equipment_schedule", lambda labels: [schedule])
    assert mixed_title_schedule_layers(None, [row]) == {"A"}


def test_outside_typed_units_require_verified_units_inside():
    a = {"name": "A", "entityCounts": {"INSERT": 2}, "cadEvidence": {"modelspaceCounts": {"INSERT": 2},
         "blocks": {"typedUnits": 2}, "anchors": {"outside": 2}}}
    b = {"name": "B", "entityCounts": {"INSERT": 1}, "cadEvidence": {"blocks": {"verifiedUnits": 1}, "anchors": {"inside": 1}}}
    assert outside_unit_layers([a]) == set()
    assert outside_unit_layers([a, b]) == {"A"}


def test_unrelated_demolition_and_pipe_specification_need_independent_plan_evidence():
    fire = {"textSamples": ["소화전주펌프 철거", "소화전보조펌프 철거"], "cadEvidence": {}}
    spec = {"textSamples": ["R/L : %%C19.1X1.0T", "R/G : %%C31.8X1.2T"], "cadEvidence": {}}
    assert unrelated_demolition(fire)
    assert pipe_specification_layer(spec)
    assert not unrelated_demolition({**fire, "cadEvidence": {"sheetPaths": {"demolitionPlan": 2}}})
    assert not pipe_specification_layer({**spec, "cadEvidence": {"sheetPaths": {"newPlan": 2}}})


def test_drain_path_role_needs_actual_plan_and_diagram_lines():
    row = {"name":"DRAIN", "textSamples":[], "entityCounts":{"LINE":3}, "cadEvidence": {
        "modelspaceCounts":{"LINE":3}, "sheetPaths":{"newPlan":2,"diagram":1}}}
    assert drain_path_role(row)
    assert not drain_path_role({**row,"cadEvidence": {"modelspaceCounts":{"LINE":3}, "sheetPaths":{"diagram":3}}})


def test_cad_evidence_distinguishes_diagram_annotations_and_legend_blocks():
    doc = ezdxf.new()
    for app in ("LATS_IDUEXDATA", "LATS_MODELDATA", "LATS_RISEROBJ", "LATS_PARENT", "LATS_LEGEND", "LATS_BOUNDARY"):
        doc.appids.add(app)
    space = doc.modelspace()
    block = doc.blocks.new("IDU_4WAY")
    block.add_circle((0, 0), 1, dxfattribs={"layer": "shape"})
    boundary = space.add_lwpolyline([(0, 0), (100, 0), (100, 100), (0, 100)], close=True,
                                    dxfattribs={"layer": "boundary"})
    boundary.set_xdata("LATS_BOUNDARY", [(1070, 1), (1070, 1)])
    plan = space.add_blockref(block.name, (50, 50), dxfattribs={"layer": "unit"})
    plan.set_xdata("LATS_IDUEXDATA", [(1070, 1)])
    plan.set_xdata("LATS_MODELDATA", [(1000, "XY1234")])
    diagram = space.add_blockref(block.name, (300, 50), dxfattribs={"layer": "unit_DIA"})
    diagram.set_xdata("LATS_RISEROBJ", [(1070, 1)])
    label = space.add_blockref(block.name, (50, 60), dxfattribs={"layer": "tag"})
    label.set_xdata("LATS_PARENT", [(1005, plan.dxf.handle)])
    text = space.add_text("IAC-1", dxfattribs={"layer": "tag_DIA", "insert": (310, 60)})
    text.set_xdata("LATS_PARENT", [(1005, diagram.dxf.handle)])
    legend = doc.blocks.new("PIPE_INDEX")
    legend.add_text("관경", dxfattribs={"layer": "0"})
    table = space.add_blockref(legend.name, (150, 10), dxfattribs={"layer": "table"})
    table.set_xdata("LATS_LEGEND", [(1070, 1)])
    rows = enrich_layers(doc, layer_summary(doc))
    by_name = {row["name"]: row for row in rows}
    assert by_name["unit"]["cadEvidence"]["anchors"] == {"inside": 1}
    assert typed_unit_role(by_name["unit"])
    assert not typed_unit_role(by_name["unit_DIA"])
    assert by_name["unit_DIA"]["cadEvidence"]["anchors"] == {"outside": 1}
    assert by_name["shape"]["cadEvidence"]["modelspaceCounts"] == {}
    assert by_name["table"]["cadEvidence"]["tables"] == {"legendBlocks": 1}
    assert role_hold("LEGEND_TABLE", by_name["table"]) is None
    assert "cadEvidence" not in by_name["unit"]["_original"]
    assert diagram_copies(rows) == {"unit_DIA", "tag_DIA"}
    assert by_name["tag_DIA"]["cadEvidence"]["references"] == {"diagramParents": 1}

    # 같은 레이어에 평면 장비를 가리키는 표기가 추가되면 일괄 제외하지 않는다.
    other = space.add_text("IAC-2", dxfattribs={"layer": "tag_DIA", "insert": (50, 60)})
    other.set_xdata("LATS_PARENT", [(1005, plan.dxf.handle)])
    rows = enrich_layers(doc, layer_summary(doc))
    assert diagram_copies(rows) == {"unit_DIA"}
    # 부모 정보가 없는 평면 블록도 계통도 주석 레이어 전체를 제외하지 못하게 한다.
    space.delete_entity(other)
    space.add_blockref(block.name, (50, 60), dxfattribs={"layer": "tag_DIA"})
    rows = enrich_layers(doc, layer_summary(doc))
    assert diagram_copies(rows) == {"unit_DIA"}

    ctx = WorkerContext(uuid4(), rows, RoleLimits())
    ref = DocumentRef(id=uuid4(), role="DRAWING", file_name="test.dxf", extension="dxf")
    module, tasks = L1LayerModule().for_layers(ctx, ref)
    assert module.prompt_version == "l1-v5"
    payload = [json.loads(line) for task in tasks for line in task.parts[0].text.splitlines()]
    unit = next(row for row in payload if row["name"] == "unit")
    assert unit["cadEvidence"]["xdata"] == {"LATS_IDUEXDATA": 1, "LATS_MODELDATA": 1}
    assert all("_original" not in row and "handle" not in json.dumps(row) for row in payload)


def test_worker_uses_recorded_equipment_type_without_guessing_a_mixed_layer(monkeypatch):
    doc = ezdxf.new()
    doc.appids.add("DVM")
    block = doc.blocks.new("actual")
    block.add_circle((0, 0), 1)
    for layer in ("unit", "mixed", "철거"):
        e = doc.modelspace().add_blockref(block.name, (0, 0), dxfattribs={"layer": layer})
        e.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "OUTDOOR")])
    doc.modelspace().add_blockref(block.name, (15, 15), dxfattribs={"layer": "mixed"})
    rows = enrich_layers(doc, layer_summary(doc))
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    evidence = Evidence(kind="CAD", document_id=job["document_id"], location={"handle": None, "layer": "*"})
    results = [AIResult(role="L1", target_key="layers#1", pair_key=name, status="PENDING", hold_code=None,
                        candidates={"gpt-6-luna": Candidate(value={"name": name, "role": "UNKNOWN"},
                                      raw={"evidence": [], "sure": False, "reason": "보류"}, evidence=[evidence])},
                        agreed=None, source=evidence, calls=[]) for name in ("unit", "mixed", "철거")]
    monkeypatch.setattr(jobs, "run_role", lambda *args, **kwargs: results)
    candidates = jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())
    assert candidates["unit"]["role"] == "UNIT_LABEL" and candidates["unit"]["status"] == "SURE"
    assert candidates["mixed"]["role"] == candidates["철거"]["role"] == "UNKNOWN"


def test_nested_unit_symbols_and_verified_pipe_records_provide_independent_evidence(monkeypatch):
    doc = ezdxf.new()
    for app in ("DVM", "LATS_NODELINK", "LATS_PIPEINDEX"):
        doc.appids.add(app)
    shape = doc.blocks.new("shape")
    shape.add_circle((0, 0), 1)
    unit = doc.blocks.new("unit")
    unit.add_blockref(shape.name, (0, 0), dxfattribs={"layer": "equipment"})
    floor = doc.blocks.new("floor")
    e = floor.add_blockref(unit.name, (0, 0), dxfattribs={"layer": "equipment"})
    e.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR"), (1000, "OBJECT_ID"), (1000, "1"),
                        (1000, "MARK_HANDLE"), (1000, "A")])
    marker = floor.add_blockref(shape.name, (0, 5), dxfattribs={"layer": "tag"})
    marker.set_xdata("DVM", [(1000, "INDOOR_HANDLE"), (1000, "9")])
    space = doc.modelspace()
    space.add_blockref(floor.name, (0, 0))
    other = space.add_blockref(unit.name, (50, 0))
    pipe = space.add_lwpolyline([(0, 0), (50, 0)], dxfattribs={"layer": "path"})
    pipe.set_xdata("LATS_NODELINK", [(1005, e.dxf.handle), (1005, other.dxf.handle)])
    pipe.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "12.7")])
    rows = enrich_layers(doc, layer_summary(doc))
    by_name = {row["name"]: row for row in rows}
    assert verified_unit_role(by_name["equipment"])
    assert verified_refrigerant_role(by_name["path"])
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    evidence = Evidence(kind="CAD", document_id=job["document_id"], location={"handle": None, "layer": "*"})
    result = AIResult(role="L1", target_key="layers#1", pair_key="path", status="HELD", hold_code="AI_NO_EVIDENCE",
                      candidates={"gpt-6-luna": Candidate(value={"name": "path", "role": "REFRIGERANT_PIPE"},
                                  raw={"evidence": ["없는 글자"], "sure": True, "reason": "오류"},
                                  hold_code="AI_NO_EVIDENCE", evidence=[evidence])}, agreed=None, source=evidence, calls=[])
    monkeypatch.setattr(jobs, "run_role", lambda *args, **kwargs: [result])
    candidate = jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())["path"]
    assert (candidate["role"], candidate["status"], candidate["holdCode"], candidate["evidenceSamples"]) == (
        "REFRIGERANT_PIPE", "SURE", None, [])
    space.add_text("RG", dxfattribs={"layer": "path"})
    candidate = jobs.suggest_layer_roles(job, enrich_layers(doc, layer_summary(doc)), L1LayerModule(), Routing())["path"]
    assert candidate["status"] == "HELD" and candidate["holdCode"] == "AI_NO_EVIDENCE"
    by_name = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not verified_refrigerant_role(by_name["path"])
    space.add_line((0, 50), (50, 50), dxfattribs={"layer": "path"})
    by_name = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not verified_refrigerant_role(by_name["path"])
    space.add_line((0, 50), (50, 50), dxfattribs={"layer": "equipment"})
    by_name = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not typed_unit_role(by_name["equipment"])


def test_unresolved_records_and_diagram_or_demolition_blocks_are_not_verified():
    doc = ezdxf.new()
    for app in ("DVM", "LATS_RISEROBJ", "LATS_NODELINK", "LATS_PIPEINDEX"):
        doc.appids.add(app)
    space = doc.modelspace()
    block = doc.blocks.new("device")
    block.add_circle((0, 0), 1)
    demolition = doc.blocks.new("철거_실내기")
    demolition.add_circle((0, 0), 1)
    raw_unit = [(1000, "OBJECT_TYPE"), (1000, "INDOOR"), (1000, "OBJECT_ID"), (1000, "1"), (1000, "MARK_HANDLE"), (1000, "0")]
    e = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "unresolved"})
    e.set_xdata("DVM", raw_unit)
    e = space.add_blockref(demolition.name, (0, 0), dxfattribs={"layer": "ordinary"})
    e.set_xdata("DVM", raw_unit)
    report = doc.blocks.new("report")
    e = report.add_blockref(block.name, (0, 0), dxfattribs={"layer": "nested"})
    e.set_xdata("DVM", raw_unit)
    root = space.add_blockref(report.name, (0, 0))
    root.set_xdata("LATS_RISEROBJ", [(1070, 1)])
    invalid = space.add_line((0, 0), (10, 0), dxfattribs={"layer": "invalid"})
    invalid.set_xdata("LATS_NODELINK", [(1005, "0"), (1005, "FFFF")])
    circle = space.add_circle((0, 0), 10, dxfattribs={"layer": "circle"})
    circle.set_xdata("LATS_NODELINK", [(1005, root.dxf.handle), (1005, e.dxf.handle)])
    for entity in (invalid, circle):
        entity.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "12.7")])
    layers = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not verified_unit_role(layers["unresolved"])
    assert not typed_unit_role(layers["ordinary"])
    assert not typed_unit_role(layers["nested"])
    assert not verified_refrigerant_role(layers["invalid"])
    assert not verified_refrigerant_role(layers["circle"])


def test_mixed_diagram_context_and_improper_port_references_are_not_proof():
    doc = ezdxf.new()
    for app in ("DVM", "LATS_RISEROBJ", "LATS_LEGEND", "LATS_NODELINK", "LATS_PIPEINDEX", "LATS_IDUEXDATA",
                "LATS_MODELDATA", "LATS_PORTLINK"):
        doc.appids.add(app)
    space = doc.modelspace()
    block = doc.blocks.new("device")
    block.add_circle((0, 0), 1)
    root = doc.blocks.new("B1")
    nested = root.add_blockref(block.name, (0, 0), dxfattribs={"layer": "nested"})
    nested.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR")])
    a = space.add_blockref(root.name, (100, 0))
    a.set_xdata("LATS_LEGEND", [(1070, 1)])
    b = space.add_blockref(root.name, (200, 0))
    b.set_xdata("LATS_RISEROBJ", [(1070, 1)])
    path = space.add_line((100, 0), (200, 0), dxfattribs={"layer": "path"})
    path.set_xdata("LATS_NODELINK", [(1005, a.dxf.handle), (1005, nested.dxf.handle)])
    path.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "12.7")])
    circle = space.add_circle((0, 0), 1)
    circle.set_xdata("LATS_NODELINK", [(1005, a.dxf.handle), (1005, nested.dxf.handle)])
    unit = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "unit"})
    unit.set_xdata("LATS_IDUEXDATA", [(1070, 1)])
    unit.set_xdata("LATS_MODELDATA", [(1000, "XY1234")])
    unit.set_xdata("LATS_PORTLINK", [(1005, circle.dxf.handle)])
    ref = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "tag"})
    diagram = space.add_blockref(block.name, (50, 0), dxfattribs={"layer": "tag_DIA"})
    diagram.set_xdata("LATS_RISEROBJ", [(1070, 1)])
    space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "tag_DIA"})
    extra = space.add_text("S", dxfattribs={"layer": "tag_DIA"})
    extra.set_xdata("LATS_RISEROBJ", [(1070, 1)])
    demo = space.add_line((0, 0), (20, 0), dxfattribs={"layer": "철거배관"})
    demo.set_xdata("LATS_NODELINK", [(1005, unit.dxf.handle), (1005, nested.dxf.handle)])
    demo.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "12.7")])
    unit.set_xdata("LATS_PORTLINK", [(1005, circle.dxf.handle), (1005, demo.dxf.handle)])
    rows = enrich_layers(doc, layer_summary(doc))
    layers = {row["name"]: row for row in rows}
    assert not typed_unit_role(layers["nested"])
    assert not verified_refrigerant_role(layers["path"])
    assert not verified_unit_role(layers["unit"])
    assert "tag_DIA" not in diagram_copies(rows)


def test_dvm_records_distinguish_pipe_and_drain_and_do_not_verify_reused_marks():
    doc = ezdxf.new()
    doc.appids.add("DVM")
    space = doc.modelspace()
    block = doc.blocks.new("B1")
    block.add_circle((0, 0), 1)
    for i in (1, 2):
        e = space.add_blockref(block.name, (i, 0), dxfattribs={"layer": "INDOOR"})
        e.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR"), (1000, "OBJECT_ID"), (1000, str(i)),
                            (1000, "MARK_HANDLE"), (1000, "A")])
    e = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "OUTDOOR"})
    e.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR")])
    marker = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "MARK"})
    marker.set_xdata("DVM", [(1000, "INDOOR_HANDLE"), (1000, "9")])
    pipe = space.add_line((0, 0), (10, 0), dxfattribs={"layer": "DVM_PIPE"})
    pipe.set_xdata("DVM", [(1000, "SCHK_PIPE_ID"), (1000, "AB"), (1000, "SCHK_SYSTEM_ID"), (1070, 1)])
    layers = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not verified_unit_role(layers["INDOOR"])
    assert not typed_unit_role(layers["OUTDOOR"])
    assert recorded_dvm_pipe_role(layers["DVM_PIPE"])
    drain = space.add_line((10, 0), (20, 0), dxfattribs={"layer": "DVM_PIPE"})
    drain.set_xdata("DVM", [(1000, "SCHK_DRAIN_ID"), (1000, "AC"), (1000, "SCHK_DRAIN_DIR"), (1000, "S2E")])
    layers = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not recorded_dvm_pipe_role(layers["DVM_PIPE"])


def test_shared_geometry_and_nonplan_insert_prevent_forced_role(monkeypatch):
    doc = ezdxf.new()
    for app in ("DVM", "LATS_NODELINK", "LATS_PIPEINDEX"):
        doc.appids.add(app)
    space = doc.modelspace()
    block = doc.blocks.new("unit")
    block.add_circle((0, 0), 1, dxfattribs={"layer": "shared"})
    unit = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "DVM_INDOOR"})
    unit.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR"), (1000, "OBJECT_ID"), (1000, "1"),
                           (1000, "MARK_HANDLE"), (1000, "A")])
    marker = space.add_blockref(block.name, (0, 5), dxfattribs={"layer": "mark"})
    marker.set_xdata("DVM", [(1000, "INDOOR_HANDLE"), (1000, "9")])
    space.add_text("RA", dxfattribs={"layer": "DVM_INDOOR"})
    pipe = space.add_line((0, 0), (10, 0), dxfattribs={"layer": "shared"})
    pipe.set_xdata("LATS_NODELINK", [(1005, unit.dxf.handle), (1005, marker.dxf.handle)])
    pipe.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "12.7")])
    rows = enrich_layers(doc, layer_summary(doc))
    layers = {row["name"]: row for row in rows}
    assert not verified_refrigerant_role(layers["shared"])
    assert verified_unit_role(layers["DVM_INDOOR"])
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    evidence = Evidence(kind="CAD", document_id=job["document_id"], location={"handle": None, "layer": "*"})
    result = AIResult(role="L1", target_key="layers#1", pair_key="DVM_INDOOR", status="HELD", hold_code="AI_DISAGREE",
                      candidates={"gpt-6-luna": Candidate(value={"name": "DVM_INDOOR", "role": "UNKNOWN"},
                                  raw={"evidence": [], "sure": False, "reason": "보류"}, evidence=[evidence]),
                                  "claude-haiku-5-5": Candidate(value={"name": "DVM_INDOOR", "role": "UNIT_LABEL"},
                                  raw={"evidence": ["RA"], "sure": True, "reason": "장비"}, evidence=[evidence])},
                      agreed=False, source=evidence, calls=[])
    monkeypatch.setattr(jobs, "run_role", lambda *args, **kwargs: [result])
    # 근거가 없거나 부적합한 교차 확인 후보를 구조 단서만으로 확정하면 안 된다.
    assert jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())["DVM_INDOOR"]["status"] == "HELD"
    demolition = doc.blocks.new("철거_실내기")
    demolition.add_circle((0, 0), 1)
    space.add_blockref(demolition.name, (50, 0), dxfattribs={"layer": "DVM_INDOOR"})
    layers = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not typed_unit_role(layers["DVM_INDOOR"])


def test_branch_evidence_distinguishes_riser_holes_and_nonplan_annotations(monkeypatch):
    doc = ezdxf.new()
    for app in ("LATS_VERLOC", "LATS_MODELDATA", "LATS_PARENT", "LATS_RISERHOLE"):
        doc.appids.add(app)
    block = doc.blocks.new("fitting")
    block.add_circle((0, 0), 1)
    space = doc.modelspace()
    branch = space.add_blockref(block.name, (0, 0), dxfattribs={"layer": "joint"})
    branch.set_xdata("LATS_MODELDATA", [(1000, "AB1234")])
    branch.set_xdata("LATS_VERLOC", [(1002, "{"), (1070, 4), (1070, 5), (1040, 3.2), (1040, -0.3), (1040, 0.0), (1002, "}")])
    tag = space.add_blockref(block.name, (0, 5), dxfattribs={"layer": "tag"})
    tag.set_xdata("LATS_PARENT", [(1005, branch.dxf.handle)])
    text = space.add_text("Y1", dxfattribs={"layer": "label"})
    text.set_xdata("LATS_PARENT", [(1005, branch.dxf.handle)])
    diagram = space.add_blockref(block.name, (0, 10), dxfattribs={"layer": "tag_DIA"})
    diagram.set_xdata("LATS_PARENT", [(1005, branch.dxf.handle)])
    rows = enrich_layers(doc, layer_summary(doc))
    layers = {row["name"]: row for row in rows}
    assert layers["joint"]["cadEvidence"]["blocks"]["typedBranches"] == 1
    assert layers["tag"]["cadEvidence"]["references"]["branchParents"] == 1
    assert layers["label"]["cadEvidence"]["references"]["branchParents"] == 1
    assert "branchParents" not in layers["tag_DIA"]["cadEvidence"].get("references", {})
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    evidence = Evidence(kind="CAD", document_id=job["document_id"], location={"handle": None, "layer": "*"})
    result = AIResult(role="L1", target_key="layers#1", pair_key="joint", status="PENDING", hold_code=None,
                      candidates={"gpt-6-luna": Candidate(value={"name": "joint", "role": "UNKNOWN"},
                                  raw={"evidence": [], "sure": False, "reason": "보류"}, evidence=[evidence])},
                      agreed=None, source=evidence, calls=[])
    monkeypatch.setattr(jobs, "run_role", lambda *args, **kwargs: [result])
    assert jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())["joint"]["role"] == "UNKNOWN"
    hole = branch.copy()
    hole.dxf.layer = "hole"
    hole.set_xdata("LATS_RISERHOLE", [(1070, 1), (1070, 3), (1070, 2)])
    space.add_entity(hole)
    rows = enrich_layers(doc, layer_summary(doc))
    layers = {row["name"]: row for row in rows}
    assert "typedBranches" not in layers["hole"]["cadEvidence"].get("blocks", {})
    assert recorded_riser_hole_role(layers["hole"])
    result.pair_key = "hole"
    result.candidates["gpt-6-luna"].value = {"name": "hole", "role": "BRANCH_FITTING"}
    assert jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())["hole"]["role"] == "UNKNOWN"
    space.add_blockref(block.name, (20, 0), dxfattribs={"layer": "hole"})
    layers = {row["name"]: row for row in enrich_layers(doc, layer_summary(doc))}
    assert not recorded_riser_hole_role(layers["hole"])


def test_representative_titles_and_repeated_detail_context_use_general_cad_prompt(monkeypatch):
    doc = ezdxf.new(units=4)
    frame = doc.blocks.new("frame")
    frame.add_lwpolyline([(0, 0), (1000, 0), (1000, 700), (0, 700)], close=True)
    frame.add_text("도 면 명")
    symbol = doc.blocks.new("equipment")
    symbol.add_circle((0, 0), 10)
    doc.blocks.new("실내기").add_circle((0, 0), 10)
    doc.blocks.new("실외기").add_circle((0, 0), 10)
    space = doc.modelspace()
    for removal in (True, False):
        for index in range(1, 13):
            y = 2000 * (index + (0 if removal else 13))
            title = f"{index}층 냉난방 {'철거' if removal else '배관'} 평면도"
            space.add_blockref("frame", (0, y), dxfattribs={"layer": "0"})
            space.add_text(title, height=30, dxfattribs={"layer": "mixed"}).set_placement((100, y + 50))
            space.add_text(title, height=10, dxfattribs={"layer": "0"}).set_placement((900, y + 100))
            space.add_blockref("실내기", (700, y+450), dxfattribs={"layer": "actual"})
            space.add_blockref("실외기", (800, y+450), dxfattribs={"layer": "actual"})
            space.add_blockref(symbol.name, (900, y+450), dxfattribs={"layer": "actual"})
            if not removal:
                space.add_blockref(symbol.name, (300, y + 300), dxfattribs={"layer": "detail"})
                space.add_text("유선 리모컨").set_placement((320, y + 300))
                space.add_text("전선관 매립").set_placement((330, y + 300))
                space.add_line((500, y + 300), (600, y + 300), dxfattribs={"layer": "pipe"})
                space.add_lwpolyline([(500, y+350, 0.25), (600, y+350, 0)], format="xyb", dxfattribs={"layer": "curved"})
                for i in range(3):
                    space.add_text(f"IAC-{i}", dxfattribs={"layer": "mixed"}).set_placement((500 + 100*i, y+400))
    rows = enrich_layers(doc, layer_summary(doc))
    by_name = {r["name"]: r for r in rows}
    assert all("철거" in text for text in by_name["0"]["textSamples"])
    assert by_name["0"]["cadEvidence"]["references"]["sheetBorders"] == 24
    assert by_name["0"]["cadEvidence"]["titleKinds"] == {"demolitionPlan": 12, "newPlan": 12, "otherText": 24}
    assert by_name["detail"]["cadEvidence"]["repeatContexts"] == {"samePlacement": 12, "controlText": 12, "controlClues": 2, "multipleControlTexts": 12}
    assert by_name["pipe"]["cadEvidence"]["sheetPaths"] == {"newPlan": 12}
    assert by_name["curved"]["cadEvidence"]["sheetPaths"] == {"newPlan": 12}
    assert by_name["actual"]["cadEvidence"]["sheetUnits"] == {"indoor": 12, "outdoor": 12}
    ref = DocumentRef(id=uuid4(), role="DRAWING", file_name="a.dxf", extension="dxf")
    module, tasks = L1LayerModule().for_layers(WorkerContext(uuid4(), rows, RoleLimits()), ref)
    assert module.prompt_version == "l1-v6"
    actual = next(task.private["layers"]["0"] for task in tasks if "0" in task.private["layers"])
    assert any("철거" in text for text in actual["textSamples"])
    assert any("배관" in text for text in actual["textSamples"])
    assert len(actual["textSamples"]) <= 10

    job = {"id": uuid4(), "document_id": ref.id, "file_name": ref.file_name}
    evidence = Evidence(kind="CAD", document_id=ref.id, location={"handle": None, "layer": "*"})
    results = [AIResult(role="L1", target_key="layers#1", pair_key=name, status="PENDING", hold_code=None,
                        candidates={"gpt-6-luna": Candidate(value={"name": name, "role": role},
                            raw={"evidence": samples, "sure": False, "reason": "역할 후보"}, evidence=[evidence])},
                        agreed=None, source=evidence, calls=[])
               for name, role, samples in (("mixed", "TITLE_BLOCK", ["1층 냉난방 철거 평면도"]),
                                           ("detail", "UNIT_LABEL", []), ("actual", "UNKNOWN", []))]
    monkeypatch.setattr(jobs, "run_role", lambda *args, **kwargs: results)
    candidates = jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())
    assert candidates["mixed"]["role"] == "ANNOTATION" and candidates["mixed"]["status"] == "UNSURE"
    assert candidates["detail"]["status"] == "HELD"
    assert candidates["actual"]["role"] == "UNIT_LABEL" and candidates["actual"]["status"] == "UNSURE"

    from worker.layer_evidence import plan_equipment_hint
    assert not plan_equipment_hint({**by_name["actual"], "name": "기존장비"})
    assert not plan_equipment_hint({**by_name["actual"], "name": "장비범례"})
    assert not plan_equipment_hint({**by_name["actual"], "textSamples": ["기존 장비"]})


def test_same_control_label_at_several_repeated_positions_is_one_clue():
    from worker import sheet_evidence
    doc = ezdxf.new(units=4)
    symbol = doc.blocks.new("symbol")
    symbol.add_circle((0, 0), 100)
    regions = {(0, 0, 20000, 20000): "newPlan", (0, 30000, 20000, 50000): "newPlan"}
    for _, y, _, _ in regions:
        for x in (2000, 16000):
            doc.modelspace().add_blockref(symbol.name, (x, y+2000), dxfattribs={"layer": "detail"})
            doc.modelspace().add_text("유선 리모컨").set_placement((x+200, y+2000))
        doc.modelspace().add_text("전선관 매립").set_placement((10000, y+17000))
    hints = sheet_evidence.summarize(doc, ({}, list(regions), regions), 1.0)
    assert hints["detail"]["repeatContexts"] == {"samePlacement": 4, "controlText": 4, "controlClues": 1}


def test_connected_fitting_hint_requires_reciprocal_pipe_records(monkeypatch):
    doc = ezdxf.new()
    for app in ("LATS_VERLOC", "LATS_MODELDATA", "LATS_NODELINK", "LATS_PIPEINDEX", "LATS_PORTLINK", "LATS_RISERHOLE"):
        doc.appids.add(app)
    doc.blocks.new("symbol").add_circle((0, 0), 1)
    space = doc.modelspace()
    fittings = []
    for i, kind in enumerate((5, 5, 6)):
        fitting = space.add_blockref("symbol", (i * 10, 0), dxfattribs={"layer": "joints"})
        fitting.set_xdata("LATS_MODELDATA", [(1000, "AB1234")])
        fitting.set_xdata("LATS_VERLOC", [(1002, "{"), (1070, 4), (1070, kind), (1040, 3.2),
                                           (1040, -0.3), (1040, 0.0), (1002, "}")])
        fittings.append(fitting)
    for i, fitting in enumerate(fittings):
        pipes = []
        for other in fittings:
            if other is fitting:
                continue
            pipe = space.add_line(fitting.dxf.insert, other.dxf.insert, dxfattribs={"layer": "pipe"})
            pipe.set_xdata("LATS_NODELINK", [(1005, fitting.dxf.handle), (1005, other.dxf.handle)])
            pipe.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "12.7")])
            pipes.append((1005, pipe.dxf.handle))
        fitting.set_xdata("LATS_PORTLINK", pipes)
    rows = enrich_layers(doc, layer_summary(doc))
    actual = next(row for row in rows if row["name"] == "joints")
    assert connected_fitting_hint(actual)
    assert not connected_fitting_hint({**actual, "name": "기존 분기관"})
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    evidence = Evidence(kind="CAD", document_id=job["document_id"], location={"handle": None, "layer": "*"})
    result = AIResult(role="L1", target_key="layers#1", pair_key="joints", status="PENDING", hold_code=None,
                      candidates={"gpt-6-luna": Candidate(value={"name": "joints", "role": "UNKNOWN"},
                          raw={"evidence": [], "sure": False}, evidence=[evidence])}, agreed=None, source=evidence, calls=[])
    monkeypatch.setattr(jobs, "run_role", lambda *args, **kwargs: [result])
    candidate = jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())["joints"]
    assert (candidate["role"], candidate["status"]) == ("BRANCH_FITTING", "UNSURE")
    routing = Routing()
    monkeypatch.setattr(routing, "verifier_provider", lambda role: object())
    result.hold_code = "AI_DISAGREE"
    result.agreed = False
    result.status = "HELD"
    candidate = jobs.suggest_layer_roles(job, enrich_layers(doc, layer_summary(doc)), L1LayerModule(), routing)["joints"]
    assert candidate["role"] == "UNKNOWN"
    fittings[0].set_xdata("LATS_RISERHOLE", [(1070, 1)])
    actual = next(row for row in enrich_layers(doc, layer_summary(doc)) if row["name"] == "joints")
    assert not connected_fitting_hint(actual)


def test_pipe_evidence_retry_keeps_role_and_requires_valid_source(monkeypatch):
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (50, 0), dxfattribs={"layer": "pipe"})
    doc.modelspace().add_text("Ø9.52", dxfattribs={"layer": "pipe"})
    rows = enrich_layers(doc, layer_summary(doc))
    rows.append({"name": "note", "entityCounts": {"TEXT": 1}, "textSamples": ["문자\u2028구분"]})
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    calls = []
    retry_role = "REFRIGERANT_PIPE"

    def fake_run(module, ctx, doc, provider, budget, verifier, *, tasks):
        calls.append(tasks)
        task = tasks[0]
        raw = {"name": "pipe", "role": "REFRIGERANT_PIPE" if len(calls) == 1 else retry_role,
               "evidence": ["Ø99"] if len(calls) == 1 else ["Ø9.52"], "sure": True}
        candidate, = module.postprocess(task, {"layers": [raw]})
        return [AIResult(role="L1", target_key=task.target_key, pair_key="pipe",
                         status="HELD" if candidate.hold_code else "PENDING", hold_code=candidate.hold_code,
                         candidates={"gpt-6-luna": candidate}, agreed=None, source=task.source, calls=[])]

    monkeypatch.setattr(jobs, "run_role", fake_run)
    result = jobs.suggest_layer_roles(job, list(rows), L1LayerModule(), Routing())["pipe"]
    assert result["status"] == "SURE" and result["evidenceSamples"] == ["Ø9.52"]
    assert len(calls) == 2
    assert calls[1][0].private["layers"]["pipe"]["textSamples"] == ["Ø9.52"]
    calls.clear()
    retry_role = "DRAIN_PIPE"
    result = jobs.suggest_layer_roles(job, list(rows), L1LayerModule(), Routing())["pipe"]
    assert result["status"] == "HELD" and result["role"] == "REFRIGERANT_PIPE"


def test_dvm_fitting_hint_requires_same_definition_and_pipe_system():
    doc = ezdxf.new()
    doc.appids.add("DVM")
    doc.appids.add("LATS_RISERHOLE")
    doc.blocks.new("fitting").add_circle((0, 0), 1)
    doc.blocks.new("other").add_circle((0, 0), 3)
    floor = doc.blocks.new("floor")
    doc.modelspace().add_blockref(floor.name, (0, 0))
    first = floor.add_blockref("fitting", (0, 0), dxfattribs={"layer": "joint"})
    first.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "JOINT"), (1000, "SCHK_SYSTEM_ID"), (1070, 2)])
    second = floor.add_blockref("fitting", (5, 0), dxfattribs={"layer": "joint"})
    second.set_xdata("DVM", [(1000, "SCHK_SYSTEM_ID"), (1070, 2)])
    third = floor.add_blockref("fitting", (10, 0), dxfattribs={"layer": "joint"})
    pipe = floor.add_line((0, 0), (5, 0), dxfattribs={"layer": "pipe"})
    pipe.set_xdata("DVM", [(1000, "SCHK_PIPE_ID"), (1000, "AB"), (1000, "SCHK_SYSTEM_ID"), (1070, 2)])
    def hint():
        return connected_fitting_hint(next(r for r in enrich_layers(doc, layer_summary(doc)) if r["name"] == "joint"))
    assert hint()
    second.set_xdata("DVM", [(1000, "SCHK_SYSTEM_ID"), (1070, 3)])
    assert not hint()
    second.set_xdata("DVM", [(1000, "SCHK_SYSTEM_ID"), (1070, 2)])
    third.set_xdata("LATS_RISERHOLE", [(1070, 1)])
    assert not hint()
    third.discard_xdata("LATS_RISERHOLE")
    other = floor.add_blockref("other", (15, 0), dxfattribs={"layer": "joint"})
    assert not hint()
    other.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "JOINT"), (1000, "SCHK_SYSTEM_ID"), (1070, 2)])
    assert not hint()


def test_equipment_table_headers_represented_and_legend_candidate_held(monkeypatch):
    doc = ezdxf.new()
    space = doc.modelspace()
    for i in range(12):
        space.add_text(str(i), dxfattribs={"layer": "schedule"})
    headers = ["장비번호", "(모델명)", "수량", "냉방 능력(kW)"]
    for header in headers:
        space.add_text(header, dxfattribs={"layer": "schedule"})
    space.add_line((0, 0), (20, 0), dxfattribs={"layer": "schedule"})
    space.add_text("A Ø9.52 / Ø15.88", dxfattribs={"layer": "legend"})
    rows = enrich_layers(doc, layer_summary(doc))
    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf"}
    def fake_run(module, ctx, doc, primary, budget, verifier, *, tasks):
        task = tasks[0]
        sent = task.private["layers"]["schedule"]
        assert set(headers) <= set(sent["textSamples"])
        results = []
        for name, quote in (("schedule", "수량"), ("legend", "A Ø9.52 / Ø15.88")):
            candidate, = module.postprocess(task, {"layers": [
                {"name": name, "role": "LEGEND_TABLE", "evidence": [quote], "sure": True}]})
            assert candidate.hold_code is None
            results.append(AIResult(role="L1", target_key=task.target_key, pair_key=name, status="PENDING",
                hold_code=None, candidates={"gpt-6-luna": candidate}, agreed=None, source=task.source, calls=[]))
        return results
    monkeypatch.setattr(jobs, "run_role", fake_run)
    result = jobs.suggest_layer_roles(job, rows, L1LayerModule(), Routing())
    assert result["schedule"]["holdCode"] == "CAD_MIXED_LAYER"
    assert result["legend"]["status"] == "SURE"
