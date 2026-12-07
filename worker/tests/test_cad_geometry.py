"""모델 공간의 배관과 장비 근거로 계통을 만드는 회귀 시험이다."""
import math

import pytest

from worker import cad_geometry as geo, cad_graph as cg, cad_terminals
from worker.cad_text import Label, ScheduleRow
from .test_cad_graph import ROLES, blank, line, mark, unit, xdata


def test_tee_at_midpoint_and_endpoints_ignore_plain_crossing():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    unit(m, (2000, 1500))
    line(m, (0, 0), (4000, 0))
    line(m, (2000, 0), (2000, 1500))
    line(m, (1000, -1000), (1000, 1000))
    result = cg.build(doc, ROLES, {})
    graph = result["systems"][0]["graph"]
    assert graph["root"]["type"] == "BRANCH"
    assert [s["lengthM"] for s in graph["segments"]] == [2, 1.5, 2]
    assert len(graph["pipes"]) == 3
    unit(m, (2000, -1000))
    line(m, (2000, 0), (2000, -1000))
    assert cg.build(doc, ROLES, {})["systems"][0]["graph"]["holdReason"] == "NOT_BINARY"


def test_anonymous_block_inherited_pipe_and_exploded_rectangle():
    doc = blank()
    m = doc.modelspace()
    roles = {**ROLES, "실외기": "UNIT_LABEL", "실내기": "UNIT_LABEL"}
    b = doc.blocks.new("*U123")
    b.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True)
    m.add_blockref(b.name, (0, 0), dxfattribs={"layer": "실외기"})
    coords = [(3000, -250), (3500, -250), (3500, 250), (3000, 250)]
    for a, b in zip(coords, coords[1:] + coords[:1]):
        m.add_line(a, b, dxfattribs={"layer": "실내기"})
    pipes = doc.blocks.new("route")
    pipes.add_polyline2d([(200, 25), (3000, 25)])
    m.add_blockref(pipes.name, (0, 0), dxfattribs={"layer": "PIPE"})
    g = cg.build(doc, roles, {})["systems"][0]["graph"]
    assert g["root"]["type"] == "INDOOR" and g["segments"][0]["lengthM"] == 2.8


def test_model_and_diameter_use_unique_segment_and_respect_kind_conflict(monkeypatch):
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    end = unit(m, (6000, 0), kind=None)
    line(m, (0, 0), (3000, 0))
    line(m, (3000, 0), (6000, 0))
    labels = [Label("m", "", "ID", "UNIT_LABEL", 6000, 50, 40, "XY100", "MODEL", model="XY100"),
              Label("p", "", "TAG", "PIPE_TAG", 3000, 50, 40, "관경", "DIAMETER", liquid_mm=6.35, gas_mm=12.7)]
    monkeypatch.setattr(cg.cad_text, "labels", lambda *_: labels)
    monkeypatch.setattr(cg.cad_text, "equipment_schedule", lambda _: [ScheduleRow("INDOOR_UNIT", None, "XY100", None, None, None)])
    g = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert g["root"]["model"] == "XY100"
    assert (g["segments"][0]["liquidMm"], g["segments"][0]["gasMm"]) == (6.35, 12.7)
    xdata(end, OBJECT_TYPE="OUTDOOR")
    assert cg.build(doc, ROLES, {})["systems"][0]["graph"]["holdReason"] == "UNKNOWN_UNIT_KIND"


def test_hints_make_units_and_connect_only_specified_terminals():
    doc = blank()
    m = doc.modelspace()
    line(m, (0, 0), (1000, 0))
    line(m, (3500, 1000), (3500, 4000))
    unit(m, (3500, 4000))
    hints = {"units": [{"x": 0, "y": 0, "kind": "OUTDOOR", "model": "A"},
                       {"x": 50000, "y": 50000, "kind": "INDOOR"}],
             "links": [{"from": [1000, 0], "to": [3500, 1000], "floors": 2},
                       {"from": [50000, 50000], "to": [0, 0]}]}
    out = cg.build(doc, ROLES, {"topologyHints": hints, "floorHeightM": 3})
    g = out["systems"][0]["graph"]
    assert g["outdoor"]["model"] == "A" and g["root"]["type"] == "INDOOR"
    assert (g["segments"][0]["lengthM"], g["segments"][0]["heightDiffM"]) == (10, -6)
    assert (out["stats"]["unmatchedUnitHints"], out["stats"]["unmatchedLinkHints"]) == (1, 1)
    assert len(g["pipes"]) == 2


