"""분지관의 세 접속부와 층 사이의 장비 연결을 확인한다."""
import math

import ezdxf
import pytest

from worker import cad_graph as cg


ROLES = {"P": "REFRIGERANT_PIPE", "Y": "BRANCH_FITTING", "U": "UNIT_LABEL"}
FRAME = (-5000, -5000, 5000, 5000)


def pipe(m, a, b):
    return m.add_line(a, b, dxfattribs={"layer": "P"})


def junction(m, transform, extra=0):
    points = [(600, 50), (0, 50), (0, -50), (240, -50), (140, -150), (0, -150),
              (0, -250), (180, -250), (380, -50), (600, -50)]
    return m.add_lwpolyline([transform(x + extra, y) for x, y in points], close=True, dxfattribs={"layer": "Y"})


def graph(doc, floor="2층", scale=1):
    return cg._Graph(cg._Reader(doc, ROLES, {FRAME: floor}, (FRAME,)), scale)


@pytest.mark.parametrize("floor", ["옥상", "2층"])
@pytest.mark.parametrize("angle,flip,scale", [(0, 1, 1), (1.1, -1, 1), (2.5, 1, 1000)])
def test_branch_preserves_lengths_in_both_directions(floor, angle, flip, scale):
    doc = ezdxf.new()
    m = doc.modelspace()

    def xy(x, y):
        return ((x*math.cos(angle) - flip*y*math.sin(angle))/scale, (x*math.sin(angle) + flip*y*math.cos(angle))/scale)

    pipe(m, xy(1000, 3), xy(-1000, 3))
    pipe(m, xy(-500, -200), xy(0, -200))
    junction(m, xy)
    g = graph(doc, floor, scale)
    branch, = [v for v in g.kind if g.kind[v] == "BRANCH"]
    assert len(g.adj[branch]) == 3
    assert math.dist(g.at[branch], xy(300, 3))*scale < 0.001
    assert sum(cg.length_units(p.points) for p in g.r.pipes)*scale == pytest.approx(2500)


@pytest.mark.parametrize("case", ["gap", "cross", "duplicate", "arc", "wrong", "wide", "port", "no_role"])
def test_ambiguous_symbol_does_not_cut_pipe(case):
    doc = ezdxf.new()
    m = doc.modelspace()
    y = 25 if case == "wide" else 0
    pipe(m, (-1000, y), (1000, y))
    end = {"gap": -2, "cross": 100}.get(case, 0)
    pipe(m, (500 if case == "wrong" else -500, -200), (end, -200))
    e = junction(m, lambda x, y: (x, y))
    if case == "arc":
        e[0] = (600, 50, 0, 0, 1)
    if case == "duplicate":
        m.add_entity(e.copy())
    if case == "no_role":
        e.dxf.layer = "0"
    if case == "port":
        doc.blocks.new("IDU").add_point((0, 0))
        m.add_blockref("IDU", (0, -200), dxfattribs={"layer": "U"})
    assert len(graph(doc).r.pipes) == 2


def test_two_branches_share_one_original_line():
    doc = ezdxf.new()
    m = doc.modelspace()
    main = pipe(m, (-1000, 0), (2400, 0))
    for x in (0, 1300):
        junction(m, lambda x, y: (x, y), x)
        pipe(m, (x, -200), (x-500, -200))
    g = graph(doc)
    parts = [p for p in g.r.pipes if p.handle == main.dxf.handle]
    assert len(parts) == 3 and len({p.source for p in parts}) == 1
    assert sum(cg.length_units(p.points) for p in parts) == pytest.approx(3400)


