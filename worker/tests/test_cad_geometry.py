"""모델 공간의 배관과 장비 근거로 계통을 만드는 회귀 시험이다."""
import json
import math
from types import SimpleNamespace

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
             "links": [{"from": [1000, 0], "to": [3500, 1000], "floors": -2},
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


@pytest.mark.parametrize("tip,connected", [((2100, 0), True), ((2600, 0), False)])
def test_bare_fitting_pipe_ends_inside_after_crossing_a_face(tip, connected):
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    unit(m, (4000, 200))
    outline = [(2000, -50), (2500, -50), (2500, 50), (2300, 50),
               (2500, 150), (2500, 250), (2000, 50)]
    m.add_lwpolyline(outline, close=True, dxfattribs={"layer": "PIPE"})
    line(m, (0, 0), tip)
    line(m, (2500, 0), (4000, 0))
    line(m, (2500, 200), (4000, 200))
    result = cg.build(doc, ROLES, {})
    assert bool(result["stats"]["trees"]) == connected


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


FLOOR_ENDS = ((4, 1000), (2, 5000))     # (층 번호, 이을 끝점 x). 실외기 쪽 끝이 4층 경계 안, 실내기 쪽 끝이 2층 경계 안


def lats_riser(top_hole=(0, 4, 2), bottom_hole=(0, 4, 2), boundaries=FLOOR_ENDS, far_hole=False, wrapped=False,
               arc=False, pit_x=None, tee=False, odd=None, repeat_pipe=False):
    """옥상 조각(실외기와 배관 하나)과 아래층 조각(배관 하나와 실내기)을 장비 참조로 잇는다.
    두 끝 배관의 연결 정보가 입상 구멍을 가리키고 이을 끝점 둘레에 LATS 층 경계(닫힌 폴리선)가 있다.
    boundaries 항목은 (층 번호, 중심 x) 또는 (층 번호, 중심 x, 닫힘 여부)다. wrapped면 구멍과 경계를 역할 없는 블록에 담아 옮겨 넣는다.
    arc면 경계 한 변이 원호다. pit_x면 위쪽 배관의 이을 끝(x=1000)을 그 x에 삽입한 피트의 접속점으로 받는다.
    tee면 위쪽 배관을 x=2000까지 늘리고(끝 구멍) 중간(x=1000)에 다른 두 블록의 배관을 닿게 해 분할점이 열린 끝으로 남긴다.
    odd는 (경계 순번, 종류)다. 종류는 arc(한 변이 원호), flat(일직선 위 세 점), records(층 레코드 둘),
    minsert(블록을 열 둘짜리 배열로 -5000에 삽입), twice(같은 블록을 -5000과 -8000에 삽입)다.
    repeat_pipe면 위쪽 배관을 블록에 담고 20000 떨어진 곳에 한 번 더 삽입한다. "nested"면 그 두 삽입을 바깥 블록에 담는다"""
    doc = blank()
    for app in ("LATS_NODELINK", "LATS_LINKER", "LATS_RISERHOLE", "LATS_BOUNDARY"):
        doc.appids.new(app)
    doc.blocks.new("HOLE")
    m = doc.modelspace()
    shift = 10000 if wrapped else 0
    holder = doc.blocks.new("WRAP") if wrapped else m
    holes = []
    for floors in (top_hole, bottom_hole):
        hole = holder.add_blockref("HOLE", (9000 - shift, 0), dxfattribs={"layer": "LATS_EQ_RISERHOLE"})
        if floors:
            hole.set_xdata("LATS_RISERHOLE", [(1002, "{"), *[(1070, v) for v in floors], (1002, "}")])
        holes.append(hole)
    for n, (floor, cx, *closed) in enumerate(boundaries):
        kind = odd[1] if odd and odd[0] == n else ""
        corners = ((-500, 0), (0, 0), (500, 0)) if kind == "flat" else ((-500, -500), (500, -500), (500, 500), (-500, 500))
        target = doc.blocks.new("BND") if kind in ("minsert", "twice") else holder
        ring = target.add_lwpolyline([(cx - shift + dx, dy, 0.1 if (arc or kind == "arc") and k == 0 else 0) for k, (dx, dy) in enumerate(corners)],
                                     format="xyb", close=closed[0] if closed else True, dxfattribs={"layer": "LATS_BOUND_FLOOR"})
        record = [(1070, 1), (1070, floor)] * (2 if kind == "records" else 1)
        ring.set_xdata("LATS_BOUNDARY", [(1002, "{"), *record, (1000, "RF" if floor == 4 else f"{floor}F"), (1002, "}")])
        if kind == "minsert":
            holder.add_blockref("BND", (-5000, 0), dxfattribs={"column_count": 2, "column_spacing": 5000})
        if kind == "twice":
            holder.add_blockref("BND", (-5000, 0))
            holder.add_blockref("BND", (-8000, 0))
    if wrapped:
        m.add_blockref("WRAP", (shift, 0))
    root = unit(m, (0, 0), "OUTDOOR")
    leaf = unit(m, (8000, 0), "INDOOR")
    # 이을 끝은 위쪽 배관의 끝, 아래쪽 배관의 시작이다. 연결 정보는 (시작 쪽, 끝 쪽) 순서다
    refs = [(root.dxf.handle, holes[0].dxf.handle), (holes[1].dxf.handle, leaf.dxf.handle)]
    if far_hole:
        refs[0] = refs[0][::-1]
    if pit_x is not None:
        pit = doc.blocks.new("PITP")
        pit.add_point((1000 - pit_x, 0))        # 삽입점에서 떨어진 접속점
        xdata(m.add_blockref("PITP", (pit_x, 0), dxfattribs={"layer": "PIT"}), PIT_ID=1)
    if tee:
        for k, y in enumerate((500, -500)):
            stub = doc.blocks.new(f"STUB{k}")
            stub.add_lwpolyline([(1000, y), (1000, 0)])
            m.add_blockref(stub.name, (0, 0), dxfattribs={"layer": "PIPE"})
    for k, ((a, b), ends) in enumerate(zip([((0, 0), (2000 if tee else 1000, 0)), ((5000, 0), (8000, 0))], refs)):
        wrap = doc.blocks.new("PIPEB") if repeat_pipe and k == 0 else m
        pipe = wrap.add_lwpolyline([(*a, 0), (*b, 0)], format="xyb", dxfattribs={"layer": "PIPE"})
        if wrap is not m:
            outer = doc.blocks.new("OUTERP") if repeat_pipe == "nested" else m
            outer.add_blockref("PIPEB", (0, 0))
            outer.add_blockref("PIPEB", (0, 20000))
            if outer is not m:
                m.add_blockref("OUTERP", (0, 0))
        pipe.set_xdata("LATS_NODELINK", [(1005, h) for h in ends])
    pipe.set_xdata("LATS_LINKER", [(1005, root.dxf.handle)])
    return doc


def riser_items(out):
    return {i["holdCode"] for i in out["systems"][0]["items"] if i["targetKey"].endswith(("seg-1:length", "seg-1:height"))}


@pytest.mark.parametrize("wrapped", [False, True])
def test_lats_riser_going_down_is_negative(wrapped):
    out = cg.build(lats_riser(wrapped=wrapped), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"], segment["lengthKind"]) == (2, -8.0, 12.0, "FIELD_INPUT")
    assert not [i for i in out["systems"][0]["items"] if "seg-" in i["targetKey"] and i.get("holdCode")]


@pytest.mark.parametrize("wrapped", [False, True])
def test_lats_riser_going_up_is_positive(wrapped):
    out = cg.build(lats_riser(boundaries=((2, 1000), (4, 5000)), wrapped=wrapped), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (2, 8.0, 12.0)
    assert out["systems"][0]["graph"]["root"]["height_diff_m"] == 8.0


@pytest.mark.parametrize("kwargs", [
    {"boundaries": ()},
    {"boundaries": ((4, 1000), (3, 1000), (2, 5000))},          # 한 끝점이 두 층 경계 안
    {"boundaries": ((4, 1000), (4, 5000))},                     # 두 끝이 같은 층
    {"boundaries": ((4, 1000), (3, 5000))},                     # 구멍 값 [4, 2]와 맞지 않음
    {"boundaries": ((4, 1000, False), (2, 5000))},              # 닫히지 않은 경계
    {"boundaries": ((4, 1000),)},                               # 한쪽 끝만 경계 안
    {"far_hole": True},                                         # 구멍이 이을 끝이 아닌 반대편 끝에 있음
    {"top_hole": (0, 4, 3)},                                    # 두 구멍 값이 다름
    {"arc": True},                                              # 원호 구간이 있는 경계는 쓰지 않음
    {"tee": True},                                              # 분할점의 열린 끝에는 원래 끝의 구멍을 물려주지 않음
    {"pit_x": 2000, "boundaries": ((4, 2000), (2, 5000))},      # 접속점은 경계 밖이고 피트 삽입점만 경계 안
])
def test_lats_riser_direction_failures_hold_with_no_riser_floors(kwargs):
    out = cg.build(lats_riser(**kwargs), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (None, None, None)
    assert riser_items(out) == {"CAD_NO_RISER_FLOORS"}


# 경계 하나라도 믿을 수 없으면 층 판정 전체를 보류한다. 믿을 수 있는 경계만 보면 층이 하나로 굳는 도면이다
@pytest.mark.parametrize("boundaries, odd", [
    (((4, 1000), (3, 1000), (2, 5000)), (1, "arc")),            # 원호 경계를 버려 4층으로 굳히지 않음
    (((4, 1000), (3, 1000), (2, 5000)), (1, "minsert")),       # 배열의 둘째 사본이 4층 경계와 겹침
    (((4, 1000), (3, 1000), (2, 5000)), (1, "twice")),          # 같은 경계 블록이 두 번 놓임
    (((4, 1000), (2, 5000)), (0, "flat")),                      # 넓이 0인 경계
    (((4, 1000), (2, 5000)), (0, "records")),                   # 한 경계에 층 레코드 둘
])
def test_lats_riser_one_unusable_boundary_holds_every_floor(boundaries, odd):
    out = cg.build(lats_riser(boundaries=boundaries, odd=odd), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (None, None, None)
    assert riser_items(out) == {"CAD_NO_RISER_FLOORS"}


def test_lats_riser_same_pipe_block_inserted_twice_keeps_the_first_riser():
    out = cg.build(lats_riser(repeat_pipe=True), ROLES, {"floorHeightM": 4.0})
    segment, = [s for s in out["systems"][0]["graph"]["segments"] if s["riserFloors"] is not None]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (2, -8.0, 12.0)


def test_lats_riser_same_pipe_block_inserted_twice_inside_an_outer_block_keeps_the_first_riser():
    out = cg.build(lats_riser(repeat_pipe="nested"), ROLES, {"floorHeightM": 4.0})
    segment, = [s for s in out["systems"][0]["graph"]["segments"] if s["riserFloors"] is not None]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (2, -8.0, 12.0)


@pytest.mark.parametrize("origin, length", [((19472123.456, -20868789.123), 1000), ((2e8, 5e8), 50000)])
def test_collinear_floor_boundary_at_large_coordinates_is_unusable(origin, length):
    doc = blank()
    if "LATS_BOUNDARY" not in doc.appids:
        doc.appids.new("LATS_BOUNDARY")
    c, s_ = math.cos(0.6), math.sin(0.6)
    ring = doc.modelspace().add_lwpolyline([(origin[0] + t * c, origin[1] + t * s_) for t in (0, length / 2, length)],
                                           close=True, dxfattribs={"layer": "LATS_BOUND_FLOOR"})
    ring.set_xdata("LATS_BOUNDARY", [(1002, "{"), (1070, 1), (1070, 2), (1002, "}")])
    reader = cg._Reader(doc, ROLES)
    assert reader.floor_unusable and not reader.floor_bounds


@pytest.mark.parametrize("floor", [0, -1])
def test_lats_riser_floor_numbers_at_or_below_zero_hold(floor):
    # 경계에 0 이하 층 번호가 하나라도 있으면 층 판정 전체를 보류한다
    out = cg.build(lats_riser(boundaries=((4, 1000), (2, 5000), (floor, 20000))), ROLES, {"floorHeightM": 4.0})
    assert riser_items(out) == {"CAD_NO_RISER_FLOORS"}
    # 구멍의 아래층이 0 이하면 구멍을 쓰지 않는다
    doc = lats_riser((0, 4, floor), (0, 4, floor), ((4, 1000), (floor, 5000)))
    assert cg._Reader(doc, ROLES).riser_floors == {}
    out = cg.build(doc, ROLES, {"floorHeightM": 4.0})
    assert riser_items(out) == {"CAD_NO_RISER_FLOORS"}


def test_broken_insert_does_not_stop_reading_and_holds_floors(monkeypatch):
    # INSERT 처리와 경계 검사가 모두 실패해도 분석은 이어지고 층 판정은 보류한다
    doc = lats_riser((0, 4, 2), (0, 4, 2), ((4, 1000), (2, 5000)))
    boundary_in_block(doc, doc.modelspace(), "BROKEN")
    real = cg._Reader._entity

    def entity(self, e, *a):
        if e.dxftype() == "INSERT" and e.dxf.name == "BROKEN":
            raise ValueError("broken")
        return real(self, e, *a)

    monkeypatch.setattr(cg._Reader, "_entity", entity)
    monkeypatch.setattr(cg._Reader, "_lost_boundary", lambda self, e: (_ for _ in ()).throw(ValueError("broken")))
    reader = cg._Reader(doc, ROLES)
    assert reader.floor_unusable and reader.skipped >= 1


def boundary_in_block(doc, host, name, insert_layer="0", **insert):
    """LATS_BOUNDARY 층 경계 하나를 담은 블록 name을 host에 삽입한다"""
    if "LATS_BOUNDARY" not in doc.appids:
        doc.appids.new("LATS_BOUNDARY")
    ring = doc.blocks.new(name).add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    ring.set_xdata("LATS_BOUNDARY", [(1002, "{"), (1070, 1), (1070, 2), (1002, "}")])
    return host.add_blockref(name, (0, 0), dxfattribs={"layer": insert_layer, **insert})


def test_floor_boundary_beyond_the_nesting_limit_is_unusable():
    doc = blank()
    chain = [doc.blocks.new(f"N{k}") for k in range(cg.MAX_NEST)]
    for upper, lower in zip(chain, chain[1:]):
        upper.add_blockref(lower.name, (0, 0))
    boundary_in_block(doc, chain[-1], "LEAF")       # 깊이 한도에서 건너뛰는 삽입 안의 경계
    doc.modelspace().add_blockref("N0", (0, 0))
    assert cg._Reader(doc, ROLES).floor_unusable


def test_floor_boundary_inside_a_block_skipped_as_a_node_is_unusable():
    doc = blank()
    boundary_in_block(doc, doc.modelspace(), "LEAF", insert_layer="ID")
    assert cg._Reader(doc, ROLES).floor_unusable


@pytest.mark.parametrize("rows, columns, unusable", [(0, 2, True), (2, 0, True), (1, 1, False)])
def test_floor_boundary_in_an_array_block_is_unusable(rows, columns, unusable):
    doc = blank()
    ref = boundary_in_block(doc, doc.modelspace(), "LEAF")
    ref.dxf.__dict__.update(row_count=rows, column_count=columns)      # ezdxf의 값 검사는 0을 1로 바꾼다. 파일에서 읽은 0을 흉내 낸다
    reader = cg._Reader(doc, ROLES)
    assert reader.floor_unusable is unusable
    assert len(reader.floor_bounds) == (not unusable)


def test_lats_riser_floor_uses_the_pipe_end_not_the_pit_insert_point():
    out = cg.build(lats_riser(pit_x=2000), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"]) == (2, -8.0)
    transition, = segment["floorTransitions"]
    assert transition["from"]["floor"] == "옥상"
    assert transition["from"]["point"] == [1000, 0]
    assert transition["to"]["floor"] == "2층"
    assert transition["through"] == []


def test_floor_view_keeps_actual_upward_direction_without_guessing_middle_floor():
    out = cg.build(lats_riser(boundaries=((2, 1000), (4, 5000), (3, 10000))), ROLES, {"floorHeightM": 4.0})
    graph = out["systems"][0]["graph"]
    assert [r["floor"] for r in graph["floorRegions"]] == ["2층", "3층", "옥상"]
    transition, = graph["segments"][0]["floorTransitions"]
    assert (transition["from"]["floor"], transition["to"]["floor"]) == ("2층", "옥상")
    assert transition["through"] == []
    assert len(graph["segments"][0]["floorLines"]) == 2


def test_unnamed_overlapping_boundary_does_not_certify_a_floor():
    doc = lats_riser(boundaries=((4, 1000), (3, 1000), (2, 5000)))
    ring = [e for e in doc.modelspace().query("LWPOLYLINE") if e.has_xdata("LATS_BOUNDARY")][1]
    ring.set_xdata("LATS_BOUNDARY", [(1070, 1), (1070, 3)])
    graph = cg.build(doc, ROLES, {"floorHeightM": 4.0})["systems"][0]["graph"]
    assert any(r["purpose"] == "UNKNOWN" for r in graph["floorRegions"])
    transition, = graph["segments"][0]["floorTransitions"]
    assert transition["from"]["floor"] is None
    assert transition["to"]["floor"] == "2층"


def test_actual_intermediate_pits_require_matching_span():
    from types import SimpleNamespace
    from worker import cad_floor_view as fv

    rings = [{"id": f"floor-{i}", "floor": f"{i}층", "level": i, "purpose": "FLOOR",
              "outline": [(i*10-2,-2),(i*10+2,-2),(i*10+2,2),(i*10-2,2),(i*10-2,-2)]} for i in range(1,5)]
    g = SimpleNamespace(display_regions=rings, at={"a":(10,0),"b":(40,0)}, edges=[("a","b",("riser",3))],
                        riser_waypoints={0:[(30,0),(20,0)]}, other=lambda _,v: "b" if v=="a" else "a")
    forward, = fv.segment_metadata(g,"a",[0])["floorTransitions"]
    backward, = fv.segment_metadata(g,"b",[0])["floorTransitions"]
    assert [p["floor"] for p in forward["through"]] == ["2층","3층"]
    assert [p["floor"] for p in backward["through"]] == ["3층","2층"]
    g.edges[0] = ("a","b",("riser",2))
    assert fv.segment_metadata(g,"a",[0])["floorTransitions"][0]["through"] == []


def test_floor_display_keeps_explicit_zero_level():
    from types import SimpleNamespace
    from worker import cad_floor_view as fv

    box = (0,0,100,100)
    reader = SimpleNamespace(floor_unusable=False, floor_bounds=[])
    region, = fv.regions(reader,{box:("기계실", "INSTALLATION")},{box:0})
    assert region["level"] == 0


def test_lats_riser_holes_with_other_floors_hold():
    out = cg.build(lats_riser((0, 4, 1), (0, 4, 1)), ROLES, {"floorHeightM": 4.0})
    assert riser_items(out) == {"CAD_NO_RISER_FLOORS"}


@pytest.mark.parametrize("top, bottom", [((0, 4, 2), (0, 4, 3)), ((0, 4, 2), None), (None, (0, 4, 2)), ((0, 2, 4), (0, 2, 4)), ((4, 2), (4, 2))])
def test_lats_riser_holes_that_disagree_or_are_missing_stay_held(top, bottom):
    out = cg.build(lats_riser(top, bottom), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (None, None, None)
    assert riser_items(out) == {"CAD_NO_RISER_FLOORS"}


def test_lats_riser_floors_without_floor_height_need_floor_height():
    out = cg.build(lats_riser(), ROLES, {})
    segment, = out["systems"][0]["graph"]["segments"]
    assert segment["riserFloors"] == 2
    assert riser_items(out) == {"NEEDS_FLOOR_HEIGHT"}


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


@pytest.mark.parametrize("link, expected_h", [
    ({"from": [1000, 0], "to": [3500, 1000], "floors": -2}, -6.0),
    ({"from": [3500, 1000], "to": [1000, 0], "floors": 2}, -6.0),
    ({"from": [1000, 0], "to": [3500, 1000], "floors": 2}, 6.0),
    ({"from": [3500, 1000], "to": [1000, 0], "floors": -2}, 6.0),
])
def test_manual_link_floors_direction_is_order_independent(link, expected_h):
    """수동 배관 잇기의 floors = 층(to) - 층(from)은 선택 순서와 무관하게 같은 고저차와 길이를 낸다"""
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    line(m, (0, 0), (1000, 0))
    line(m, (3500, 1000), (3500, 4000))
    unit(m, (3500, 4000))
    out = cg.build(doc, ROLES, {"topologyHints": {"links": [link]}, "floorHeightM": 3})
    seg, = out["systems"][0]["graph"]["segments"]
    assert out["stats"]["unmatchedLinkHints"] == 0
    assert (seg["lengthM"], seg["heightDiffM"]) == (10.0, expected_h)


def test_duplicate_and_conflicting_directed_links():
    """반대 방향과 반대 부호는 같은 지정으로 합치고, 반대 방향과 같은 부호는 모순으로 미매칭 처리한다"""
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    line(m, (0, 0), (1000, 0))
    line(m, (3500, 1000), (3500, 4000))
    unit(m, (3500, 4000))
    same = [{"from": [1000, 0], "to": [3500, 1000], "floors": -2},
            {"from": [3500, 1000], "to": [1000, 0], "floors": 2}]
    out = cg.build(doc, ROLES, {"topologyHints": {"links": same}, "floorHeightM": 3})
    assert out["stats"]["unmatchedLinkHints"] == 0
    assert out["systems"][0]["graph"]["segments"][0]["heightDiffM"] == -6.0
    conflict = [{"from": [1000, 0], "to": [3500, 1000], "floors": 2},
                {"from": [3500, 1000], "to": [1000, 0], "floors": 2}]
    bad = cg.build(doc, ROLES, {"topologyHints": {"links": conflict}, "floorHeightM": 3})
    assert bad["stats"]["unmatchedLinkHints"] == 2 and bad["stats"]["trees"] == 0


@pytest.mark.parametrize("insunits, manual_unit, mm_per_unit", [
    (0, None, 1.0),
    (4, None, 1.0),
    (5, None, 10.0),
    (6, None, 1000.0),
    (1, None, 25.4),
    (4, "M", 1000.0),
    (6, "MM", 1.0),
])
def test_topology_hints_convert_mm_to_effective_drawing_unit(insunits, manual_unit, mm_per_unit):
    """GET /topology가 주는 mm 좌표를 유효 도면 단위로 환산해 장비 지정과 배관 잇기가 맞는다"""
    doc = blank()
    doc.header["$INSUNITS"] = insunits
    u = lambda mm: mm / mm_per_unit
    doc.blocks.get("UNITB").delete_all_entities()
    doc.blocks.get("UNITB").add_circle((0, 0), u(50))
    m = doc.modelspace()
    odu = unit(m, (u(0), u(0)), kind=None)
    line(m, (u(0), u(0)), (u(1000), u(0)))
    line(m, (u(4000), u(1000)), (u(4000), u(4000)))
    idu = unit(m, (u(4000), u(4000)), kind=None)
    hints = {
        "units": [{"x": 0.0, "y": 0.0, "kind": "OUTDOOR"}, {"x": 4000.0, "y": 4000.0, "kind": "INDOOR"}],
        "links": [{"from": [4000.0, 1000.0], "to": [1000.0, 0.0], "floors": 2}],
    }
    inp = {"topologyHints": hints, "floorHeightM": 3.0}
    if manual_unit:
        inp["unit"] = manual_unit
    out = cg.build(doc, ROLES, inp)
    assert (out["stats"]["unmatchedUnitHints"], out["stats"]["unmatchedLinkHints"]) == (0, 0)
    assert out["stats"]["trees"] == 1
    g = out["systems"][0]["graph"]
    assert g["nodes"][0]["handle"] == odu.dxf.handle and g["nodes"][1]["handle"] == idu.dxf.handle
    assert (g["segments"][0]["lengthM"], g["segments"][0]["heightDiffM"]) == (10.0, -6.0)


def test_close_outdoor_units_keep_exact_mm_precision():
    """0.03 mm 간격의 두 실외기에서 두 번째 실외기 좌표를 보내면 두 번째 실외기가 연결된다"""
    doc = blank()
    doc.header["$INSUNITS"] = 6
    doc.blocks.get("UNITB").delete_all_entities()
    doc.blocks.get("UNITB").add_circle((0, 0), 0.000005)
    m = doc.modelspace()
    first = unit(m, (1.00001, 0), "OUTDOOR")
    second = unit(m, (1.00004, 0), "OUTDOOR")
    line(m, (5.0, 0), (8.0, 0))
    unit(m, (8.0, 0), "INDOOR")
    out = cg.build(doc, ROLES, {
        "topologyHints": {"links": [{"from": [5000.0, 0.0], "to": [1000.04, 0.0], "floors": 0}]},
    })
    assert out["stats"]["unmatchedLinkHints"] == 0
    traced = [s["graph"] for s in out["systems"] if "root" in s["graph"]]
    assert len(traced) == 1
    assert traced[0]["nodes"][0]["handle"] == second.dxf.handle
    assert traced[0]["nodes"][0]["handle"] != first.dxf.handle


def test_branch_end_is_not_open_and_link_never_hijacks_existing_indoor_unit():
    """배관 한 가닥만 닿은 분기관은 OPEN으로 내려주지 않고, 근처 완성 계통의 실내기에 잘못 연결하지 않는다"""
    doc = blank()
    m = doc.modelspace()
    # 완성 계통 1: 실외기(0, 0) -- 실내기(3000, 0)
    unit(m, (0, 0), "OUTDOOR")
    line(m, (0, 0), (3000, 0))
    unit(m, (3000, 0), "INDOOR")
    # 분기관(3300, 0)에 배관 1가닥만 닿은 보류 조각(실내기에서 300 mm 거리)
    m.add_blockref("JB", (3300, 0), dxfattribs={"layer": "J"})
    line(m, (3300, 0), (3300, 3000))
    unit(m, (3300, 3000), "INDOOR")
    # 열린 끝이 있는 별도 조각
    line(m, (8000, 0), (8000, 3000))
    unit(m, (8000, 3000), "INDOOR")

    before = cg.build(doc, ROLES, {})
    branch_frag = next(s["graph"] for s in before["systems"] if s["graph"].get("holdReason") == "NO_OUTDOOR"
                       and any(t["x"] == 3300 and t["y"] == 3000 for t in s["graph"]["terminals"]))
    assert all(not (t["kind"] == "OPEN" and t["x"] == 3300 and t["y"] == 0) for t in branch_frag["terminals"])

    # 분기관 위치(3300, 0)로 링크를 보내도 300 mm 옆 완성 계통 실내기(3000, 0)에 연결되지 않는다
    after = cg.build(doc, ROLES, {"topologyHints": {"links": [{"from": [8000, 0], "to": [3300, 0], "floors": 0}]}})
    assert after["stats"]["unmatchedLinkHints"] == 1
    assert after["stats"]["trees"] == 1


def test_conflicting_unit_hints_preserve_existing_outdoor_kind():
    """같은 실외기에 상반된 종류를 지정해도 미매칭만 세고 기존 완성 계통을 깨뜨리지 않는다"""
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    line(m, (0, 0), (3000, 0))
    unit(m, (3000, 0), "INDOOR")
    hints = {"units": [{"x": 0, "y": 0, "kind": "OUTDOOR"}, {"x": 0, "y": 0, "kind": "INDOOR"}]}
    out = cg.build(doc, ROLES, {"topologyHints": hints})
    assert out["stats"]["unmatchedUnitHints"] == 2
    assert out["stats"]["trees"] == 1
    assert "holdReason" not in out["systems"][0]["graph"]


def test_isolated_outdoor_identified_by_layer_name_appears_and_links():
    """확장 데이터나 표기가 없어도 ODU 레이어명으로 식별된 고립 실외기가 조회에 나오고 연결된다"""
    doc = blank()
    doc.layers.add("ODU")
    roles = {**ROLES, "ODU": "UNIT_LABEL"}
    m = doc.modelspace()
    m.add_blockref("UNITB", (0, 0), dxfattribs={"layer": "ODU"})
    line(m, (4000, 0), (7000, 0))
    unit(m, (7000, 0), "INDOOR")
    before = cg.build(doc, roles, {})
    assert before["stats"]["outdoorUnits"] == 1
    assert any(s["graph"]["candidates"] and s["graph"]["candidates"][0]["kind"] == "OUTDOOR" for s in before["systems"])
    after = cg.build(doc, roles, {"topologyHints": {"links": [{"from": [4000, 0], "to": [0, 0], "floors": 0}]}})
    assert after["stats"]["unmatchedLinkHints"] == 0 and after["stats"]["trees"] == 1


def test_link_hints_match_pit_open_terminal_far_from_insertion():
    doc = blank()
    m = doc.modelspace()
    pit_blk = doc.blocks.new("PIT_WIDE")
    pit_blk.add_lwpolyline([(-600, -100), (600, -100), (600, 100), (-600, 100)], close=True)
    pit = m.add_blockref("PIT_WIDE", (0, 0), dxfattribs={"layer": "BRANCH"})
    xdata(pit, PIT_ID="P1")
    line(m, (600, 0), (3600, 0))
    unit(m, (3600, 0), "INDOOR")
    unit(m, (10000, 0), "OUTDOOR")
    line(m, (10000, 0), (8000, 0))

    before = cg.build(doc, ROLES, {})
    opens = [t for s in before["systems"] for t in s["graph"]["terminals"] if t["kind"] == "OPEN"]
    pit_open = next(t for t in opens if abs(t["x"] - 600) < 1)
    odu_open = next(t for t in opens if abs(t["x"] - 8000) < 1)

    after = cg.build(doc, ROLES, {
        "topologyHints": {"links": [{"from": [odu_open["x"], odu_open["y"]], "to": [pit_open["x"], pit_open["y"]], "floors": 2}]},
        "floorHeightM": 3,
    })
    assert after["stats"]["unmatchedLinkHints"] == 0
    assert after["stats"]["trees"] == 1
    seg = after["systems"][0]["graph"]["segments"][0]
    assert seg["lengthM"] == 11
    assert seg["heightDiffM"] == 6


def test_unit_hints_match_exact_candidate_inside_overlapping_unit_boxes():
    doc = blank()
    m = doc.modelspace()
    # UNITB 외곽 반지름은 50mm이므로 (0, 0)과 (30, 0)의 상자가 서로 겹친다
    unit(m, (0, 0), kind=None)
    unit(m, (30, 0), kind=None)
    line(m, (0, 0), (0, 2000))
    unit(m, (0, 2000), "INDOOR")
    line(m, (30, 0), (30, -2000))
    unit(m, (30, -2000), "INDOOR")

    before = cg.build(doc, ROLES, {})
    cands = [c for s in before["systems"] for c in s["graph"]["candidates"] if c["kind"] == "UNIT"]
    second = next(c for c in cands if abs(c["x"] - 30) < 1 and abs(c["y"]) < 1)

    after = cg.build(doc, ROLES, {
        "topologyHints": {"units": [{"x": second["x"], "y": second["y"], "kind": "OUTDOOR"}]},
    })
    assert after["stats"]["unmatchedUnitHints"] == 0
    assert after["stats"]["trees"] == 1
    out_kinds = {(round(c["x"]), round(c["y"])): c["kind"]
                 for s in after["systems"] for c in s["graph"]["candidates"]}
    assert out_kinds[(30, 0)] == "OUTDOOR"
    assert out_kinds[(0, 0)] == "UNIT"

    # 겹치는 상자 안의 애매한 중간 좌표는 여전히 미매칭으로 거부한다
    ambiguous = cg.build(doc, ROLES, {
        "topologyHints": {"units": [{"x": 15, "y": 0, "kind": "OUTDOOR"}]},
    })
    assert ambiguous["stats"]["unmatchedUnitHints"] == 1
    assert ambiguous["stats"]["trees"] == 0

def lats_xdata(doc, layer, app, tags):
    """모델 공간에서 layer에 놓인 모든 삽입에 확장 데이터를 붙인다"""
    doc.appids.add(app)
    for ref in doc.modelspace().query(f'INSERT[layer=="{layer}"]'):
        ref.set_xdata(app, tags)


def verloc(kind, elevation, height=None):
    """elevation은 실외기 기준 높이, height는 바닥 위 설치 높이다. 설치 높이를 주지 않으면 실외기 0.0, 분기관 3.2, 실내기 2.7을 쓴다"""
    height = {6: 0.0, 5: 3.2, 3: 2.7}.get(kind, 2.7) if height is None else height
    return [(1002, "{"), (1070, 4), (1070, kind), (1040, height), (1040, elevation), (1040, 0.0), (1002, "}")]


def lats_heights(doc, outdoor=0.0, indoor=-4.3):
    lats_xdata(doc, "OD", "LATS_VERLOC", verloc(6, outdoor))
    lats_xdata(doc, "ID", "LATS_VERLOC", verloc(3, indoor))
    return doc


def model_data(*strings):
    return [(1002, "{"), (1070, 4011100), (1000, strings[0]), (1070, 0), *[(1000, s) for s in strings[1:]], (1002, "}")]


@pytest.mark.parametrize("strings, model", [(("RPUW181X9H", "RPUW181X9H"), "RPUW181X9H"),
                                            (("RP-W321X9H", "RPUW181X9H,RPUW14EX9H"), "RP-W321X9H")])
def test_lats_model_is_the_first_text_the_program_picked(strings, model):
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    line(m, (0, 0), (4000, 0))
    lats_xdata(doc, "OD", "LATS_MODELDATA", model_data(*strings))
    out = cg.build(doc, ROLES, {})["systems"][0]
    assert out["graph"]["outdoor"]["model"] == model
    assert out["items"][0]["holdCode"] is None


def test_blank_first_lats_model_text_sets_no_model():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    line(m, (0, 0), (4000, 0))
    lats_xdata(doc, "OD", "LATS_MODELDATA", model_data("   ", "RPUW181X9H,RPUW14EX9H"))
    assert cg.build(doc, ROLES, {})["systems"][0]["graph"]["outdoor"]["model"] is None


def lats_tree(*, branch=3.2, indoors=(2.7, 0.5), outdoor=0.0, kinds=(3, 3), installs=(3.2, 2.7, 0.5)):
    """실외기 - 분기관 - 실내기 둘. 분기관 끝점 셋은 (0, 0)이 몸통, (-100, 100)과 (100, 100)이 가지다.
    모두 같은 층이라 기본값은 높이와 설치 높이가 같다(installs는 분기관과 실내기 둘의 설치 높이)"""
    doc = blank()
    doc.appids.add("LATS_VERLOC")
    m = doc.modelspace()
    od = unit(m, (0, 0), "OUTDOOR")
    joint = m.add_blockref("JB", (2000, 0), dxfattribs={"layer": "J"})
    a, b = unit(m, (4000, 100)), unit(m, (1900, 1500))
    line(m, (0, 0), (2000, 0))
    line(m, (2100, 100), (4000, 100))
    line(m, (1900, 100), (1900, 1500))
    for ref, kind, value, install in ((od, 6, outdoor, 0.0), (joint, 5, branch, installs[0]),
                                      (a, kinds[0], indoors[0], installs[1]), (b, kinds[1], indoors[1], installs[2])):
        if value is not None:
            ref.set_xdata("LATS_VERLOC", verloc(kind, value, install))
    return doc


def test_lats_heights_give_every_segment_its_height_difference():
    graph = cg.build(lats_tree(), ROLES, {})["systems"][0]["graph"]
    got = {s["to"]: (s["heightDiffM"], s["lengthM"], s["lengthKind"], s["riserFloors"]) for s in graph["segments"]}
    assert got == {"branch-1": (3.2, 5.2, "PLANAR", 0), "idu-1": (-2.7, 4.1, "PLANAR", 0), "idu-2": (-0.5, 2.4, "PLANAR", 0)}
    assert graph["root"]["height_diff_m"] == 3.2


@pytest.mark.parametrize("indoor, diff", [(2.7, -0.5), (3.0, -0.2), (2.0, -1.2), (0.0, -3.2)])
def test_installation_heights(indoor, diff):
    doc = lats_tree(branch=None, indoors=(None, None))
    inp = {"branchHeightM": 3.2, "indoorHeightM": indoor}
    segments = cg.build(doc, ROLES, inp)["systems"][0]["graph"]["segments"]
    assert (segments[0]["lengthM"], segments[0]["heightDiffM"]) == (5.2, 3.2)
    for segment, planar in zip(segments[1:], (1.4, 1.9)):
        assert (segment["lengthM"], segment["heightDiffM"]) == (round(planar + abs(diff), 3), diff)
        assert "installationHeightInput" in segment["estimated"]
    assert cg.build(lats_tree(), ROLES, inp) == cg.build(lats_tree(), ROLES, {})


def test_missing_installation_heights():
    doc = lats_tree(branch=None, indoors=(None, None))
    segments = cg.build(doc, ROLES, {})["systems"][0]["graph"]["segments"]
    assert all("installationHeightMissing" in s["estimated"] and s["heightDiffM"] == 0 for s in segments)


def lats_two_branches(second):
    """실외기 - 분기관 1 - (실내기, 분기관 2 - 실내기 둘). 모두 같은 층이라 높이와 설치 높이가 같고
    second는 분기관 2의 (높이, 설치 높이)다"""
    doc = blank()
    doc.appids.add("LATS_VERLOC")
    m = doc.modelspace()
    refs = [(unit(m, (0, 0), "OUTDOOR"), 6, 0.0, 0.0), (m.add_blockref("JB", (2000, 0), dxfattribs={"layer": "J"}), 5, 3.2, 3.2),
            (unit(m, (4000, 100)), 3, 2.7, 2.7), (m.add_blockref("JB", (1900, 1500), dxfattribs={"layer": "J"}), 5, *second),
            (unit(m, (3000, 1600)), 3, 2.7, 2.7), (unit(m, (1800, 3000)), 3, 2.7, 2.7)]
    for a, b in (((0, 0), (2000, 0)), ((2100, 100), (4000, 100)), ((1900, 100), (1900, 1500)),
                 ((2000, 1600), (3000, 1600)), ((1800, 1600), (1800, 3000))):
        line(m, a, b)
    for ref, kind, elevation, install in refs:
        ref.set_xdata("LATS_VERLOC", verloc(kind, elevation, install))
    return doc


def test_lats_height_of_a_branch_on_another_floor_holds_only_the_segments_without_a_riser_that_touch_it():
    # 분기관 2만 설치 3.2에 높이 0.0이라 층 기준이 -3.2로 다르다. 입상이 없는 같은 층 구간 셋이 보류된다
    out = cg.build(lats_two_branches((0.0, 3.2)), ROLES, {})
    segments = out["systems"][0]["graph"]["segments"]
    held = [s for s in segments if s.get("elevConflict")]
    assert len(held) == 3 and all("branch-2" in (s["from"], s["to"]) for s in held)
    assert [(s["lengthM"], s["heightDiffM"], s["lengthKind"]) for s in held] == [(None, None, "PLANAR")] * 3
    assert {s["to"]: (s["heightDiffM"], s["lengthM"]) for s in segments if not s.get("elevConflict")} == {"branch-1": (3.2, 5.2), "idu-1": (-0.5, 2.4)}
    codes = {i["targetKey"].split(":", 1)[1]: i["holdCode"] for i in out["systems"][0]["items"] if i["targetKey"].endswith((":length", ":height"))}
    assert {k for k, code in codes.items() if code == "CAD_CONFLICT"} == {f"{s['targetKey']}:{kind}" for s in held for kind in ("length", "height")}


def test_lats_height_difference_between_equipment_on_one_floor_with_different_install_heights_is_kept():
    # 분기관 설치 3.2와 실내기 설치 2.7이 모두 층 기준 0(높이가 설치 높이와 같다)이면 같은 층이다. 설치 높이 차 -0.5가 고저차로 남는다
    graph = cg.build(lats_tree(indoors=(2.7, 2.7), installs=(3.2, 2.7, 2.7)), ROLES, {})["systems"][0]["graph"]
    got = {s["to"]: (s["heightDiffM"], s["lengthM"], s.get("elevConflict")) for s in graph["segments"]}
    assert got == {"branch-1": (3.2, 5.2, None), "idu-1": (-0.5, 1.9, None), "idu-2": (-0.5, 2.4, None)}


@pytest.mark.parametrize("kwargs", [
    {"branch": None},                       # 분기관에 높이가 없음
    {"indoors": (-0.8, None)},              # 실내기 하나에 없음
    {"outdoor": 0.5},                       # 실외기 값이 0.0이 아님
    {"kinds": (3, 6)},                      # 실내기 자리에 실외기 종류
])
def test_lats_heights_missing_or_inconsistent_keep_the_old_measurement(kwargs):
    graph = cg.build(lats_tree(**kwargs), ROLES, {})["systems"][0]["graph"]
    assert [(s["heightDiffM"], s["lengthM"]) for s in graph["segments"]] == [(0.0, 2.0), (0.0, 1.4), (0.0, 1.9)]


@pytest.mark.parametrize("tags", [
    verloc(3, -4.3)[:-2] + [(1002, "}")],                       # 값이 하나 모자람
    [*verloc(3, -4.3)[:4], (1070, 7), *verloc(3, -4.3)[5:]],     # 둘째 값이 정수
    [(1002, "{"), (1070, 5), *verloc(3, -4.3)[2:]],             # 첫 정수가 4가 아님
    verloc(3, math.inf),
])
def test_lats_height_with_a_different_shape_is_not_used(tags):
    doc = lats_heights(lats_riser(boundaries=()))
    lats_xdata(doc, "ID", "LATS_VERLOC", tags)
    segment, = cg.build(doc, ROLES, {"floorHeightM": 4.0})["systems"][0]["graph"]["segments"]
    assert (segment["heightDiffM"], segment["lengthM"]) == (None, None)


def test_lats_heights_need_no_riser_floors_or_floor_height():
    out = cg.build(lats_heights(lats_riser(boundaries=())), ROLES, {})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"], segment["lengthKind"]) == (None, -4.3, 8.3, "FIELD_INPUT")
    assert "riserLength" not in segment["estimated"]
    assert not [i for i in out["systems"][0]["items"] if "seg-" in i["targetKey"] and i.get("holdCode")]


def test_lats_heights_replace_the_floor_height_estimate_when_the_direction_agrees():
    segment, = cg.build(lats_heights(lats_riser()), ROLES, {"floorHeightM": 4.0})["systems"][0]["graph"]["segments"]
    assert (segment["riserFloors"], segment["heightDiffM"], segment["lengthM"]) == (2, -4.3, 8.3)


def test_lats_height_against_the_riser_direction_is_held_as_a_conflict():
    out = cg.build(lats_heights(lats_riser(), indoor=4.3), ROLES, {"floorHeightM": 4.0})
    segment, = out["systems"][0]["graph"]["segments"]
    assert (segment["heightDiffM"], segment["lengthM"]) == (None, None)
    assert riser_items(out) == {"CAD_CONFLICT"}


def pipe_index(*mm):
    return [(1002, "{"), (1070, 1), (1070, 7), (1000, mm[0]), (1000, mm[1]), (1070, 2), (1002, "}")]


def lats_pipes(*indexes, tag=None):
    """실외기에서 실내기까지 한 구간. 배관이 indexes 개수만큼 이어진다(None이면 확장 데이터 없음)"""
    doc = blank()
    doc.appids.add("LATS_PIPEINDEX")
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (1000 * len(indexes), 0))
    for k, mm in enumerate(indexes):
        pipe = m.add_lwpolyline([(1000 * k, 0, 0), (1000 * k + 1000, 0, 0)], format="xyb", dxfattribs={"layer": "PIPE"})
        if mm:
            pipe.set_xdata("LATS_PIPEINDEX", pipe_index(*mm))
    return doc


def diameter(doc):
    segment, = cg.build(doc, ROLES, {})["systems"][0]["graph"]["segments"]
    return segment["liquidMm"], segment["gasMm"], segment["diameterConflict"]


def test_lats_pipe_index_fills_the_segment_diameter_when_every_pipe_agrees():
    assert diameter(lats_pipes(("9.52", "15.88"), ("9.52", "15.88"))) == (9.52, 15.88, False)


@pytest.mark.parametrize("indexes", [(("9.52", "15.88"), ("9.52", "19.05")),     # 배관끼리 값이 다름
                                     (("9.52", "15.88"), None),                   # 일부 배관에 없음
                                     (("abc", "15.88"),), (("28.58", "12.7"),)])    # 숫자가 아님, 가스관이 더 가늘음
def test_lats_pipe_index_that_disagrees_or_is_odd_is_not_used(indexes):
    assert diameter(lats_pipes(*indexes)) == (None, None, False)


def test_lats_pipe_index_does_not_override_a_different_legend_diameter(monkeypatch):
    labels = [Label("p", "", "TAG", "PIPE_TAG", 500, 50, 40, "관경", "DIAMETER", liquid_mm=6.35, gas_mm=12.7)]
    monkeypatch.setattr(cg.cad_text, "labels", lambda *_: labels)
    assert diameter(lats_pipes(("9.52", "15.88"))) == (6.35, 12.7, False)


def fake_measure(risers=(), delta=None, planar=4.0, tags=(), lats_mm=None, legend=None, floor_h=3.0, diameters=(), unknown=(),
                 undirected=(), level_differs=False, height_offset=None):
    """배관 하나(수평 planar m) 뒤에 입상 간선이 이어진 한 구간을 _measure에 넣는다. risers 항목은 +1(올라감)이나 -1(내려감)이고 unknown 번호의 입상은 층 수를 모른다"""
    edges = [(0, 1, ("pipe", 0))]
    for k, direction in enumerate(risers):
        a, b = (k + 1, k + 2) if direction > 0 else (k + 2, k + 1)
        edges.append((a, b, ("riser", None if k in unknown else 0 if direction == 0 else 1)))
    g = SimpleNamespace(edges=edges, directed_risers=set(range(1, len(edges))) - {k + 1 for k in undirected}, parallel={}, paired_lengths={}, module_feeds={},
                        recorded_pair_risers=set(),
                        other=lambda e, v: edges[e][1] if edges[e][0] == v else edges[e][0])
    pipe = cg.Pipe("A1", "", [(0, 0, 0), (planar, 0, 0)], tags=list(tags), lats_mm=lats_mm, diameters=set(diameters))
    return cg._measure(g, SimpleNamespace(pipes=[pipe]), 0, list(range(len(edges))), legend or {}, 1.0, floor_h, delta, level_differs, height_offset)


def test_entered_height_risers_and_recorded_lengths():
    for tags, expected in [([{"len": "4.00"}], 7.5), ([{"len": "8.00"}], 8.0)]:
        seg = fake_measure(risers=(-1,), tags=tags, height_offset=-0.5)
        assert (seg["lengthM"], seg["heightDiffM"]) == (expected, -3.5)
        assert ("recordedLengthUnchanged" in seg["estimated"]) == (expected == 8)
    for kwargs in ({"unknown": (0,)}, {"floor_h": None}):
        seg = fake_measure(risers=(-1,), height_offset=-0.5, **kwargs)
        assert (seg["lengthM"], seg["heightDiffM"]) == (None, None)
        assert "installationHeightHeld" in seg["estimated"]
        assert "installationHeightInput" not in seg["estimated"]
    seg = fake_measure(risers=(1, -1), height_offset=-0.5)
    assert (seg["lengthM"], seg["heightDiffM"]) == (None, None)
    assert "installationHeightHeld" in seg["estimated"]
    assert "mixedRiserHeightHeld" in seg["estimated"]
    assert "riserDirectionUnknown" not in seg["estimated"]
    seg = fake_measure(risers=(1,), undirected=(0,), height_offset=-0.5)
    assert (seg["lengthM"], seg["heightDiffM"]) == (None, None)
    assert "riserDirectionUnknown" in seg["estimated"]
    seg = fake_measure(tags=[{"len": "0.20"}], height_offset=-0.5)
    assert (seg["lengthM"], seg["heightDiffM"]) == (None, -0.5)
    assert "installationLengthHeld" in seg["estimated"]
    assert "recordedLengthUnchanged" not in seg["estimated"]


def test_lats_floor_levels_exactly_one_millimetre_apart_count_as_the_same_floor():
    graph = cg.build(lats_tree(indoors=(2.7, 0.499)), ROLES, {})["systems"][0]["graph"]
    seg = next(s for s in graph["segments"] if s["to"] == "idu-1")
    assert seg["heightDiffM"] == -2.701 and seg["lengthM"] is not None and "elevConflict" not in seg


def test_segment_that_goes_up_and_back_down_a_floor_is_held_when_its_lats_floor_levels_differ():
    seg = fake_measure(risers=(1, -1), delta=2.0, planar=6.0, level_differs=True)
    assert (seg["lengthM"], seg["heightDiffM"], seg.get("elevConflict")) == (None, None, True)
    seg = fake_measure(risers=(1, -1), delta=0.0, planar=6.0)
    assert seg["heightDiffM"] == 0.0 and "elevConflict" not in seg


def test_segment_without_riser_whose_lats_floor_levels_differ_is_held_even_without_a_usable_height_difference():
    for delta in (None, -0.5):
        seg = fake_measure(delta=delta, level_differs=True)
        assert (seg["lengthM"], seg["heightDiffM"], seg.get("elevConflict")) == (None, None, True)
    seg = fake_measure(risers=(-1,), delta=-3.5, planar=6.0, level_differs=True)
    assert seg["lengthM"] == 9.5 and seg["heightDiffM"] == -3.5 and "elevConflict" not in seg


def test_lats_zero_height_difference_does_not_hide_an_up_then_down_riser():
    seg = fake_measure(risers=(1, -1), delta=0.0, planar=6.0)
    assert (seg["lengthM"], seg["heightDiffM"], seg["riserFloors"]) == (12.0, 0.0, 2)
    assert "riserLength" in seg["estimated"]


def test_lats_height_difference_with_riser_edges_in_one_direction_is_still_used():
    seg = fake_measure(risers=(1, 1), delta=6.5, planar=6.0)
    assert (seg["lengthM"], seg["heightDiffM"]) == (12.5, 6.5)


def test_up_then_down_riser_keeps_the_lats_height_difference_but_measures_length_by_floors():
    seg = fake_measure(risers=(1, -1), delta=1.5, planar=6.0)
    assert (seg["lengthM"], seg["heightDiffM"], seg["riserFloors"]) == (12.0, 1.5, 2)
    assert "riserLength" in seg["estimated"]
    seg = fake_measure(risers=(1, -1), delta=1.5, planar=6.0, floor_h=None)
    assert (seg["lengthM"], seg["heightDiffM"]) == (None, 1.5)


def test_lats_length_that_overflows_is_left_to_the_old_measurement():
    seg = fake_measure(risers=(1,), delta=1.7e308, planar=1.7e308)
    assert math.isfinite(seg["lengthM"]) and seg["heightDiffM"] == 3.0


def test_recorded_length_without_risers_is_not_stretched_by_the_lats_height_difference():
    seg = fake_measure(delta=3.0, planar=4.0, tags=[{"len": "7.00"}])
    assert (seg["lengthKind"], seg["lengthM"], seg["heightDiffM"]) == ("DWG_RECORDED", 7.0, 3.0)


def test_lats_pipe_index_is_not_used_for_a_legend_symbol_with_conflicting_values():
    tags = [{"L": "B", "G": "B"}]
    seg = fake_measure(tags=tags, lats_mm=(9.52, 15.88), legend={"B": (None, None)})
    assert (seg["liquidMm"], seg["gasMm"], seg["diameterConflict"]) == (None, None, True)
    seg = fake_measure(tags=tags, lats_mm=(9.52, 15.88), legend={"B": (9.52, None)})
    assert (seg["liquidMm"], seg["gasMm"]) == (9.52, 9.52)    # 기존 판정은 그대로 둔다


def test_dvm_attribute_named_verloc_does_not_break_a_drawing_without_lats_heights():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR", VERLOC=4)
    unit(m, (4000, 0), VERLOC=4)
    line(m, (0, 0), (4000, 0))
    segment, = cg.build(doc, ROLES, {})["systems"][0]["graph"]["segments"]
    assert (segment["heightDiffM"], segment["lengthM"]) == (0.0, 4.0)


def test_tee_split_pieces_keep_the_lats_pipe_index():
    doc = blank()
    doc.appids.add("LATS_PIPEINDEX")
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (2000, 0))
    unit(m, (1000, 1000))
    for a, b in (((0, 0), (2000, 0)), ((1000, 0), (1000, 1000))):
        m.add_lwpolyline([(*a, 0), (*b, 0)], format="xyb", dxfattribs={"layer": "PIPE"}).set_xdata("LATS_PIPEINDEX", pipe_index("9.52", "15.88"))
    segments = cg.build(doc, ROLES, {})["systems"][0]["graph"]["segments"]
    assert len(segments) == 3 and {(s["liquidMm"], s["gasMm"]) for s in segments} == {(9.52, 15.88)}


def test_lats_pipe_index_that_rounds_to_zero_is_not_used():
    assert diameter(lats_pipes(("0.001", "15.88"))) == (None, None, False)


def test_empty_first_lats_model_text_sets_no_model():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    line(m, (0, 0), (4000, 0))
    lats_xdata(doc, "OD", "LATS_MODELDATA", model_data("", "RPUW181X9H,RPUW14EX9H"))
    out = cg.build(doc, ROLES, {})["systems"][0]
    assert out["graph"]["outdoor"]["model"] is None


def test_lats_heights_whose_range_overflows_leave_the_whole_system_to_the_old_measurement():
    out = cg.build(lats_tree(branch=1e308, indoors=(-1e308, -1.0)), ROLES, {})
    assert {s["heightDiffM"] for s in out["systems"][0]["graph"]["segments"]} == {0.0}


def test_lats_height_difference_that_overflows_is_left_to_the_old_measurement():
    out = cg.build(lats_tree(branch=1e308, indoors=(-1e308, -1.0)), ROLES, {})
    json.dumps(out, allow_nan=False)
    by_target = {s["to"]: (s["heightDiffM"], s["lengthM"]) for s in out["systems"][0]["graph"]["segments"]}
    assert by_target["idu-2"] == (0.0, 1.9)


def test_module_feed_pipe_layers_count_as_reached():
    doc, _, _, pipes, floor = roof_drawing()
    for p in pipes[:2]:
        p.dxf.layer = "FEED"
    hints = {"links": [{"from": floor, "to": (1290, 140), "floors": 2}]}
    out = cg.build(doc, ROLES | {"FEED": "REFRIGERANT_PIPE"}, {"topologyHints": hints, "floorHeightM": 3})
    assert out["indoorPipeLayers"] == ["feed", "pipe"]


def test_up_then_down_riser_shorter_than_the_lats_height_difference_holds_only_the_length():
    seg = fake_measure(risers=(1, -1), delta=15.0, planar=6.0)
    assert (seg["lengthM"], seg["heightDiffM"], seg["elevConflict"]) == (None, 15.0, True)


def test_recorded_length_shorter_than_the_lats_height_difference_holds_only_the_length():
    seg = fake_measure(delta=3.0, planar=4.0, tags=[{"len": "2.00"}])
    assert (seg["lengthM"], seg["heightDiffM"], seg["elevConflict"]) == (None, 3.0, True)


def test_recorded_length_with_a_riser_still_adds_the_lats_height_difference():
    seg = fake_measure(risers=(1,), delta=3.0, planar=4.0, tags=[{"len": "7.00"}], floor_h=None)
    assert (seg["lengthM"], seg["heightDiffM"], "elevConflict" in seg) == (10.0, 3.0, False)


def test_cumulative_node_height_that_overflows_is_unknown():
    out = cg.build(lats_tree(branch=3e307, indoors=(1.7976931348623157e308, 1.0)), ROLES, {})
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("mm", [("9.52", "1e39"), ("1e39", "1e39")])
def test_lats_pipe_index_beyond_the_exporter_range_is_not_used(mm):
    assert diameter(lats_pipes(mm)) == (None, None, False)


def test_conflicting_legend_symbol_is_a_diameter_conflict_even_with_a_numeric_diameter():
    seg = fake_measure(tags=[{"L": "B", "G": "B"}], legend={"B": (None, None)}, diameters=[(6.35, 15.88)])
    assert (seg["liquidMm"], seg["gasMm"], seg["diameterConflict"]) == (None, None, True)


def test_riser_with_unknown_floors_next_to_a_known_one_holds_the_length_and_keeps_the_height():
    seg = fake_measure(risers=(1, 1), unknown={0}, delta=0.0, planar=5.0)
    assert (seg["lengthM"], seg["heightDiffM"]) == (None, 0.0)
    seg = fake_measure(risers=(1,), unknown={0}, delta=2.0, planar=5.0)
    assert (seg["lengthM"], seg["heightDiffM"]) == (7.0, 2.0)


def test_riser_with_zero_net_height_does_not_let_the_lats_height_difference_drive_the_length():
    # 한 층 올라가는 입상인데 두 끝 높이가 같으면 모순이다
    seg = fake_measure(risers=(1,), delta=0.0, planar=5.0)
    assert (seg["lengthM"], seg["heightDiffM"], seg.get("elevConflict")) == (None, None, True)
    # 층 수를 모르는 입상이면 길이는 기존대로 보류하고 고저차 0만 남긴다
    seg = fake_measure(risers=(1,), delta=0.0, planar=5.0, unknown=(0,))
    assert (seg["lengthM"], seg["heightDiffM"]) == (None, 0.0)


def test_lats_height_difference_is_compared_before_rounding():
    seg = fake_measure(delta=3.0004, planar=4.0, tags=[{"len": "3.0004"}])
    assert (seg["lengthM"], seg["heightDiffM"], "elevConflict" in seg) == (3.0, 3.0, False)
    seg = fake_measure(delta=3.0009, planar=4.0, tags=[{"len": "3.0006"}])
    assert (seg["lengthM"], seg["elevConflict"]) == (None, True)


def test_lats_height_beyond_the_exporter_range_is_left_to_the_old_measurement():
    out = cg.build(lats_tree(indoors=(1e39, -4.3)), ROLES, {})
    assert {s["heightDiffM"] for s in out["systems"][0]["graph"]["segments"]} == {0.0}
    seg = fake_measure(risers=(1,), delta=1e39, planar=5.0)
    assert (seg["lengthM"], seg["heightDiffM"]) == (8.0, 3.0)


def test_risers_without_direction_do_not_let_the_lats_height_difference_drive_the_length():
    # 방향을 모르는 입상 둘은 내려간다고 보지만 실제로는 올라갔다 내려왔을 수 있다
    seg = fake_measure(risers=(1, -1), delta=-1.5, planar=6.0, undirected=(0, 1))
    assert (seg["lengthM"], seg["heightDiffM"]) == (12.0, -1.5)


def test_lats_heights_whose_spread_exceeds_the_exporter_range_leave_the_whole_system_to_the_old_measurement():
    out = cg.build(lats_tree(branch=-1e38, indoors=(1e38, -0.8)), ROLES, {})
    assert {s["heightDiffM"] for s in out["systems"][0]["graph"]["segments"]} == {0.0}


def test_lats_height_difference_against_every_possible_riser_direction_is_a_conflict():
    # 방향 모르는 한 층과 두 층 하강이면 어느 쪽이든 내려간다. 높이 차 +3 m는 모순이다
    seg = fake_measure(risers=(1, -1, -1), delta=3.0, planar=5.0, undirected=(0,))
    assert (seg["lengthM"], seg["heightDiffM"], seg.get("elevConflict")) == (None, None, True)
    # 한 층 하강과 방향 모르는 한 층이면 0이 될 수 있어 높이 차 0은 모순이 아니다
    seg = fake_measure(risers=(-1, 1), delta=0.0, planar=5.0, undirected=(1,))
    assert seg["heightDiffM"] == 0.0 and not seg.get("elevConflict")


def test_lats_zero_height_needs_a_riser_combination_that_returns_to_the_same_floor():
    # 방향 모르는 두 층과 한 층 하강은 한 층 위나 세 층 아래라 같은 층일 수 없다
    seg = fake_measure(risers=(1, 1, -1), delta=0.0, planar=5.0, undirected=(0, 1))
    assert (seg["lengthM"], seg["heightDiffM"], seg.get("elevConflict")) == (None, None, True)


def test_single_riser_without_direction_takes_the_direction_of_the_lats_height_difference():
    seg = fake_measure(risers=(1,), delta=3.0, planar=5.0, undirected=(0,))
    assert (seg["lengthM"], seg["heightDiffM"], seg.get("elevConflict")) == (8.0, 3.0, None)


def test_same_floor_link_is_not_counted_as_a_riser_for_the_lats_height_difference():
    # 담당자가 같은 층에서 이은 연결(층 차이 0)은 수직 이동이 아니다
    seg = fake_measure(risers=(0,), delta=3.0, planar=4.0, tags=[{"len": "7.0"}])
    assert (seg["lengthM"], seg["heightDiffM"]) == (7.0, 3.0)
    seg = fake_measure(risers=(1, 0), delta=2.5, planar=6.0, undirected=(0,))
    assert (seg["lengthM"], seg["heightDiffM"]) == (8.5, 2.5)


@pytest.mark.parametrize("names", [
    "LG-4way", "LG-4way_1", "2WAY", "LG-1way_1", "DVM_ID_4WAY", "4WAY", "4WAY-1", "LG-4WAY-1", "4_WAY", "1 WAY",
    "4-WAY", "4way카셋트정면도", "천장형카세트", "카셋트", "CASSETTE", "SPLIT_4WAY", ("장비", "LG-4way")])
def test_indoor_form_true(names):
    assert geo.indoor_form(*([names] if isinstance(names, str) else names))


@pytest.mark.parametrize("names", [
    "LATS_SPLT_2WAY", "2-WAY VALVE", "2WAY밸브", "분기관2WAY", "4WAY_SPLITTER", "2WAY_BRANCH", "4WAY_JOINT",
    "HEADER_4WAY", "3WAY", "3-WAY", "3_WAY", "4WAY DIFFUSER", "4WAY디퓨져", "4WAY_ANEMO", "2WAY GRILLE", "DAMPER_2WAY", "14WAY", "4WAYS",
    "WAY", "", ("VALVE", "2-WAY"), ("장비", "2WAY밸브")])
def test_indoor_form_false(names):
    assert not geo.indoor_form(*([names] if isinstance(names, str) else names))


def test_unit_kinds_ignores_form_names():
    assert (geo.unit_kinds("LG-4way"), geo.unit_kinds("실외기"), geo.unit_kinds("실내기")) == (
        set(), {"OUTDOOR"}, {"INDOOR"})


@pytest.mark.parametrize("block, layer, x, kind, counts", [
    ("LG-4way", "ID", {}, "INDOOR", (0, 1, 0)),
    ("2-WAY", "VALVE", {}, "UNIT", (0, 0, 1)),
    ("3WAY", "ID", {}, "UNIT", (0, 0, 1)),
    ("실외기_2WAY", "ID", {}, "OUTDOOR", (1, 0, 0)),
    ("LG-4way", "ID", {"LATS_ODUTEMPERATURE": "7"}, "OUTDOOR", (1, 0, 0)),
    ("LG-4way", "ID", {"OUTDOOR_HANDLE": "1A", "MODEL": "X", "OBJECT_TYPE": "LABEL"}, "MARK", (0, 0, 0))])
def test_form_named_block_is_indoor_only_without_other_kind_evidence(block, layer, x, kind, counts):
    """형식 이름은 다른 종류 단서가 없을 때만 실내기다. 실외기 단서와 명시 표기가 이기고 밸브 레이어는 막는다"""
    doc = blank()
    doc.layers.add("VALVE")
    doc.blocks.new(block).add_circle((0, 0), 50)
    ref = doc.modelspace().add_blockref(block, (1000, 0), dxfattribs={"layer": layer})
    if x:
        xdata(ref, **x)
    line(doc.modelspace(), (0, 0), (1000, 0))
    roles = {**ROLES, "VALVE": "UNIT_LABEL"}
    node, = [n for n in cg._Reader(doc, roles).nodes if n.layer == layer]
    assert node.kind == kind
    st = cg.build(doc, roles, {})["stats"]
    assert (st["outdoorUnits"], st["indoorUnits"], st["unknownUnits"]) == counts


@pytest.mark.parametrize("shape", ["text", "border", "nested_text"])
def test_form_named_label_block_stays_mark(shape):
    """표기 글자가 있는 블록은 테두리나 하위 블록 글자가 있어도 이름이 형식 이름이면 표기로 남고 장비로 세지 않는다"""
    doc = blank()
    block = doc.blocks.new("LG-4way")
    block.add_text("X")
    if shape == "border":
        block.add_lwpolyline([(-100, -50), (100, -50), (100, 50), (-100, 50)], close=True)
    elif shape == "nested_text":
        doc.blocks.new("LABEL_TEXT").add_text("4WAY")
        block.add_blockref("LABEL_TEXT", (0, 0))
    ref = doc.modelspace().add_blockref("LG-4way", (1000, 0), dxfattribs={"layer": "ID"})
    xdata(ref, MODEL="X", OBJECT_TYPE="LABEL")
    line(doc.modelspace(), (0, 0), (1000, 0))
    node, = [n for n in cg._Reader(doc, ROLES).nodes if n.layer == "ID"]
    assert node.kind == "MARK"
    st = cg.build(doc, ROLES, {})["stats"]
    assert (st["outdoorUnits"], st["indoorUnits"], st["unknownUnits"]) == (0, 0, 0)


def test_form_named_block_pointed_by_owner_id_stays_outdoor():
    """다른 장비의 OWNER_ID가 가리키는 장비는 이름이 형식 이름이어도 계통 구성에서 실외기다"""
    doc = blank()
    msp = doc.modelspace()
    doc.blocks.new("LG-4way").add_circle((0, 0), 50)
    xdata(msp.add_blockref("LG-4way", (0, 0), dxfattribs={"layer": "ID"}), OBJECT_ID="9")
    unit(msp, (1000, 0), OWNER_ID="9")
    line(msp, (0, 0), (1000, 0))
    st = cg.build(doc, ROLES, {})["stats"]
    assert (st["outdoorUnits"], st["indoorUnits"], st["unknownUnits"]) == (1, 1, 0)


@pytest.mark.parametrize("attribs, expected", [
    ({"MNAME": "OAC"}, None), ({"MNAME": "1WAY"}, None), ({"MNAME": "2-WAY"}, None), ({"MNAME": "4_way"}, None),
    ({"MNAME": "1 - WAY"}, None), ({"MNAME": " 1WAY "}, None),
    ({"MNAME": "1W"}, "1W"), ({"MNAME": "4W"}, "4W"), ({"MNAME": "360CST"}, "360CST"), ({"MNAME": "040"}, "040"),
    ({"MNAME": "AM072BN4DBH1"}, "AM072BN4DBH1"), ({"MNAME": "AM.BN4DBH1", "CAP": "072"}, "AM072BN4DBH1"),
    ({"MNAME": "1WAY", "model": "AM040BN1PBH1"}, "AM040BN1PBH1"),
])
def test_model_rejects_form_names_only(attribs, expected):
    assert cg._model(attribs) == expected


def _resolve(attribs, rows, clues=(), hint=None):
    node = cg.Node("h", "", "ID", "UNIT_LABEL", (0, 0), {}, attribs, clues=set(clues), hint=hint)
    marks = {0: attribs}
    cg._resolve_mark_models(marks, [node], rows)
    return marks[0].get("model")


def _row(kind, mark, model):
    return ScheduleRow(kind, mark, model, None, None, None)


IDU = "INDOOR_UNIT"
ODU = "OUTDOOR_UNIT"


def test_schedule_mark_matches_cap_and_name_then_tag():
    rows = [_row(IDU, "040 1WAY", "AM040BN1PBH1"), _row(IDU, "IC-1", "AM072BN4DBH1")]
    assert _resolve({"CAP": "040", "MNAME": "1WAY"}, rows) == "AM040BN1PBH1"
    assert _resolve({"CAP": "040", "MNAME": "1WAY", "INAME": "IC-1"}, rows) == "AM040BN1PBH1"
    assert _resolve({"CAP": "040", "MNAME": "2WAY", "INAME": "ic_1"}, rows) is None    # CAP이 있으면 태그로 넘어가지 않는다
    assert _resolve({"MNAME": "2WAY", "INAME": "ic_1"}, rows) == "AM072BN4DBH1"
    assert _resolve({"INAME": "IC-1"}, rows) == "AM072BN4DBH1"


def test_schedule_mark_has_no_partial_fallback():
    rows = [_row(IDU, "1WAY", "AM040BN1PBH1"), _row(IDU, "040", "AM040BN1PBH1")]
    assert _resolve({"CAP": "040", "MNAME": "1WAY"}, rows) is None          # MNAME 단독으로 넘어가지 않는다
    assert _resolve({"CAP": "040", "MNAME": ""}, rows) is None              # CAP 단독도 찾지 않는다
    assert _resolve({"CAP": "040", "MNAME": "-"}, rows) is None             # 구분자뿐인 이름도 CAP 단독과 같다
    assert _resolve({"MNAME": "1WAY"}, rows) == "AM040BN1PBH1"


@pytest.mark.parametrize("rows", [
    [_row(IDU, "A-1", "M1"), _row(IDU, "A-1", "M2")],
    [_row(IDU, "A-1", "M1"), _row(IDU, "A-1", None)],
    [_row(IDU, "A-1", "M1"), _row(ODU, "A-1", "M1")],
    [_row(None, "A-1", "M1")],
    [_row(IDU, "A-1", "AM040BN1PBH1"), _row(IDU, "A-1", "AM040_BN1PBH1")],     # 모델은 밑줄도 글자로 본다
    [_row(IDU, "A-1", "M1"), _row(ODU, "B-1", "M1")],                         # 같은 모델이 다른 종류 행에도 있다
    [_row(IDU, "A-1", "1WAY")],                                               # 일람표 모델 칸의 형식 이름
])
def test_ambiguous_schedule_mark_gives_no_model(rows):
    assert _resolve({"INAME": "A-1"}, rows) is None


def test_schedule_mark_respects_node_kind_clue():
    rows = [_row(ODU, "A-1", "ODU1"), _row(IDU, "B-1", "IDU1"), _row(ODU, "C-1", "ODU2"), _row(IDU, "C-1", "IDU2")]
    assert _resolve({"INAME": "A-1"}, rows, {"INDOOR"}) is None             # 실내기 단서가 있으면 실외기 표를 안 본다
    assert _resolve({"INAME": "A-1"}, rows, {"OUTDOOR"}) == "ODU1"
    assert _resolve({"INAME": "A-1"}, rows) == "ODU1"                       # 단서가 없고 한쪽 표에만 있다
    assert _resolve({"INAME": "A-1"}, rows, {"OUTDOOR"}, hint="INDOOR") is None     # 담당자가 지정한 종류가 단서보다 먼저다
    assert _resolve({"INAME": "B-1"}, rows, {"OUTDOOR"}, hint="INDOOR") == "IDU1"
    assert _resolve({"INAME": "C-1"}, rows) is None                         # 종류가 섞인 기호는 어느 표에도 없다
    assert _resolve({"INAME": "C-1"}, rows, {"INDOOR"}) is None
    assert _resolve({"INAME": "A-1"}, rows, {"OUTDOOR", "INDOOR"}) is None


def test_schedule_mark_keeps_existing_model():
    rows = [_row(IDU, "A-1", "OTHER1")]
    assert _resolve({"INAME": "A-1", "model": "OWN"}, rows) == "OWN"
    assert _resolve({"INAME": "A-1", "MNAME": "AM072BN4DBH1"}, rows) is None      # 이미 모델 형식이라 건드리지 않는다


def test_build_replaces_form_name_with_schedule_model(monkeypatch):
    doc = blank()
    msp = doc.modelspace()
    idu = unit(msp, (0, 0))
    for tag, text in (("CAP", "040"), ("MNAME", "1WAY")):
        idu.add_attrib(tag, text)
    unit(msp, (5000, 0), "OUTDOOR")
    monkeypatch.setattr(cg.cad_text, "equipment_schedule", lambda _: [_row(IDU, "040 1WAY", "AM040BN1PBH1")])
    result = cg.build(doc, ROLES, {}, collect_units=True)
    models = {u["kind"]: u["model"] for u in result["comparisonUnits"]}
    assert models["INDOOR_UNIT"] == "AM040BN1PBH1"


def test_build_without_pipe_layers_still_collects_units():
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR")
    idu = unit(msp, (3000, 0), MODEL="AM072BN4DBH1")
    idu.add_attrib("MNAME", "OAC")
    result = cg.build(doc, {k: v for k, v in ROLES.items() if v != "REFRIGERANT_PIPE"}, {}, collect_units=True)
    assert sorted(u["kind"] for u in result["comparisonUnits"]) == ["INDOOR_UNIT", "OUTDOOR_UNIT"]
    # 표기 이름이 모델이 아니면 LATS에 저장된 모델을 쓴다
    assert {u["kind"]: u["model"] for u in result["comparisonUnits"]}["INDOOR_UNIT"] == "AM072BN4DBH1"


def test_lats_model_replaces_form_name_but_not_with_non_model(monkeypatch):
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR")
    good = unit(msp, (3000, 0), MODEL="AM072BN4DBH1")
    good.add_attrib("MNAME", "1 - WAY")
    bad = unit(msp, (6000, 0), MODEL="OAC")       # 모델이 아닌 LATS 값은 일람표 기호를 지우지 않는다
    for tag, text in (("CAP", "040"), ("MNAME", "1WAY")):
        bad.add_attrib(tag, text)
    monkeypatch.setattr(cg.cad_text, "equipment_schedule", lambda _: [_row(IDU, "040 1WAY", "AM040BN1PBH1")])
    result = cg.build(doc, ROLES, {}, collect_units=True)
    models = sorted(u["model"] or "" for u in result["comparisonUnits"] if u["kind"] == "INDOOR_UNIT")
    assert models == ["AM040BN1PBH1", "AM072BN4DBH1"]


def test_free_text_form_name_is_not_a_unit_model(monkeypatch):
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR")
    unit(msp, (3000, 0))
    msp.add_text("1WAY", dxfattribs={"layer": "ID", "height": 200}).set_placement((3300, 300))
    monkeypatch.setattr(cg.cad_text, "equipment_schedule", lambda _: [_row(IDU, "IC-1", "1WAY")])
    result = cg.build(doc, ROLES, {}, collect_units=True)
    assert all(u["model"] != "1WAY" for u in result["comparisonUnits"])


# 숫자로 온 값은 글자로 바꿔 모델 형식으로 보고, 공백 낀 형식 이름은 일람표 기호를 지우지 않는다
@pytest.mark.parametrize("lats, expected", [(123, "123"), (" 1WAY ", "AM040BN1PBH1")])
def test_lats_model_value_is_text_and_form_name_keeps_schedule_mark(monkeypatch, lats, expected):
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR")
    idu = unit(msp, (3000, 0), MODEL=lats)
    for tag, text in (("CAP", "040"), ("MNAME", "1WAY")):
        idu.add_attrib(tag, text)
    monkeypatch.setattr(cg.cad_text, "equipment_schedule", lambda _: [_row(IDU, "040 1WAY", "AM040BN1PBH1")])
    result = cg.build(doc, ROLES, {}, collect_units=True)
    assert {u["kind"]: u["model"] for u in result["comparisonUnits"]}["INDOOR_UNIT"] == expected