def test_dense_port_tie_uses_all_insertions():
    doc = blank()
    m = doc.modelspace()
    a = unit(m, (0.008, 0), "OUTDOOR")
    doc.blocks.get(a.dxf.name).add_point((-0.008, 0))
    unit(m, (0.009, 0))
    line(m, (0, 0), (2000, 0))
    g = cg._Graph(cg._Reader(doc, ROLES), 1)
    assert g.kind[g.edges[0][0]] == "OPEN"


def test_own_models_and_kind_constraints_remain_in_mark_competition():
    doc = blank()
    m = doc.modelspace()
    a = unit(m, (0, 0), "OUTDOOR")
    a.add_attrib("MNAME", "SELF")
    unit(m, (300, 0), "OUTDOOR")
    unit(m, (50, 0))
    mark(m, (50, 0), "실외기", OUTDOOR_HANDLE="a")
    r = cg._Reader(doc, ROLES)
    found = cg._unit_marks(r, 0.001)
    assert list(found) == [0] and found[0]["MNAME"] == "SELF"


def test_old_owner_is_evidence_and_two_parallel_lines_share_a_route():
    doc = blank()
    m = doc.modelspace()
    a = unit(m, (0, 0), kind=None)
    b = unit(m, (3000, 0), kind=None)
    xdata(a, objectId=21, markHandle="aa")
    xdata(b, objectId=34, objectidOD=21)
    for y in (-20, 20):
        line(m, (50, y), (2950, y))
    out = cg.build(doc, ROLES, {})
    g = out["systems"][0]["graph"]
    assert g["dvmSystemId"] == "21" and g["root"]["type"] == "INDOOR"
    assert len(g["pipes"]) == 2 and g["segments"][0]["lengthM"] == 2.9


def test_arc_spline_and_damaged_line():
    doc = blank()
    m = doc.modelspace()
    unit(m, (1000, 0), "OUTDOOR")
    unit(m, (-1000, 2000))
    m.add_arc((0, 0), 1000, 0, 90, dxfattribs={"layer": "PIPE"})
    m.add_spline([(0, 1000), (-500, 1500), (-1000, 2000)], dxfattribs={"layer": "PIPE"})
    m.add_line((math.nan, 0), (0, 0), dxfattribs={"layer": "PIPE"})
    g = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert g["segments"][0]["lengthM"] == pytest.approx(math.pi / 2 + math.sqrt(2), abs=0.001)
    assert len(g["pipes"][0]["points"]) > 2


def test_orphan_limit_prefers_largest_component():
    doc = blank()
    for i in range(51):
        for j in range(4 if i == 50 else 3):
            line(doc.modelspace(), (j * 100, i * 100), ((j + 1) * 100, i * 100))
    out = cg.build(doc, ROLES, {"topologyHints": None})
    assert len(out["systems"]) == 50
    assert len(out["systems"][0]["graph"]["pipes"]) == 4
    assert out["systems"][-1]["key"] == "PIPE-50"


def test_repeated_three_port_symbol_collapses_only_its_geometry():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (3000, 0))
    unit(m, (3000, 1000))
    b = doc.blocks.new("fitting")
    pts = [(0, -30), (300, -30), (300, 150), (0, 150), (0, -30)]
    for a, c in zip(pts, pts[1:]):
        b.add_line(a, c)
    m.add_blockref(b.name, (1000, 0), dxfattribs={"layer": "PIPE"})
    line(m, (0, 0), (1000, 0))
    line(m, (1300, 0), (3000, 0))
    line(m, (1300, 100), (3000, 1000))
    graph = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert graph["root"]["type"] == "BRANCH"
    assert len(graph["segments"]) == len(graph["pipes"]) == 3