def linked(case="", level="옥상", manual=()):
    doc = ezdxf.new()
    m = doc.modelspace()
    shaft = doc.blocks.new("shaft")
    shaft.add_circle((0, 0), 25)
    shaft.add_line((-40, 0), (40, 0))
    if case != "no_cross":
        shaft.add_line((0, -40), (0, 40))
    shaft.add_text("RL/RG", height=10)
    block = doc.blocks.new("EHP-10~14HP 20HP" if case == "conflict" else "EHP-10~14HP")
    block.add_line((0, -300), (0, 100))
    block.add_line((-300, -300), (-300, 100))
    block.add_line((-10, -300), (-10, 100))
    m.add_blockref(block.name, (-1000, 0), dxfattribs={"layer": "U"})
    if case == "split":
        junction(m, lambda x, y: (-x, y))
        pipe(m, (0, -200), (500, -200))
        doc.blocks.new("IDU-2").add_point((0, 0))
        m.add_blockref("IDU-2", (500, -200), dxfattribs={"layer": "U"})
    else:
        junction(m, lambda x, y: (x, y))
        pipe(m, (0, -200), ({"gap": -989, "inside": -1010}.get(case, -1000), -200))
    pipe(m, (-1000, 0), (1000, 0))
    frames = {FRAME: level}
    for j in range(3):
        y = j*12000
        name = [level, "2층", "1층"][j]
        if case == "absent_floor" and j == 1:
            m.add_text("4(2F) - 10HP").set_placement((2000, 700))
            continue
        frames[(-5000, y-5000, 5000, y+5000)] = name
        if case == "missing" and j == 1:
            continue
        m.add_blockref(shaft.name, (1000, y), dxfattribs={"layer": "U"})
        m.add_text("3", height=100).set_placement((1000, y+150))
        if case == "ambiguous" and j == 2:
            m.add_text("4", height=100).set_placement((1001, y-150))
        row = "3(1F) - 20HP" if case == "power" else "3(1F) - 12HP"
        if j == 2 and case == "wrong_floor":
            row = "3(2F) - 12HP"
        if not (case == "no_table" and j == 2):
            m.add_text(row).set_placement((2000, y+300))
    pipe(m, (1000, 24000), (3000, 24000))
    doc.blocks.new("IDU").add_point((0, 0))
    m.add_blockref("IDU", (3000, 24000), dxfattribs={"layer": "U"})
    reader = cg._Reader(doc, ROLES, frames, tuple(frames))
    reader.manual_points = manual
    return cg._Graph(reader, 1)


def test_three_floors_and_two_outdoor_feeds():
    g = linked()
    cg.cad_plan_links.connect(g)
    root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
    verts, edges = g.component(root)
    assert cg._hold_reason(g, verts, edges) is None
    assert len(g.auto_risers) == 1
    assert len(cg._pipe_indexes(g, edges)) == 4
    segment, = cg._tree(g, g.r, root, {}, {}, 0.001, 3)[2]
    assert segment["lengthM"] == pytest.approx(8.7)
    assert segment["heightDiffM"] == -6
    assert all(len(feed["points"]) == 2 for feed in segment["outdoorAssembly"]["feeds"])
    assert [p["lengthM"] for p in sorted(segment["outdoorAssembly"]["feeds"], key=lambda p: p["lengthM"])] == [1, 1.3]
    u, v, _ = g.edges[next(iter(g.auto_risers))]
    assert cg._link_hints(g, [{"from": g.at[u], "to": g.at[v], "floors": 4}], 500) == 0
    assert not g.auto_risers and len(g.directed_risers) == 1


@pytest.mark.parametrize("case", ["gap", "inside", "no_cross", "ambiguous", "missing", "wrong_floor", "power",
                                 "no_table", "absent_floor", "conflict"])
def test_conflicting_assembly_or_riser_stays_unconnected(case):
    g = linked(case)
    cg.cad_plan_links.connect(g)
    assert not g.auto_risers
    if case in ("gap", "inside", "power"):
        assert not g.module_feeds


@pytest.mark.parametrize("floor", ["옥상", "3층"])
def test_assembly_direction_by_contacts_on_any_floor(floor):
    g = linked(level=floor)
    cg.cad_plan_links.connect(g)
    root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
    assert len(g.auto_risers) == len(g.module_feeds) == len(g.adj[root]) == 1
    assert g.r.nodes[root[1]].kind == "OUTDOOR"


