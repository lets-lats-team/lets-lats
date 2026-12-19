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


@pytest.mark.parametrize("scale", [1, 1000])
def test_pending_unit_blocks_stale_hints_but_keeps_adjacent_open_end(scale):
    doc = ezdxf.new()
    m = doc.modelspace()
    block = doc.blocks.new("device")
    block.add_point((100/scale, 0))
    unit = m.add_blockref("device", (0, -100/scale), dxfattribs={"layer": "X", "rotation": 90})
    unit.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR")])
    pipe(m, (-1500/scale, 0), (0, 0))
    pipe(m, (300/scale, 0), (1800/scale, 0))
    roles = {**ROLES, "X": "UNKNOWN"}
    g = cg._Graph(cg._Reader(doc, roles, protect_units=True), scale)
    pending, = [v for v in g.kind if g.kind[v] == "PENDING_UNIT"]
    component = g.component(pending)
    assert cg._hold_reason(g, *component) == "DISCONNECTED"
    assert {t["kind"] for t in cg._geometry(g, *component)["terminals"]} == {"OPEN", "PENDING_UNIT"}
    for x in (0, 150):
        assert cg._unit_hints(g, [{"x": x, "y": 0, "kind": "INDOOR"}], 500/scale, scale) == 1
        assert cg._link_hints(g, [{"from": [x, 0], "to": [-1500, 0]}], 500/scale, scale) == 1
    assert cg._link_hints(g, [{"from": [300, 0], "to": [-1500, 0]}], 500/scale, scale) == 0


@pytest.mark.parametrize("mode,role,other,expected", [
    ("NEW_ROUTE", "UNKNOWN", "", 1), ("NEW_ROUTE", "ANNOTATION", "", 0),
    ("REUSE_PIPE", "UNKNOWN", "", 0), ("NEW_ROUTE", "UNKNOWN", "LATS_ODUTEMPERATURE", 0),
])
def test_pending_unit_requires_unassigned_role_and_no_conflict(mode, role, other, expected):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    m = doc.modelspace()
    doc.blocks.new("device").add_point((0, 0))
    unit = m.add_blockref("device", (0, 0), dxfattribs={"layer": "X"})
    unit.set_xdata("LATS_IDUEXDATA", [(1070, 1)])
    if other:
        unit.set_xdata(other, [(1070, 1)])
    for x in (0, 1000, 2000):
        pipe(m, (x, 0), (x+1000, 0))
    roles = {**ROLES, "X": role}
    result = cg.build(doc, roles, {"layerRoles": roles, "pipingMode": mode})
    kinds = [t["kind"] for s in result["systems"] for t in s["graph"]["terminals"]]
    assert kinds.count("PENDING_UNIT") == expected
    assert kinds.count("OPEN") == 2-expected


def test_nested_pending_contact():
    doc = ezdxf.new()
    doc.blocks.new("device").add_point((50, 0))
    unit = doc.blocks.new("wrapper").add_blockref("device", (50, 0), dxfattribs={"layer": "X"})
    unit.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR")])
    doc.modelspace().add_blockref("wrapper", (900, 0))
    pipe(doc.modelspace(), (0, 0), (1000, 0))
    g = cg._Graph(cg._Reader(doc, ROLES, protect_units=True), 1)
    assert [g.at[v] for v in g.kind if g.kind[v] == "PENDING_UNIT"] == [(1000, 0)]