def test_mark_distance_limit_applies_before_rule_b_tie():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR", MARK_HANDLE="a0")
    unit(m, (0, 1), "OUTDOOR")
    mark(m, (5999.998, 0), "가", OUTDOOR_HANDLE="9F")
    mark(m, (6000.002, 0), "나")
    found = cg._unit_marks(cg._Reader(doc, ROLES), 0.001)
    assert {i: attrs["INAME"] for i, attrs in found.items()} == {0: "가"}


def test_conflicting_mark_stays_in_comparison():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR", MARK_HANDLE="10")
    unit(m, (3500, 0), "OUTDOOR", MARK_HANDLE="20")
    mark(m, (100, 0), "가", OUTDOOR_HANDLE="1F")
    mark(m, (1000, 0), "나", OUTDOOR_HANDLE="F")
    assert cg._unit_marks(cg._Reader(doc, ROLES), 0.001) == {}


def test_labels_at_equidistant_independent_pipes_stay_empty(monkeypatch):
    doc = blank()
    m = doc.modelspace()
    for y in (0, 1000):
        unit(m, (0, y), "OUTDOOR")
        unit(m, (5000, y))
        line(m, (0, y), (5000, y))
    label = Label("p", "", "TAG", "PIPE_TAG", 2500, 500, 40, "관경", "DIAMETER", liquid_mm=9.52)
    monkeypatch.setattr(cg.cad_text, "labels", lambda *_: [label])
    out = cg.build(doc, ROLES, {"pipingMode": "REUSE_PIPE"})
    assert out["stats"]["trees"] == 2
    for s in out["systems"]:
        diameter, = [i for i in s["items"] if i["targetKey"].endswith(":diameter")]
        assert diameter["status"] == "HELD" and diameter["original"]["liquidMm"] is None


def test_explicit_hint_overrides_conflicting_kind_and_rejects_tie():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0))
    unit(m, (400, 0))
    line(m, (0, 0), (400, 0))
    hints = {"units": [{"x": 0, "y": 0, "kind": "OUTDOOR", "model": "X.1"},
                       {"x": 200, "y": 0, "kind": "INDOOR"}]}
    out = cg.build(doc, ROLES, {"topologyHints": hints})
    g = out["systems"][0]["graph"]
    assert g["outdoor"]["model"] == "X.1" and g["root"]["type"] == "INDOOR"
    assert out["stats"]["unmatchedUnitHints"] == 1


def test_parallel_branched_routes_must_share_all_three_units():
    doc = blank()
    m = doc.modelspace()
    for xy, kind in (((0, 0), "OUTDOOR"), ((6000, 0), "INDOOR"), ((3000, 3000), "INDOOR")):
        unit(m, xy, kind)
    for dy in (-15, 15):
        line(m, (45, dy), (3000 + dy, dy))
        line(m, (3000 + dy, dy), (5955, dy))
        line(m, (3000 + dy, dy), (3000 + dy, 2955))
    graph = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert graph["root"]["type"] == "BRANCH"
    assert len(graph["pipes"]) == 6 and len(graph["segments"]) == 3
    assert all(s["lengthM"] == pytest.approx(2.955) for s in graph["segments"])


def test_bare_concave_fitting_and_break_symbol_are_not_measured_as_pipe():
    doc = blank()
    m = doc.modelspace()
    unit(m, (4000, 0))
    unit(m, (4000, 200))
    attrs = {"layer": "PIPE"}
    outline = [(2000, -50), (2500, -50), (2500, 50), (2300, 50),
               (2500, 150), (2500, 250), (2000, 50)]
    m.add_lwpolyline(outline, close=True, dxfattribs=attrs)
    line(m, (0, 0), (2000, 0))
    line(m, (2500, 0), (4000, 0))
    line(m, (2500, 200), (4000, 200))
    m.add_arc((0, 50), 50, 90, 270, dxfattribs=attrs)
    m.add_arc((0, -50), 50, 270, 90, dxfattribs=attrs)
    out = cg.build(doc, ROLES, {"topologyHints": {"units": [{"x": 0, "y": 0, "kind": "OUTDOOR"}]}})
    g = out["systems"][0]["graph"]
    assert [s["lengthM"] for s in g["segments"]] == [2, 1.5, 1.5]
    assert len(g["pipes"]) == 3


