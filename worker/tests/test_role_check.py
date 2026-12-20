from copy import deepcopy

import ezdxf
import pytest

from worker import cad, cad_graph, role_check


def example():
    doc = ezdxf.new()
    doc.units = 4
    doc.blocks.new("EQ").add_circle((0, 0), 25)
    space = doc.modelspace()
    roles = {"ODU": "UNIT_LABEL", "IDU": "UNIT_LABEL", "냉매배관": "REFRIGERANT_PIPE", "DVM_PIPE": "UNKNOWN"}
    for y, layer in enumerate(["냉매배관", "DVM_PIPE"]):
        start, end = (0, y * 5000), (3000, y * 5000)
        space.add_blockref("EQ", start, dxfattribs={"layer": "ODU"})
        space.add_blockref("EQ", end, dxfattribs={"layer": "IDU"})
        space.add_line(start, end, dxfattribs={"layer": layer})
    inp = {"layerRoles": roles, "pipingMode": "NEW_ROUTE"}
    return doc, cad.layer_summary(doc, equipment=True), inp, cad_graph.build(doc, roles, inp)


@pytest.mark.parametrize("name", ["도시가스-DVM_PIPE", "DVM_PIPE-GAS", "냉매_LNG", "DVM_PIPE_의료가스"])
def test_gas_layer_is_not_suggested_even_if_it_completes_a_system(name):
    doc, _, inp, graph = example()
    for entity in doc.modelspace():
        if entity.dxf.layer == "DVM_PIPE":
            entity.dxf.layer = name
    roles = inp["layerRoles"]
    roles[name] = roles.pop("DVM_PIPE")
    assert role_check.suggest(doc, cad.layer_summary(doc), inp, graph, lambda: None) is None

    # 사용자가 직접 지정한 역할은 재분석에도 그대로 쓴다.
    roles[name] = "REFRIGERANT_PIPE"
    assert cad_graph.build(doc, roles, inp)["stats"]["trees"] == 2


def test_missing_independent_system():
    doc, layers, inp, graph = example()
    saved = deepcopy((layers, inp, graph))
    assert role_check.suggest(doc, layers, inp, graph, lambda: None) == {
        "layer": "DVM_PIPE", "fromRole": "UNKNOWN", "role": "REFRIGERANT_PIPE",
        "beforeTrees": 1, "afterTrees": 2, "beforeIndoor": 1, "afterIndoor": 2}
    assert (layers, inp, graph) == saved


def test_diagram_pipe_context_requires_shared_curves_and_verified_diagram(monkeypatch):
    doc = ezdxf.new()
    space = doc.modelspace()
    for y in (10, 30):
        space.add_lwpolyline([(10,y,.4), (20,y,-.4), (30,y,0)], format="xyb", dxfattribs={"layer":"REFRIGERANT"})
        space.add_lwpolyline([(1010,y,-.4), (1015,y,.4), (1020,y,0)], format="xyb", dxfattribs={"layer":"REFRIGERANT"})
    plan, diagram = (0,0,100,100), (1000,0,1100,100)
    row = {"name": "REFRIGERANT", "textSamples": [], "entityCounts":{"LWPOLYLINE":4},
           "cadEvidence": {"sheetPaths": {"newPlan": 2, "diagram": 2}, "modelspaceCounts":{"LWPOLYLINE":4}}}
    tree = {"systemNames": ["1"], "unitMemberships": [{"name": "1"}], "diagramMembers": [
        {"name": "1", "kind": "OUTDOOR", "x": 1040, "y": 0}, {"name": "1", "kind": "INDOOR", "x": 1040, "y": 20}]}
    graph = {"systems": [{"graph": tree}], "mmPerUnit": 1, "planFrames": (plan,)}
    monkeypatch.setattr(role_check.cad_sheets, "select_plans", lambda *args: ({plan:"1층"}, (plan, diagram), {plan:"newPlan", diagram:"diagram"}))
    assert "같은 곡선 형상" in role_check.pipe_diagram_context(doc, row, graph)
    tree["diagramMembers"][0]["name"] = "2"
    tree["diagramMembers"][1]["name"] = "2"
    assert role_check.pipe_diagram_context(doc, row, graph) is None
    row["cadEvidence"]["sheetPaths"].pop("newPlan")
    assert role_check.pipe_diagram_context(doc, row, graph) is None