def test_short_fragment_protects_single_outline_before_manual_link(monkeypatch):
    doc = ezdxf.new()
    m = doc.modelspace()
    roles = {**ROLES, "X": "UNKNOWN"}
    inp = {"pipingMode": "NEW_ROUTE", "layerRoles": roles, "unit": "MM"}
    monkeypatch.setattr(cg.cad_sheets, "select_plans", lambda *_: ({FRAME: "1층"}, (FRAME,)))
    for symbol in ("4WAY", "20HP"):
        doc.blocks.new(symbol).add_circle((0, 0), 50)
        m.add_blockref(symbol, (3000, 3000), dxfattribs={"layer": "X"})
    for y, size in ((-2000, 900), (0, 900), (2000, 160)):
        m.add_lwpolyline([(0,y), (size,y), (size,y+size), (0,y+size)], close=True, dxfattribs={"layer": "X"})
        pipe(m, (-1500, y+size/2), (0, y+size/2))
    doc.blocks.new("ODU").add_point((0, 0))
    m.add_blockref("ODU", (-4000, 2080), dxfattribs={"layer": "U"})
    pipe(m, (-4000, 2080), (-1860, 2080))
    before = cg.build(doc, roles, inp)
    assert len(before["systems"]) == 4
    for x, unmatched in ((0, 1), (-1500, 0)):
        hints = {"links": [{"from": [-1860, 2080], "to": [x, 2080], "floors": 0}]}
        after = cg.build(doc, roles, dict(inp, topologyHints=hints))
        assert after["stats"]["unmatchedLinkHints"] == unmatched and not after["stats"]["trees"]
        assert [t["kind"] for s in after["systems"] for t in s["graph"]["terminals"]
                if t["x"] == 0 and t["y"] == 2080] == ["PENDING_UNIT"]
    for size in (200, 240):
        m.add_lwpolyline([(-1500, 1980), (-1500-size, 1980), (-1500-size, 1980+size), (-1500, 1980+size)],
                         close=True, dxfattribs={"layer": "X"})
    ambiguous = cg.build(doc, roles, inp)
    assert len(ambiguous["systems"]) == 3
    assert not any(t["x"] == -1500 and t["y"] == 2080 for s in ambiguous["systems"] for t in s["graph"]["terminals"])


@pytest.mark.parametrize("name,offset,expected", [
    ("4WAY", 1, 2), ("4WAY", 1.1, 0), ("4WAY", -200, 0), ("4WAY 밸브", 0, 0), ("기호", 0, 0),
    ("outside", 0, 0), ("4WAY 20HP", 0, 0), ("overlap", 0, 0),
    ("single", 0, 0), ("multiple", 0, 2),
])
def test_pending_outlines_need_equipment_clues_and_repeated_edge_contact(name, offset, expected):
    doc = ezdxf.new()
    m = doc.modelspace()
    pos = (7000, 7000) if name == "outside" else (3000, 3000)
    form = "4WAY" if name in ("outside", "overlap", "single", "multiple") else name
    symbols = [form, "IDU" if name == "4WAY 20HP" else "20HP"]
    if name == "multiple":
        symbols.append("12HP")
    for symbol in symbols:
        doc.blocks.new(symbol).add_circle((0, 0), 50)
        at = (7000, 7000) if symbol == form and name in ("single", "multiple") else pos
        m.add_blockref(symbol, at, dxfattribs={"layer": "X"})
    if name == "overlap":
        m.add_lwpolyline([(0,300), (600,300), (600,1500), (0,1500)], close=True, dxfattribs={"layer": "X"})
        pipe(m, (-1500, 1300), (0, 1300))
    for y in (0, 2000):
        m.add_lwpolyline([(0,y), (900,y), (900,y+900), (0,y+900)], close=True, dxfattribs={"layer": "X"})
        pipe(m, (-1500, y+450), (-offset, y+450))
    reader = cg._Reader(doc, {**ROLES, "X": "UNKNOWN"}, {FRAME: "1층"}, (FRAME,), protect_units=True)
    g = cg._Graph(reader, 1)
    assert list(g.kind.values()).count("PENDING_UNIT") == expected
    assert list(g.kind.values()).count("OPEN") == (6 if name == "overlap" else 4)-expected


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