def test_convex_pipe_loop_with_three_taps_is_a_cycle():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (3000, 0))
    unit(m, (3000, 400))
    m.add_lwpolyline([(1000, -100), (2000, -100), (2000, 500), (1000, 500)],
                     close=True, dxfattribs={"layer": "PIPE"})
    line(m, (0, 0), (1000, 0))
    line(m, (2000, 0), (3000, 0))
    line(m, (2000, 400), (3000, 400))
    assert cg.build(doc, ROLES, {})["systems"][0]["graph"]["holdReason"] == "CYCLE"


def anonymize(doc, roles):
    """사용자 레이어와 블록을 테이블과 개체 참조에서 함께 바꾼다."""
    layers, mapped = {}, {}
    for i, layer in enumerate(list(doc.layers)):
        old = layer.dxf.name
        new = old if old.casefold() in ("0", "defpoints") else f"L000{i}"
        if new != old:
            layer.dxf.name = new
            doc.layers.replace(old, layer)
        layers[old.casefold()] = new
        role = roles.get(old, roles.get(cg.geo.display_name(old)))
        if role:
            mapped[new] = role
    blocks = {}
    for i, block in enumerate(list(doc.blocks)):
        if block.is_any_layout:
            continue
        old = block.name
        new = f"B000{i}"
        doc.blocks.rename_block(old, new)
        blocks[old.casefold()] = new
    for e in doc.entitydb.values():
        if e.dxf.hasattr("layer"):
            e.dxf.layer = layers.get(e.dxf.layer.casefold(), e.dxf.layer)
        if e.dxftype() == "INSERT":
            e.dxf.name = blocks.get(e.dxf.name.casefold(), e.dxf.name)
    return mapped


def test_one_hint_and_anonymous_leaf_reproduce_named_tree():
    doc = blank()
    roles = {**ROLES, "Outdoor": "UNIT_LABEL", "Indoor": "UNIT_LABEL"}
    for layer in ("Outdoor", "Indoor"):
        doc.layers.add(layer)
        doc.blocks.new(layer).add_point((0, 0))
    m = doc.modelspace()
    for layer, pos in (("Outdoor", (0, 0)), ("Indoor", (4000, 0)), ("Indoor", (2000, 2000))):
        m.add_blockref(layer, pos, dxfattribs={"layer": layer})
    line(m, (0, 0), (4000, 0))
    line(m, (2000, 0), (2000, 2000))
    before = cg.build(doc, roles, {})["systems"][0]["graph"]
    roles = anonymize(doc, roles)
    hints = {"units": [{"x": 0, "y": 0, "kind": "OUTDOOR"}]}
    after = cg.build(doc, roles, {"topologyHints": hints})["systems"][0]["graph"]
    assert (before["root"], before["segments"], before["terminals"]) == (after["root"], after["segments"], after["terminals"])
    assert [n["kind"] for n in after["nodes"] if n.get("kindInferred")] == ["INDOOR", "INDOOR"]
    assert sorted(t["kind"] for t in after["terminals"]) == ["INDOOR", "INDOOR", "OUTDOOR"]


@pytest.mark.parametrize("duplicate", [False, True])
def test_owner_riser_requires_one_component_and_one_end_on_both_sides(duplicate):
    doc = blank()
    m = doc.modelspace()
    root = unit(m, (0, 0), kind=None)
    xdata(root, objectId=17)
    line(m, (0, 0), (1000, 0))
    for y in ([3000, 6000] if duplicate else [3000]):
        leaf = unit(m, (0, y), kind=None)
        xdata(leaf, objectId=y, objectidOD=17)
        line(m, (0, y), (1000, y))
    out = cg.build(doc, ROLES, {"floorHeightM": 3})
    graph = out["systems"][0]["graph"]
    if duplicate:
        assert out["stats"]["trees"] == 0 and graph["holdReason"] == "DISCONNECTED"
    else:
        segment, = graph["segments"]
        assert (segment["lengthM"], segment["heightDiffM"], segment["lengthKind"]) == (None, None, "FIELD_INPUT")
        assert any(i.get("holdCode") == "CAD_UNREADABLE" for i in out["systems"][0]["items"])


