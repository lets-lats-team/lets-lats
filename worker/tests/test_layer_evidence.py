import json
from uuid import uuid4

import ezdxf

from worker.cad import layer_summary
from worker import jobs
from worker.layer_evidence import (enrich_layers, recorded_dvm_pipe_role, recorded_riser_hole_role, typed_unit_role,
                                   verified_refrigerant_role, verified_unit_role)
from worker.roles.contract import AIResult, Candidate, DocumentRef, Evidence, RoleLimits
from worker.roles.l1_layer.checks import role_hold
from worker.roles.l1_layer.module import L1LayerModule, diagram_copies
from worker.gateway.context import WorkerContext
from worker.gateway.routing import Routing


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