def linked(case="", level="옥상", manual=(), offset=0, inner=10, gap=None):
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
    block.add_line((-inner, -300), (-inner, 100))
    m.add_blockref(block.name, (-1000, 0), dxfattribs={"layer": "U"})
    if case == "split":
        junction(m, lambda x, y: (-x, y))
        pipe(m, (0, -200), (500, -200))
        doc.blocks.new("IDU-2").add_point((0, 0))
        m.add_blockref("IDU-2", (500, -200), dxfattribs={"layer": "U"})
    else:
        junction(m, lambda x, y: (x, y))
        pipe(m, (0, -200), ({"gap": -989, "inside": -1010}.get(case, -1000+offset), -200))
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
    if gap is None:
        pipe(m, (1000, 24000), (3000, 24000))
    else:
        pipe(m, (1000, 24000), (1800, 24000))
        pipe(m, (1800+gap, 24000), (3000, 24000))
    doc.blocks.new("IDU").add_point((0, 0))
    m.add_blockref("IDU", (3000, 24000), dxfattribs={"layer": "U"})
    reader = cg._Reader(doc, ROLES, frames, tuple(frames))
    reader.manual_points = manual
    return cg._Graph(reader, 1)


@pytest.mark.parametrize("depth,inner,connected", [(3.5, 3.5000253, True), (5, 5, True), (5.01, 5.01, False), (4, 9, False)])
def test_crossing_requires_both_real_edges(depth, inner, connected):
    g = linked(offset=-depth, inner=inner)
    cg.cad_plan_links.connect(g)
    assert bool(g.auto_risers) == connected
    assert not g.suggestions


@pytest.mark.parametrize("scale,angle", [(1, 90), (1000, 37)])
@pytest.mark.parametrize("case", ["gap", "crossing", "neighbor", "oblique"])
def test_contact_uses_real_block_face_after_transform(scale, angle, case):
    doc = ezdxf.new()
    m = doc.modelspace()
    block = doc.blocks.new("12HP")
    for x in (0, 3.5, 500):
        block.add_line((x, -400), (x, 400))
    insert = m.add_blockref(block.name, (0, 0), dxfattribs={
        "layer": "U", "rotation": angle, "xscale": 1/scale, "yscale": 1/scale,
    })

    def at(x, y):
        return insert.matrix44().transform((x, y, 0))

    pipe(m, at(-900, 200), at(0, 200))
    pipe(m, at(-900, -150 if case == "oblique" else -200), at(3.5 if case == "crossing" else -11, -200))
    if case == "neighbor":
        m.add_blockref(block.name, at(-14, -200), dxfattribs={
            "layer": "U", "rotation": angle, "xscale": 1/scale, "yscale": 1/scale,
        })
    g = graph(doc, scale=scale)
    root = ("n", 0)
    opened = [v for v in g.kind if g.kind[v] == "OPEN" and math.dist(g.at[v], tuple(at(-11, -200))[:2]) < 20/scale]
    assert len(opened) == 1
    pairs = cg.cad_connections.contacts(g, root, opened)
    if case == "gap":
        assert len(pairs) == 1 and math.dist(*pairs[0])*scale == pytest.approx(11)
    elif case == "crossing":
        assert pairs == []
    else:
        assert pairs is None


def test_confirmation_is_all_or_nothing():
    g = linked()
    pairs = [((0, 0), (0, 11)), ((100, 0), (100, 11))]
    assert not cg.cad_connections.confirm(g, 0, "CONTACT", pairs)
    a, b = g.suggestions[0]
    for rows in ([a], [a, a], [a, b, b], [a, dict(b, to=[100, 12])]):
        g.confirmations = rows
        assert not cg.cad_connections.confirm(g, 0, "CONTACT", pairs)
        assert g.confirmations == rows
    g.confirmations = [dict(b, fromLabel="배관 B"), a]
    assert cg.cad_connections.confirm(g, 0, "CONTACT", pairs)
    assert not g.confirmations