def test_pit_endpoint_kind_hint_and_conflicting_indoor_owners():
    doc = blank()
    m = doc.modelspace()
    pit = m.add_blockref("UNITB", (0, 0), dxfattribs={"layer": "ID"})
    xdata(pit, PIT_ID=5, OD_ID=96)
    for x, y in ((4000, 0), (2000, 2000)):
        leaf = unit(m, (x, y), kind=None)
        xdata(leaf, objectidOD=17)
    line(m, (0, 0), (4000, 0))
    line(m, (2000, 0), (2000, 2000))
    initial = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert sorted(t["kind"] for t in initial["terminals"]) == ["INDOOR", "INDOOR", "OPEN"]
    hints = {"topologyHints": {"units": [{"x": 0, "y": 0, "kind": "OUTDOOR"}]}}
    assert cg.build(doc, ROLES, hints)["systems"][0]["graph"]["root"]["type"] == "BRANCH"
    xdata(leaf, objectidOD=18)
    assert cg.build(doc, ROLES, hints)["systems"][0]["graph"]["holdReason"] == "CONFLICT"


@pytest.mark.parametrize("second_contact, with_text, tree", [(False, True, True), (True, True, False), (False, False, False)])
def test_closed_frame_needs_enclosed_text_and_a_single_leader(second_contact, with_text, tree):
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    line(m, (0, 0), (4000, 0))
    line(m, (2000, 0), (2000, 500))
    corners = [(1900, 500), (2100, 500), (2100, 700), (1900, 700)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        line(m, a, b)
    if with_text:
        m.add_text("X", height=150, dxfattribs={"layer": "PIPE", "insert": (1950, 520)})
    if second_contact:
        line(m, (2100, 600), (2500, 600))
    g = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    if tree:
        assert g["segments"][0]["lengthM"] == 4 and len(g["pipes"]) == 1
    else:
        assert g["holdReason"] == "CYCLE"


@pytest.mark.parametrize("different_layer", [False, True])
def test_exact_overlap_preserves_handles_and_respects_pipe_layer(different_layer):
    doc = blank()
    m = doc.modelspace()
    roles = dict(ROLES, P2="REFRIGERANT_PIPE")
    doc.layers.add("P2")
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    long = m.add_line((0, 0), (4000, 0), dxfattribs={"layer": "PIPE"})
    short = m.add_line((3000, 0), (1500, 0), dxfattribs={"layer": "P2" if different_layer else "PIPE"})
    g = cg.build(doc, roles, {})["systems"][0]["graph"]
    if different_layer:
        assert g["holdReason"] == "CYCLE"
    else:
        seg, = g["segments"]
        assert seg["lengthM"] == 4 and set(seg["pipes"]) == {short.dxf.handle, long.dxf.handle}


def test_repeated_three_port_block_keeps_partial_instance_incomplete():
    doc = blank()
    m = doc.modelspace()
    b = doc.blocks.new("B")
    for y in range(8):
        b.add_line((-100, y*20), (100, y*20))
    p = [(-100, 0), (100, 0), (0, 140)]
    for j in range(3):
        x = j*5000
        m.add_blockref(b.name, (x, 0), dxfattribs={"layer": "PIPE"})
        for (dx, dy), (ox, oy) in list(zip(p, [(-1500, 0), (1500, 0), (0, 1500)]))[:3 if j<2 else 2]:
            line(m, (x+dx, dy), (x+ox, oy))
    reader = cg._Reader(doc, ROLES)
    graph = cg._Graph(reader, 1)
    degrees = sorted(len(graph.adj[v]) for v in graph.kind if graph.kind[v] == "BRANCH")
    assert degrees == [2, 3, 3] and len(reader.pipes) == 8


def test_filleted_triangle_requires_axial_external_connections():
    # 닫힌 삼각형 중앙에 선 두 개가 닿아도 윤곽 둘레가 배관 길이에 들어가면 안 된다.
    def pipe(i, a, b, bulge=0):
        return cg.Pipe(str(i), "", [(*a, bulge), (*b, 0)])
    outline = [pipe(0, (100, -50), (100, 50)), pipe(1, (100, 50), (90, 60), .4),
               pipe(2, (90, 60), (0, 0)), pipe(3, (0, 0), (90, -60)), pipe(4, (90, -60), (100, -50), .4)]
    external = [pipe(5, (-500, 0), (0, 0)), pipe(6, (100, 0), (600, 0)), pipe(7, (100, 0), (600, 300))]
    kept, nodes = cad_terminals.fittings(outline + external, 1)
    assert kept == external and len(nodes) == 1 and len(nodes[0][2]) == 3
    side = pipe(8, (45, 30), (45, 300))
    assert not cad_terminals.fittings(outline + external + [side], 1)[1]
    # 접속이 둘뿐이면 지나가는 기호지만 바로 옆에 끊긴 배관이 있으면 가지가 빠진 분기관이다
    two = cad_terminals.fittings(outline + external[:2], 1)[1]
    cut = cad_terminals.fittings(outline + external[:2] + [pipe(9, (102, 0), (600, 300))], 1)[1]
    assert (two[0][3], cut[0][3]) == ("PASS", None)
    # 같은 도면에서 삼각형을 분기에 쓰면 접속이 둘인 것도 가지가 빠진 분기관이다
    far = [pipe(20 + i, (x1 + 9000, y1), (x2 + 9000, y2), b) for i, ((x1, y1, b), (x2, y2, _)) in
           enumerate(p.points for p in outline + external[:2])]
    assert sorted((len(n[2]), n[3]) for n in cad_terminals.fittings(outline + external + far, 1)[1]) == [(2, None), (3, None)]


def test_text_pointer_block_ends_with_crosses_are_annotation():
    doc = blank()
    b = doc.blocks.new("B")
    for x, sign in ((0, 1), (3000, -1)):
        b.add_line((x-20, -20), (x+20, 20))
        b.add_line((x-20, 20), (x+20, -20))
        b.add_line((x, 0), (x+700*sign, 300))
    b.add_text("X", height=90, dxfattribs={"insert": (1300, 300)})
    m = doc.modelspace()
    m.add_blockref(b.name, (1000, 0), dxfattribs={"layer": "PIPE"})
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (1000, 0))
    line(m, (0, 0), (1000, 0))
    graph = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert len(graph["pipes"]) == 1 and graph["root"]["type"] == "INDOOR"