@pytest.mark.parametrize("floor", ["옥상", "3층"])
def test_split_can_feed_both_a_riser_and_a_local_indoor(floor):
    g = linked("split", level=floor)
    cg.cad_plan_links.connect(g)
    root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
    assert len(g.auto_risers) == 1 and not g.module_feeds
    assert cg._hold_reason(g, *g.component(root)) is None
    assert len(cg._tree(g, g.r, root, {}, {}, 0.001, 3)[2]) == 3


def test_slanted_pipe_is_not_a_through_line():
    doc = ezdxf.new()
    m = doc.modelspace()
    junction(m, lambda x, y: (x, y))
    pipe(m, (-1000, -65), (1000, 35))
    pipe(m, (-500, -200), (0, -200))
    assert not graph(doc).r.junctions


def test_rotated_unit_uses_real_outline():
    doc = ezdxf.new()
    m = doc.modelspace()
    block = doc.blocks.new("10HP")
    block.add_lwpolyline([(-200, -100), (-200, 100), (200, 100), (200, -100)], close=True)
    m.add_blockref(block.name, (0, 0), dxfattribs={"layer": "U", "rotation": 45})
    pipe(m, (200 / math.sqrt(2), 200 / math.sqrt(2)), (500, 500))
    g = graph(doc)
    assert g.kind.get(("n", 0)) == "UNIT"


@pytest.mark.parametrize("floor", ["옥상", "2층"])
@pytest.mark.parametrize("reverse", [False, True])
def test_branch_direction_checks_the_common_side(floor, reverse):
    doc = ezdxf.new()
    m = doc.modelspace()
    pipe(m, (-1000, 0), (1000, 0))
    pipe(m, (0, -200), (-500, -200))
    junction(m, lambda x, y: (x, y))
    for i, point in enumerate([(1000, 0), (-1000, 0), (-500, -200)]):
        name = ("ODU" if i == int(reverse) else "IDU") + f"-{i}"
        doc.blocks.new(name).add_point((0, 0))
        m.add_blockref(name, point, dxfattribs={"layer": "U"})
    g = graph(doc, floor)
    root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
    assert cg._hold_reason(g, *g.component(root)) == ("CONFLICT" if reverse else None)



def test_selected_branch_end_remains_available_for_manual_assignment():
    from .test_cad_sheets import plans

    doc = plans()
    m = doc.modelspace()
    pipe(m, (300, 1000), (1800, 1000))
    pipe(m, (900, 800), (200, 800))
    junction(m, lambda x, y: (x+900, y+1000))
    hints = {"units": [{"x": 900, "y": 800, "kind": "INDOOR"}]}
    result = cg.build(doc, ROLES, {"layerRoles": ROLES, "pipingMode": "NEW_ROUTE", "topologyHints": hints})
    assert result["stats"]["unmatchedUnitHints"] == 0
    assert any(n["kind"] == "INDOOR" and (n["x"], n["y"]) == (900, 800)
               for s in result["systems"] for n in s["graph"]["nodes"])


@pytest.mark.parametrize("scale", [1, 1000])
def test_manual_link_to_short_pipe_keeps_junction_at_other_end(scale):
    doc = ezdxf.new()
    m = doc.modelspace()

    def xy(x, y):
        return x/scale, y/scale

    a, b = xy(-250, -200), xy(-250, -560)
    pipe(m, xy(-1000, 0), xy(1000, 0))
    pipe(m, xy(0, -200), a)
    pipe(m, b, xy(-250, -1200))
    junction(m, xy)
    reader = cg._Reader(doc, ROLES, {FRAME: "1층"}, (FRAME,))
    reader.manual_points = (a, b)
    g = cg._Graph(reader, scale)
    link = {"from": (-250, -200), "to": (-250, -560), "floors": 0}
    assert cg._link_hints(g, [link], 500/scale, scale) == 0
    branch, = [v for v in g.kind if g.kind[v] == "BRANCH"]
    assert len(g.adj[branch]) == 3
    assert len(g.component(branch)[1]) == 5