@pytest.mark.parametrize("distance,offered", [(11, True), (15, True), (15.01, False)])
def test_outdoor_gap_needs_confirmation(distance, offered):
    g = linked(offset=distance)
    cg.cad_plan_links.connect(g)
    assert not g.auto_risers and bool(g.suggestions) == offered
    if offered:
        rows, = g.suggestions.values()
        fresh = linked(offset=distance)
        fresh.confirmations = rows.copy()
        cg.cad_plan_links.connect(fresh)
        assert fresh.auto_risers and not fresh.confirmations
        root, = [v for v in fresh.kind if fresh.kind[v] == "OUTDOOR"]
        seg, = cg._tree(fresh, fresh.r, root, {}, {}, 0.001, 3)[2]
        assert seg["lengthM"] is None and seg["heightDiffM"] == -6
        assert seg["outdoorAssembly"]["feeds"]


@pytest.mark.parametrize("gap,offered", [(360, True), (500, True), (500.01, False)])
def test_floor_gap_preserves_original_pipes(gap, offered):
    g = linked(gap=gap)
    cg.cad_plan_links.connect(g)
    cg.cad_connections.gaps(g, offer=False)
    assert not g.suggestions
    cg.cad_connections.gaps(g)
    assert bool(g.suggestions) == offered
    if offered:
        rows, = g.suggestions.values()
        g.confirmations = rows.copy()
        cg.cad_connections.gaps(g, offer=False)
        assert not g.confirmations
        root, = [v for v in g.kind if g.kind[v] == "OUTDOOR"]
        assert cg._hold_reason(g, *g.component(root)) is None
        seg, = cg._tree(g, g.r, root, {}, {}, 0.001, 3)[2]
        assert seg["lengthM"] is None
        assert sum(cg.length_units(p.points) for p in g.r.pipes) == pytest.approx(5000-gap)


@pytest.mark.parametrize("case,expected", [
    ("clear", 1), ("two_sources", 0), ("obstacle", 0), ("other_layer", 1), ("crossing", 0),
    ("ambiguous", 0), ("pending", 0), ("reverse", 0),
])
def test_only_unambiguous_gap_between_equipment_and_supply(case, expected):
    doc = ezdxf.new()
    m = doc.modelspace()
    for name, pos in (("ODU", (0, 0)), ("IDU", (1800, 1000))):
        doc.blocks.new(name).add_point((0, 0))
        m.add_blockref(name, pos, dxfattribs={"layer": "U"})
    pipe(m, (0, 0), (600, 0))
    pipe(m, (960, 0), (1800, 0))
    pipe(m, (1800, 0), (1800, 1000))
    if case == "two_sources":
        pipe(m, (1800, 0), (2600, 0))
        pipe(m, (2960, 0), (3600, 0))
        m.add_blockref("ODU", (3600, 0), dxfattribs={"layer": "U"})
    if case == "obstacle":
        doc.blocks.new("12HP").add_lwpolyline([(-80, -80), (80, -80), (80, 80), (-80, 80)], close=True)
        m.add_blockref("12HP", (780, 0), dxfattribs={"layer": "U"})
    if case in ("other_layer", "ambiguous", "crossing", "pending"):
        e = pipe(m, (780, -800 if case == "crossing" else 260), (780, 1000))
        if case == "other_layer":
            e.dxf.layer = "P2"
        if case == "pending":
            doc.blocks.new("device").add_point((0, 0))
            unit = m.add_blockref("device", (780, 260), dxfattribs={"layer": "X"})
            unit.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, "INDOOR")])
    if case == "reverse":
        m.query("LINE").first.dxf.start = (800, 0)
        pipe(m, (0, 0), (0, -800))
        pipe(m, (0, -800), (800, -800))
        pipe(m, (800, -800), (800, 0))
    reader = cg._Reader(doc, {**ROLES, "P2": "REFRIGERANT_PIPE"}, {FRAME: "1층"}, (FRAME,), protect_units=True)
    g = cg._Graph(reader, 1)
    if case == "pending":
        assert "PENDING_UNIT" in g.kind.values()
    cg.cad_connections.gaps(g)
    assert len(g.suggestions) == expected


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