@pytest.mark.parametrize("blocker", ["two_ends", "mixed_owners", "missing_id"])
def test_ambiguous_affiliation_never_promotes_another_fragment(blocker):
    doc = blank()
    m = doc.modelspace()
    owner = 0 if blocker == "missing_id" else 19
    root = unit(m, (0, 0), "OUTDOOR")
    xdata(root, OBJECT_TYPE="OUTDOOR", objectId=owner)
    line(m, (0, 0), (1000, 0))
    if blocker == "two_ends":
        line(m, (0, 0), (0, -1000))
    leaf = unit(m, (0, 5000), "INDOOR")
    xdata(leaf, OBJECT_TYPE="INDOOR", objectidOD=owner)
    line(m, (0, 5000), (1000, 5000))
    if blocker == "mixed_owners":
        for x, other in ((0, 19), (2000, 20)):
            obj = unit(m, (x, 10000), kind=None)
            xdata(obj, objectidOD=other)
        line(m, (0, 10000), (2000, 10000))
    assert cg.build(doc, ROLES, {})["stats"]["trees"] == 0


def test_inferred_leaf_keeps_its_evidence_on_a_held_system():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    leaf = unit(m, (4000, 0), kind=None)
    line(m, (0, 0), (4000, 0))
    line(m, (2000, 0), (2000, 2000))
    graph = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert graph["holdReason"] == "DISCONNECTED"
    node, = [n for n in graph["nodes"] if n.get("kindInferred")]
    assert (node["handle"], node["kind"]) == (leaf.dxf.handle, "INDOOR")