def test_manual_junction_does_not_disconnect_next_branch():
    doc = ezdxf.new()
    m = doc.modelspace()
    pipe(m, (-1000, 0), (2000, 0))
    junction(m, lambda x, y: (1.3*x-390, -1.3*y))
    pipe(m, (-390, 260), (-1000, 260))
    junction(m, lambda x, y: (x+400, y))
    pipe(m, (400, -200), (-1000, -200))
    reader = cg._Reader(doc, ROLES, {FRAME: "옥상"}, (FRAME,))
    reader.manual_points = [(0, 0)]
    g = cg._Graph(reader, 1)
    assert len(g.r.junctions) == 2


def test_unattached_hp_unit_does_not_snap_to_an_unrelated_shape():
    doc = ezdxf.new()
    m = doc.modelspace()
    doc.blocks.new("12HP").add_lwpolyline([(0, -250), (1000, -250), (1000, 250), (0, 250)], close=True)
    m.add_blockref("12HP", (0, 0), dxfattribs={"layer": "U"})
    m.add_lwpolyline([(-20, -250), (1000, -250), (1000, 250), (-20, 250)], close=True, dxfattribs={"layer": "U"})
    pipe(m, (-500, 0), (-11, 0))
    g = graph(doc)
    assert set(g.kind.values()) == {"OPEN"}



@pytest.mark.parametrize("click", ["root", "junction"])
def test_outdoor_click_replaces_automatic_link(click):
    g = linked(manual=[(300, 0)] if click == "junction" else [(-1000, 0)])
    cg.cad_plan_links.connect(g)
    root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
    u, v, _ = g.edges[next(iter(g.auto_risers))]
    start = g.at[root] if click == "root" else g.module_ports[root][0]
    assert cg._link_hints(g, [{"from": start, "to": g.at[v], "floors": -3}], 500) == 0
    assert cg._hold_reason(g, *g.component(root)) is None and not g.auto_risers
    assert set(g.edges[next(iter(g.directed_risers))][:2]) == {u, v}


@pytest.mark.parametrize("manual", [False, True])
def test_confirmed_assembly_with_no_floor_table(manual):
    doc = ezdxf.new()
    m = doc.modelspace()
    name = "12HP" if manual else "ODU"
    doc.blocks.new(name).add_lwpolyline([(0, -300), (0, 100), (-300, 100), (-300, -300)], close=True)
    m.add_blockref(name, (-1000, 0), dxfattribs={"layer": "U"})
    junction(m, lambda x, y: (x, y))
    pipe(m, (-1000, 0), (1000, 0))
    pipe(m, (-1000, -200), (0, -200))
    doc.blocks.new("IDU").add_point((0, 0))
    m.add_blockref("IDU", (1000, 0), dxfattribs={"layer": "U"})
    g = graph(doc)
    if manual:
        assert cg._unit_hints(g, [{"x": -1000, "y": 0, "kind": "OUTDOOR"}], 500) == 0
    cg.cad_plan_links.connect(g)
    root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
    assert cg._hold_reason(g, *g.component(root)) is None and len(g.module_feeds) == 1


def test_hp_nearby_does_not_hide_exact_unit_contact():
    doc = ezdxf.new()
    m = doc.modelspace()
    for name, x in [("IDU-1", -550), ("12HP", 0)]:
        doc.blocks.new(name).add_lwpolyline([(0, -250), (500, -250), (500, 250), (0, 250)], close=True)
        m.add_blockref(name, (x, 0), dxfattribs={"layer": "U"})
    pipe(m, (-50, 0), (-50, 1000))
    assert graph(doc).kind.get(("n", 0)) == "INDOOR"


def test_conflicting_kinds_cannot_confirm_a_roof_unit():
    g = linked()
    i, = g.r.hp_units
    g.r.nodes[i].clues.update(["INDOOR", "OUTDOOR"])
    cg.cad_plan_links.connect(g)
    assert not g.auto_risers and not g.module_feeds
    assert g.kind["n", i] == "UNIT"