@pytest.mark.parametrize("diagram", [True, False])
def test_recover_together_requires_source_and_complete_tree(monkeypatch, diagram):
    frames = ((0, 0, 100, 100),)
    candidates = {name: {"role": "UNKNOWN", "status": "UNSURE"} for name in ("A", "B", "C")}
    layers = [{"name": name, "cadEvidence": {"sheetInserts" if name == "A" else "sheetPaths": {"newPlan": 1}}} for name in candidates]
    graph = {"planFrames": frames, "systems": []}
    tree = {"root": {"type": "BRANCH"}, "systemNames": ["1"], "unitMemberships": [{"name": "1"}],
            "diagramMembers": [{"name": "1"}] if diagram else [],
            "nodes": [{"layer": "A", "kind": "OUTDOOR"}, {"layer": "B", "kind": "BRANCH"}],
            "segments": [], "pipes": []}
    monkeypatch.setattr(role_check, "_choices", lambda *args: [(0, "A", "UNKNOWN", "UNIT_LABEL"),
                         (1, "B", "UNKNOWN", "BRANCH_FITTING"), (1, "C", "UNKNOWN", "BRANCH_FITTING")])
    trials = []

    def build(doc, roles, inp):
        assert roles == inp["layerRoles"]
        trials.append(roles)
        return {"planFrames": frames, "systems": [{"graph": tree}]}

    monkeypatch.setattr(cad_graph, "build", build)
    result = role_check.recover_candidates(None, layers, {"pipingMode": "NEW_ROUTE"}, graph, candidates)
    if diagram:
        assert set(result[1]) == {"A", "B"}
        assert trials[-1]["C"] == "UNKNOWN"
        assert result[1]["A"]["status"] == "UNSURE"
    else:
        assert result is None


@pytest.mark.parametrize("role", ["UNIT_LABEL", "REFRIGERANT_PIPE"])
def test_source_geometry_trial_can_recover_named_members_before_tree_completion(monkeypatch, role):
    frames = ((0, 0, 100, 100),)
    candidates = {"A": {"role": "UNKNOWN", "status": "SURE"}}
    row = {"name":"A", "entityCounts":{"LINE":4}, "textSamples":[],
           "cadEvidence":{"sheetPaths":{"newPlan":3,"diagram":1}, "modelspaceCounts":{"LINE":4}}}
    if role == "UNIT_LABEL":
        row["textSamples"] = ["실내기 2대", "MODEL123"]
        row["cadEvidence"]["sheetTexts"] = {"newPlan":2}
    graph = {"planFrames":frames,"systems":[],"indoorPipeLayers":[]}
    tree = {"candidates":[{"layer":"A","handle":str(i),"kind":"INDOOR"} for i in (1,2)],
            "unitMemberships":[{"name":"1","handle":str(i)} for i in (1,2)],
            "diagramMembers":[{"name":"1"}],"pipes":[{"layer":"A"}]}
    monkeypatch.setattr(role_check, "_choices", lambda *args: [])
    monkeypatch.setattr(cad_graph, "build", lambda doc, roles, inp: {**graph,"systems":[{"graph":tree}]})
    trial = role_check.recover_partial_candidates(None, [row], {"pipingMode":"NEW_ROUTE"}, graph, candidates)
    assert trial[1]["A"]["role"] == role and trial[1]["A"]["status"] == "UNSURE"
    tree["diagramMembers"].clear()
    assert role_check.recover_partial_candidates(None, [row], {"pipingMode":"NEW_ROUTE"}, graph, candidates) is None