def roof_drawing(*, owned=False, unknown=False, shared_port=False, stubs=True):
    doc = blank()
    m = doc.modelspace()
    body = doc.blocks.new("M")
    for p in ((0, 180), (0, -360)):
        body.add_point(p)
    root = m.add_blockref(body.name, (0, 0), dxfattribs={"layer": "OD"})
    if not unknown:
        xdata(root, OBJECT_TYPE="OUTDOOR", objectId=21)
    block = doc.blocks.new("C")
    block.add_lwpolyline([(-180, -220), (180, -220), (180, 220), (-180, 220)], close=True)
    if stubs:
        for y in (140, -80):
            block.add_line((-180, y), (-210, y))
        block.add_line((180, 70), (210, 70))
    fitting = m.add_blockref(block.name, (1500, 0), dxfattribs={"layer": "J"})
    x = 1290 if stubs else 1320
    start = (0, 180) if shared_port else (0, -360)
    paths = [[(0, 180), (600, 180), (600, 140), (x, 140)],
             [start, (0, -800), (780, -800), (780, -80), (x, -80)],
             [(1710 if stubs else 1680, 70), (4700, 70), (4700, 1300)]]
    pipes = [m.add_lwpolyline(pts, dxfattribs={"layer": "PIPE"}) for pts in paths]
    floor = (12000, 10000)
    line(m, floor, (15000, 10000))
    leaf = unit(m, (15000, 10000))
    if owned:
        xdata(leaf, OBJECT_TYPE="INDOOR", objectidOD=21)
    return doc, root, fitting, pipes, floor


@pytest.mark.parametrize("clicks", [[(1290, 140)], [(1290, -80)], [(0, 0)], [(4700, 1300)],
                                    [(1290, 140), (1290, -80)]])
def test_roof_clicks_use_one_common_outlet_and_keep_both_module_feeds(clicks):
    doc, root, fitting, pipes, floor = roof_drawing()
    hints = {"links": [{"from": floor, "to": p, "floors": 2} for p in clicks]}
    out = cg.build(doc, ROLES, {"topologyHints": hints, "floorHeightM": 3})
    graph = out["systems"][0]["graph"]
    assert out["stats"]["unmatchedLinkHints"] == 0 and graph["nodes"][0]["handle"] == root.dxf.handle
    segment, = graph["segments"]
    assert (segment["lengthM"], segment["heightDiffM"]) == (13.22, -6)
    assembly = segment["outdoorAssembly"]
    assert assembly["fitting"] == fitting.dxf.handle
    assert {p["handle"]: p["lengthM"] for p in assembly["feeds"]} == {pipes[0].dxf.handle: 1.33, pipes[1].dxf.handle: 2.45}
    assert assembly["outlet"] == {"handle": pipes[2].dxf.handle, "lengthM": 4.22}
    assert {p["handle"] for p in graph["pipes"]} == set(segment["pipes"]) and len(graph["pipes"]) == 4


def test_owned_module_riser_and_operator_classification_share_the_same_root():
    doc, root, _, pipes, _ = roof_drawing(owned=True)
    graph = cg.build(doc, ROLES, {})["systems"][0]["graph"]
    assert graph["nodes"][0]["handle"] == root.dxf.handle
    segment, = graph["segments"]
    assert segment["lengthM"] is None and segment["heightDiffM"] is None
    assert {p.dxf.handle for p in pipes} <= set(segment["pipes"])
    doc, root, _, _, floor = roof_drawing(unknown=True)
    hints = {"units": [{"kind": "OUTDOOR", "x": 0, "y": 0}], "links": [{"from": [0, 0], "to": floor}]}
    graph = cg.build(doc, ROLES, {"topologyHints": hints})["systems"][0]["graph"]
    assert graph["root"]["type"] == "INDOOR" and graph["nodes"][0]["handle"] == root.dxf.handle


