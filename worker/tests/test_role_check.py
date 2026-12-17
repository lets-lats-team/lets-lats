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