@pytest.mark.parametrize("case", ["connected", "gap", "no_membership", "support", "block_only"])
def test_drawn_outdoor_and_pipe_roles_can_be_tested_together(monkeypatch, case):
    frames = ((0, 0, 100, 100),)
    name = "OUTDOOR_BASE" if case == "support" else "OUTDOOR"
    candidates = {key: {"role": "UNKNOWN", "status": "UNSURE"} for key in (name, "P")}
    layers = [
        {"name": name, "entityCounts": {"LINE": 8, "TEXT": 1}, "textSamples": ["EHP"],
         "cadEvidence": {"sheetPaths": {} if case == "block_only" else {"newPlan": 8},
                         "sheetTexts": {"newPlan": 1}}},
        {"name": "P", "entityCounts": {"LINE": 6}, "textSamples": [],
         "cadEvidence": {"sheetPaths": {"newPlan": 4, "diagram": 2}, "modelspaceCounts": {"LINE": 6}}},
    ]
    baseline = {"planFrames": frames, "systems": [], "indoorPipeLayers": []}
    tree = {"unitMemberships": [{"name": "1", "handle": h} for h in ("1", "2")],
            "diagramMembers": [] if case == "no_membership" else [{"name": "1"}],
            "candidates": [{"layer": name, "handle": h, "kind": "OUTDOOR"} for h in ("1", "2")],
            "pipes": [{"layer": "P"}]}

    def build(doc, roles, inp):
        assert inp["layerRoles"] == roles
        if case == "gap" or roles[name] != "UNIT_LABEL" or roles["P"] != "REFRIGERANT_PIPE":
            return baseline
        return {**baseline, "systems": [{"graph": tree}]}

    monkeypatch.setattr(cad_graph, "build", build)
    result = role_check.recover_partial_candidates(None, layers, {"pipingMode": "NEW_ROUTE"}, baseline, candidates)
    if case == "connected":
        assert {key: value["role"] for key, value in result[1].items()} == {name: "UNIT_LABEL", "P": "REFRIGERANT_PIPE"}
    else:
        assert result is None


@pytest.mark.parametrize("count", [1, 2])
def test_contextual_pipe_recovery_uses_neutral_role_and_majority(monkeypatch, count):
    doc = ezdxf.new()
    lines = [doc.modelspace().add_line((i, 0), (i + 1, 0), dxfattribs={"layer": "A"}) for i in range(3)]
    frames = ((0, 0, 100, 100),)
    graph = {"planFrames": frames, "indoorPipeLayers": [], "stats": {"indoorUnits": 2, "outdoorUnits": 0, "trees": 0}}
    candidates = {"A": {"role": "ARCH_BACKGROUND", "status": "SURE"}}
    layers = [{"name": "A", "textSamples": [], "cadEvidence": {"sheetPaths": {"newPlan": 3}}}]
    layers.append({"name": "EMPTY", "textSamples": [], "cadEvidence": {"sheetPaths": {"newPlan": 1}}})
    calls = []

    def build(doc, roles, inp):
        calls.append(roles["A"])
        assert roles == inp["layerRoles"]
        if roles["A"] == "UNKNOWN":
            return {**graph, "contextualRoles": {e.dxf.handle: "REFRIGERANT_PIPE" for e in lines[:count]}}
        return {**graph, "indoorPipeLayers": ["a"]}

    monkeypatch.setattr(cad_graph, "build", build)
    result = role_check.recover_contextual_pipes(doc, layers, {"pipingMode": "NEW_ROUTE"}, graph, candidates)
    if count == 2:
        assert calls == ["UNKNOWN", "REFRIGERANT_PIPE"]
        assert result[1]["A"]["role"] == "REFRIGERANT_PIPE"
    else:
        assert calls == ["UNKNOWN"] and result is None