@pytest.mark.parametrize("issue", ["same_socket", "no_stubs", "conflict", "extra_connection"])
def test_uncertain_roof_cycle_keeps_the_floor_and_roof_ends_open(issue):
    doc, root, _, pipes, floor = roof_drawing(owned=True, shared_port=issue == "same_socket", stubs=issue != "no_stubs")
    if issue == "conflict":
        doc.appids.new("LATS_NODELINK")
        pipes[0].set_xdata("LATS_NODELINK", [(1005, root.dxf.handle), (1005, root.dxf.handle)])
    if issue == "extra_connection":
        line(doc.modelspace(), (0, 180), (-1700, 150))
    out = cg.build(doc, ROLES, {})
    graph = out["systems"][0]["graph"]
    assert graph["holdReason"] == "CYCLE"
    open_points = {(t["x"], t["y"]) for t in graph["terminals"] if t["kind"] == "OPEN"}
    assert {floor, (4700, 1300)} <= open_points
    assert {p.dxf.handle for p in pipes} <= {p["handle"] for p in graph["pipes"]}
    hints = {"units": [{"kind": "OUTDOOR", "x": floor[0], "y": floor[1]}]}
    repaired = cg.build(doc, ROLES, {"topologyHints": hints})
    trees = [s["graph"] for s in repaired["systems"] if "root" in s["graph"]]
    assert len(trees) == 1 and trees[0]["root"]["type"] == "INDOOR"
    assert trees[0]["nodes"][0]["handle"] != root.dxf.handle


def test_conflicting_floors_on_two_module_ports_are_both_unmatched():
    doc, _, _, _, floor = roof_drawing()
    links = [{"from": floor, "to": (1290, y), "floors": h} for y, h in ((140, 2), (-80, 3))]
    out = cg.build(doc, ROLES, {"topologyHints": {"links": links}})
    assert out["stats"]["unmatchedLinkHints"] == 2 and out["stats"]["trees"] == 0


def test_box_index_finds_boxes_of_every_size():
    """칸을 많이 덮는 큰 상자도 작은 상자와 같은 규칙으로 찾는다"""
    index = geo.BoxIndex(1)
    for value, size in enumerate((0.5, 50, 5000, 5e6)):
        index.add((0, 0, size, size), value)
    assert index.near((0.2, 0.2), 0.1) == {0, 1, 2, 3}
    assert index.near((60, 0), 1) == {2, 3} and index.near((-2, 0), 1) == set()


def test_open_pipe_touching_a_mark_frame_is_not_a_unit():
    doc = blank()
    m = doc.modelspace()
    doc.blocks.get("MK").add_lwpolyline([(0, 0), (600, 0), (600, 300), (0, 300)], close=True)
    unit(m, (0, 0), "OUTDOOR")
    line(m, (0, 0), (3000, 0))
    mark(m, (3000, -150), "회의실1")
    s, = cg.build(doc, ROLES, {})["systems"]
    assert "root" not in s["graph"] and s["graph"]["holdReason"] == "DISCONNECTED"


@pytest.mark.parametrize("double, bad, tree", [(False, False, False), (True, False, True), (True, True, False)])
def test_parallel_pipes_at_a_branch_must_pair_on_every_side(double, bad, tree, monkeypatch):
    """실외기와 분기관 사이만 두 줄이면 고리다. 접은 쪽 길이를 못 재면 계통을 보류한다"""
    doc = blank()
    m = doc.modelspace()
    doc.blocks.new("JBIG").add_circle((0, 0), 60)
    m.add_blockref("JBIG", (3000, 0), dxfattribs={"layer": "J"})
    for at, kind in (((0, 0), "OUTDOOR"), ((6000, 0), "INDOOR"), ((3000, 3000), "INDOOR")):
        unit(m, at, kind)
    for y in (-20, 20):
        line(m, (50, y), (2940, y))
    for d in (-20, 20) if double else (0,):
        line(m, (3060, d), (5950, d))
        line(m, (3000 + d, 60), (3000 + d, 2950))
    if bad:
        split = cad_terminals.unique_strokes

        def damaged(pipes):
            pipes = split(pipes)
            for p in pipes:
                p.bad = p.points[0][:2] == (50, 20)
            return pipes
        monkeypatch.setattr(cad_terminals, "unique_strokes", damaged)
    s, = cg.build(doc, ROLES, {})["systems"]
    assert ("root" in s["graph"]) == tree