def test_visible_unit_recovery_requires_all_placed_units_to_have_membership(monkeypatch):
    stats = {"indoorUnits": 1, "outdoorUnits": 1}
    graph = {"planFrames": ((0, 0, 100, 100),), "stats": stats, "systems": [{"graph": {
        "candidates": [{"kind": "OUTDOOR", "handle": "1", "layer": "A"}], "unitMemberships": [{"handle": "1"}]}}]}
    candidates = {"A": {"role": "UNKNOWN", "status": "SURE"}}
    row = {"name": "A", "entityCounts": {"INSERT": 1}, "cadEvidence": {
        "modelspaceCounts": {"INSERT": 1}, "sheetInserts": {"newPlan": 1}}}
    monkeypatch.setattr(cad_graph, "build", lambda *args: graph)
    assert role_check.recover_visible_units(None, [row], {}, graph, candidates)[1]["A"]["role"] == "UNIT_LABEL"
    graph["systems"][0]["graph"]["unitMemberships"].clear()
    assert role_check.recover_visible_units(None, [row], {}, graph, candidates) is None


@pytest.mark.parametrize("case", ["moved", "rerouted", "frames", "failed", "unchanged", "manual", "reuse", "first"])
def test_unsafe_trial(monkeypatch, case):
    doc, layers, inp, graph = example()
    roles = dict(inp["layerRoles"], DVM_PIPE="REFRIGERANT_PIPE")
    result = cad_graph.build(doc, roles, dict(inp, layerRoles=roles))
    first = result["systems"][0]["graph"]
    if case == "moved":
        first["nodes"][1]["x"] += 1
    if case == "rerouted":
        first["segments"][0]["to"] = "other"
    if case == "frames":
        result["planFrames"] = ("other",)
    if case == "manual":
        inp["topologyHints"] = {"links": [{"x": 1}]}
    if case == "reuse":
        inp["pipingMode"] = "REUSE_PIPE"
    if case == "first":
        inp.pop("layerRoles")

    def trial(*args, **kwargs):
        if case == "failed":
            raise ValueError()
        return graph if case == "unchanged" else result

    monkeypatch.setattr(cad_graph, "build", trial)
    assert role_check.suggest(doc, layers, inp, graph, lambda: None) is None


def test_equal_alternatives():
    doc, layers, inp, graph = example()
    space = doc.modelspace()
    space.add_line((0, 5000), (3000, 5000), dxfattribs={"layer": "냉매배관2"})
    calls = []
    assert role_check.suggest(doc, cad.layer_summary(doc), inp, graph, lambda: calls.append(1)) is None
    assert len(calls) == 2
    space.add_line((0, 5000), (3000, 5000), dxfattribs={"layer": "냉매배관3"})
    assert role_check.suggest(doc, cad.layer_summary(doc), inp, graph, lambda: pytest.fail()) is None


def test_copies_and_symbols():
    doc, layers, inp, graph = example()
    doc.blocks.new("REFNET")
    for name in ("TABLE_BODY", "기존", "EXISTING", "철거", "DEMO"):
        doc.modelspace().add_blockref("REFNET", (0, 0), dxfattribs={"layer": name})
        layers.append({"name": name, "entityCounts": {"INSERT": 1}})
    for name in ("DVM_PIPE_DIA", "분기관기호박스"):
        layers.append({"name": name, "entityCounts": {"LWPOLYLINE" if "기호" in name else "LINE": 1}})
    assert [c[1] for c in role_check._choices(doc, layers, inp["layerRoles"])] == ["DVM_PIPE"]


@pytest.mark.parametrize("block", [True, False])
def test_branch_evidence_precedes_generic_lines(block):
    doc = ezdxf.new()
    space = doc.modelspace()
    if block:
        doc.blocks.new("REFNET").add_point((0, 0))
        space.add_blockref("REFNET", (0, 0), dxfattribs={"layer": "P-01"})
    else:
        space.add_lwpolyline([(600, 50), (0, 50), (0, -50), (240, -50), (140, -150), (0, -150),
                              (0, -250), (180, -250), (380, -50), (600, -50)],
                             close=True, dxfattribs={"layer": "분기관1"})
    for name in ("분기관2", "분기관3"):
        space.add_lwpolyline([(0, 0), (1, 2)], dxfattribs={"layer": name})
    rows = sorted(role_check._choices(doc, cad.layer_summary(doc), {}))
    assert rows[0] == (0, "P-01" if block else "분기관1", "UNKNOWN", "BRANCH_FITTING")
    assert [r[0] for r in rows[1:]] == [1, 1]


def test_lease_loss_is_not_a_candidate_error(monkeypatch):
    args = example()

    def fail(*args):
        raise RuntimeError()

    with pytest.raises(RuntimeError):
        role_check.suggest(*args, fail)
    monkeypatch.setattr(role_check, "_choices", fail)
    assert role_check.suggest(*args, lambda: None) is None


@pytest.mark.parametrize("old", ["UNKNOWN", "REFRIGERANT_PIPE"])
def test_mixed_layer_requires_one_winner(old):
    doc, layers, inp, _ = example()
    roles = dict(inp["layerRoles"], DVM_PIPE="REFRIGERANT_PIPE", IDU=old)
    inp["layerRoles"] = roles
    doc.blocks.new("REFNET")
    doc.modelspace().add_blockref("REFNET", (10000, 0), dxfattribs={"layer": "IDU"})
    next(l for l in layers if l["name"] == "IDU")["equipmentHints"] = {"unitBlocks": 2}
    calls = []
    suggestion = role_check.suggest(doc, layers, inp, cad_graph.build(doc, roles, inp), lambda: calls.append(1))
    assert len(calls) == 2
    assert suggestion["role"] == "UNIT_LABEL"


@pytest.mark.parametrize("case", ["", "gap", "inside", "power"])
def test_capacity_only_requires_connected_outdoor(monkeypatch, case):
    from .test_plan_links import ROLES, linked

    reader = linked(case).r
    doc = reader.doc
    doc.units = 4
    doc.modelspace().query("INSERT").first.dxf.layer = "X"
    monkeypatch.setattr(cad_graph.cad_sheets, "select_plans", lambda *_: (reader.frames, tuple(reader.frames)))
    roles = dict(ROLES, X="UNKNOWN")
    inp = {"layerRoles": roles, "pipingMode": "NEW_ROUTE"}
    graph = cad_graph.build(doc, roles, inp)
    change = role_check.suggest(doc, cad.layer_summary(doc, equipment=True), inp, graph, lambda: None)
    if not case:
        assert change["layer"] == "X" and change["role"] == "UNIT_LABEL" and change["afterTrees"] == 1
    else:
        assert change is None


def test_open_count_is_not_the_criterion():
    doc, layers, inp, _ = example()
    inp["layerRoles"].update({"냉매배관": "UNKNOWN", "DVM_PIPE": "ANNOTATION"})
    graph = cad_graph.build(doc, inp["layerRoles"], inp)
    assert not any(t["kind"] == "OPEN" for s in graph["systems"] for t in s["graph"]["terminals"])
    assert role_check.suggest(doc, layers, inp, graph, lambda: None)["afterTrees"] == 1
    baseline = deepcopy(graph)
    baseline["systems"][0]["graph"]["terminals"].append({"kind": "OPEN"})
    assert role_check._compare(baseline, graph, "냉매배관", "UNKNOWN", "REFRIGERANT_PIPE") is None
    doc.modelspace().add_text("1층", dxfattribs={"layer": "TEXT"})
    roles = {**inp["layerRoles"], "냉매배관": "REFRIGERANT_PIPE", "TEXT": "UNKNOWN"}
    assert not list(role_check._choices(doc, cad.layer_summary(doc), roles))
