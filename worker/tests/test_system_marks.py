"""계통 이름표와 배관 근거의 판정을 확인한다."""

import ezdxf
import pytest

from worker import cad_graph as cg, cad_mark_roles, cad_system_marks as sm
from worker.cad_text import Label


def label(text, x, y, handle=None):
    return Label(handle or text, "", "TEXT", "ANNOTATION", x, y, 100, text, "OTHER")


def stack(name, kind, cap, x, y, quantity=None):
    result = [label(name, x, y+170), label(kind, x, y), label(cap, x, y-210)]
    if quantity:
        result.append(label(quantity, x+350, y-110))
    return result


def test_stack_quantity_and_sheet_boundary():
    labels = stack("A-3", "IAC", "8.3", 500, 500, "x4EA")
    labels += stack("A-3", "OAC", "52", 1500, 500)
    indoor, = sm.stacked_marks(labels, (0, 0, 1000, 1000))
    assert (indoor.name, indoor.kind, indoor.capacity, indoor.quantity) == ("A-3", "INDOOR", 8.3, 4)
    assert indoor.direct_name_capacity
    assert len(sm.stacked_marks(labels, (1000, 0, 2000, 1000))) == 1
    assert not sm.stacked_marks([label("3", 500, 500), label("52", 500, 290)], (0, 0, 1000, 1000))


def test_filled_name_is_not_independent_original_evidence():
    blank = sm.Mark("", "INDOOR", 6, 1, (500, 500), 100, ("A",), direct_name_capacity=True)
    root = sm.Mark("20HP", "OUTDOOR", 20, 1, (1000, 500), 100, ("B",), direct_name_capacity=True)
    filled, = sm._plan_names([blank], {"20HP": [root]})
    assert filled.name == "20HP" and not filled.direct_name_capacity


def test_overlapping_marks_count_once_and_conflicting_names_are_held():
    box = (0, 0, 1000, 1000)
    texts = stack("A-1", "IAC", "6", 500, 500)
    duplicate = [label(t.text, t.x, t.y, "copy-" + t.handle) for t in texts]
    assert len(sm.stacked_marks(texts + duplicate, box)) == 1
    assert not sm.stacked_marks(texts + duplicate + [label("A-2", 500, 670)], box)


def test_center_aligned_text_uses_the_alignment_point():
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new()
    for cell in stack("A-1", "IAC", "6", 500, 500):
        entity = doc.modelspace().add_text(cell.text, height=cell.height)
        entity.set_placement((cell.x, cell.y), align=TextEntityAlignment.MIDDLE_CENTER)
        entity.dxf.insert = (10000, 10000)
    mark, = sm.stacked_marks(sm._labels(cg._Reader(doc, {}), []), (0, 0, 1000, 1000))
    assert mark.at == (500, 500) and mark.name == "A-1"


def test_reused_floor_numbers_are_compared_in_separate_sheet_rows(monkeypatch):
    doc = ezdxf.new()
    first, second = (0, 0, 1000, 1000), (0, 2000, 1000, 3000)
    first_roof, second_roof = (1200, 0, 2200, 1000), (1200, 2000, 2200, 3000)
    first_diagram, second_diagram = (2400, 0, 3400, 1000), (2400, 2000, 3400, 3000)
    frames = {first: "1층", first_roof: "옥상", second: "1층", second_roof: "옥상"}
    reader = cg._Reader(doc, {}, frames, (*frames, first_diagram, second_diagram))
    compared = []
    monkeypatch.setattr(sm, "_connect_plans", lambda g, labels, attrs, hints, kinds, powers, frames, borders, marks, auto:
                        compared.append((set(frames), set(borders))))
    sm.connect(cg._Graph(reader, 1), [], {}, {})
    assert compared == [({first, first_roof}, {first, first_roof, first_diagram}),
                        ({second, second_roof}, {second, second_roof, second_diagram})]


def test_diagram_network_preserves_model_types_attributes_and_sheet_scope(monkeypatch):
    doc = ezdxf.new()
    first, other = (0, 0, 1000, 1000), (0, 2000, 1000, 3000)
    reader = cg._Reader(doc, {}, {}, (first, other))
    models = {"EQUIPMENT": {"INDOOR"}}
    attributes = [sm.Mark("A-1", "INDOOR", 6.0, 1, (500, 500), 100, ("A",))]
    calls = []
    def infer(reader, labels, unit, model_kinds, powers, attribute_marks):
        calls.append((reader.borders, model_kinds, attribute_marks))
        return {}, {}
    monkeypatch.setattr(cad_mark_roles, "infer", infer)
    sm._diagram_networks(cg._Graph(reader, 1), [label("냉난방배관계통도", 500, 100)], models, {}, [first], attributes)
    assert calls == [([first], models, attributes)]


def test_control_diagram_on_same_sheet_is_excluded():
    box = (0, 0, 10000, 6000)
    texts = [label("배관계통도-1", 2500, 100), label("제어계통도-1", 7500, 100)]
    texts += stack("1F-1", "IAC", "6", 2500, 2000)
    texts += stack("1F-1", "IAC", "6", 7500, 2000)
    region, = sm._diagram_regions([box], texts)
    mark, = sm.stacked_marks(texts, region)
    assert mark.at == (2500, 2000)


def test_stacked_diagram_titles_at_panel_top_are_split_even_with_spaces():
    box = (0, 0, 10000, 6000)
    texts = [label("배 관 계 통 도-1", 500, 5600), label("제 어 계 통 도-1", 500, 2800)]
    texts += stack("A-1", "IAC", "6", 5000, 4500)
    texts += stack("A-1", "IAC", "6", 5000, 1800)
    region, = sm._diagram_regions([box], texts)
    mark, = sm.stacked_marks(texts, region)
    assert mark.at == (5000, 4500)


@pytest.mark.parametrize("infer_error", [False, True])
def test_confirmed_plan_does_not_count_diagram_units_when_no_pipe_role(monkeypatch, infer_error):
    doc = ezdxf.new(units=4)
    block = doc.blocks.new("IDU")
    block.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True)
    m = doc.modelspace()
    plan, diagram = (0, 0, 5000, 5000), (6000, 0, 11000, 5000)
    for x in (2000, 8000):
        unit = m.add_blockref("IDU", (x, 2500), dxfattribs={"layer": "U"})
        unit.add_attrib("MNAME", "AM060CN2DBH1", (x, 2500))
    monkeypatch.setattr(cg.cad_sheets, "select_plans", lambda *_: (
        {plan: "1층"}, (plan, diagram), {plan: "newPlan", diagram: "diagram"}))
    if infer_error:
        def fail(*_):
            raise ValueError("invalid geometry")
        monkeypatch.setattr(cad_mark_roles, "infer", fail)
    roles = {"U": "UNIT_LABEL"}
    graph = cg.build(doc, roles, {"layerRoles": roles, "pipingMode": "NEW_ROUTE"})
    assert graph["stats"]["indoorUnits"] == 1


def test_number_in_fitting_symbol_is_not_equipment_number():
    doc = ezdxf.new()
    m = doc.modelspace()
    m.add_circle((500, 900), 100, dxfattribs={"layer": "TEXT"})
    m.add_circle((1200, 900), 100, dxfattribs={"layer": "TEXT"})
    text = [label("1", 500, 900), label("2", 1200, 900),
            label("6HP", 500, 700), label("EHP", 500, 500)]
    result, = sm._numbered_ehp(cg._Reader(doc, {}), text, (0, 0, 2000, 2000), {6: {"INDOOR"}})
    assert result.name == "1"


def test_ehp_nameplate_with_polygon_number_confirms_connected_outlines():
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    plan, diagram = (0, 0, 10000, 5000), (11000, 0, 21000, 5000)
    bodies = []
    for x in (2000, 6000):
        bodies.append(m.add_lwpolyline([(x-450, 2550), (x+450, 2550), (x+450, 3450), (x-450, 3450)],
                                        close=True, dxfattribs={"layer": "mixed"}))
        m.add_line((x+450, 3000), (x+1500, 3000), dxfattribs={"layer": "P"})
    for x, cap in ((2000, 6), (6000, 6), (13000, 6), (15000, 6), (18000, 12)):
        for text, y in (("EHP", 1300), (f"{cap}HP", 1470), ("1", 1730)):
            m.add_text(text, height=100).set_placement((x, y))
        polygon = [(x-100, 1730), (x-50, 1644), (x+50, 1644), (x+100, 1730), (x+50, 1816), (x-50, 1816)]
        m.add_lwpolyline(polygon, close=True)
    m.add_text("냉난방 배관 계통도", height=100).set_placement((13000, 200))
    reader = cg._Reader(doc, {"mixed": "UNKNOWN", "P": "REFRIGERANT_PIPE"}, {plan: "1층"}, (plan, diagram))
    roles, units = cad_mark_roles.infer(reader, [], 1, powers={6: {"INDOOR"}, 12: {"OUTDOOR"}})
    assert all(roles[body.dxf.handle] == "UNIT_LABEL" for body in bodies)
    assert all(units[body.dxf.handle].name == "1" for body in bodies)


@pytest.mark.parametrize("votes, expected", [
    ({"name": "1", "plan": "2", "diagram": "2"}, "2"),
    ({"name": "1", "plan": "2"}, None),
    ({"name": "1", "plan": "2", "diagram": "2", "schedule": "3"}, None),
    ({"name": "1"}, None),
])
def test_conflicting_evidence_needs_two_independent_sources(votes, expected):
    assert sm.consensus(votes) == expected


def test_a_wrong_number_needs_the_connected_diagram_inventory():
    marks = [sm.Mark(name, "INDOOR", 6.0, 1, (0, i), 100, (str(i),))
             for i, name in enumerate(("2", "2", "1"))]
    signature = sm._signature(marks)
    assert sm._correct_name(marks, 3, {signature: {"2"}})[0] == "2"
    assert sm._correct_name(marks, 3, {signature: {"1", "2"}}) is None
    assert sm._correct_name(marks, 3, {}) is None


def test_wrong_repeated_number_is_corrected_by_diagram_and_capacity_ratio():
    marks = [sm.Mark(name, "INDOOR", 6.0, 1, (0,i),100,(str(i),))
             for i,name in enumerate(("2","2","2","2","1","1","1"))]
    diagram = {"2": [*marks, sm.Mark("2","OUTDOOR",45,1,(0,1000),100,("root",))]}
    ratios = {"2": (45,93.3,.1)}
    assert sm._correct_name(marks, 7, {}, diagram, ratios)[0] == "2"
    assert sm._correct_name(marks, 7, {}, diagram, {"2": (45,92.0,.1)}) is None


def test_zoned_ports_require_exact_contacts_and_consistent_capacity():
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    for name in ("ODU","IDU"):
        block = doc.blocks.new(name)
        block.add_lwpolyline([(-200,-200),(200,-200),(200,200),(-200,200)],close=True)
        block.add_point((0,0))
    doc.blocks.new("port").add_circle((0,0),50)
    plan,roof = (0,0,10000,5000),(11000,0,21000,5000)
    frames = {plan:"1층",roof:"옥상"}
    tags = {plan:[],roof:[]}
    labels = []
    for i,hp in ((1,14),(2,12)):
        x = 3000*i
        m.add_blockref("IDU",(x,3000),dxfattribs={"layer":"U"})
        m.add_blockref("ODU",(11000+x,3000),dxfattribs={"layer":"U"})
        for a in (x,11000+x):
            m.add_line((a,3000),(a,2000),dxfattribs={"layer":"P"})
            p=m.add_blockref("port",(a,2000))
            p.add_attrib("number",f"P{i}",(a,2000))
        zone=m.add_lwpolyline([(x-800,2200),(x+800,2200),(x+800,3800),(x-800,3800)],close=True,
                              dxfattribs={"layer":"TEXT"})
        labels.append(label(f"A{i}_{hp}HP",x,3600))
        tags[plan].append(sm.Mark(f"A{i}","INDOOR",6,1,(x,3500),100,(f"id{i}",)))
        tags[roof].append(sm.Mark(str(i),"OUTDOOR",hp*10,1,(11000+x,3500),100,(f"od{i}",)))
    roles={"U":"UNIT_LABEL","P":"REFRIGERANT_PIPE"}
    def graph():
        return cg._Graph(cg._Reader(doc,roles,frames,tuple(frames)),1)
    g=graph()
    sm._connect_zoned_ports(g,labels,frames,tags,{},lambda v:None,{},True)
    assert len(g.name_links)==2
    assert {link["floors"] for link in g.name_links.values()}=={-1}
    assert all("입상 P" in link["reason"] for link in g.name_links.values())
    g=graph()
    tags[roof][0]=sm.replace(tags[roof][0],capacity=150)
    sm._connect_zoned_ports(g,labels,frames,tags,{},lambda v:None,{},True)
    assert not g.name_links
    tags[roof][0]=sm.replace(tags[roof][0],capacity=140)
    extra = m.add_blockref("IDU", (3500,3000), dxfattribs={"layer":"U"})
    g=graph()
    sm._connect_zoned_ports(g,labels,frames,tags,{},lambda v:None,{},True)
    assert not g.name_links
    assert any(node.handle == extra.dxf.handle and ("n",i) in g.kind for i,node in enumerate(g.r.nodes))


@pytest.mark.parametrize("incomplete", [False, True])
def test_ehp_assembly_keeps_common_run_and_manual_outlet(incomplete):
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    for y in (1000,3000):
        m.add_line((0,y-100),(0,y+100),dxfattribs={"layer":"U"})
    for a,b in (((0,1000),(1000,1000)),((1000,1000),(1000,2000)),
                ((0,3000),(1000,3000)),((1000,3000),(1000,2000))):
        m.add_line(a,b,dxfattribs={"layer":"P"})
    common = [m.add_line(a,b,dxfattribs={"layer":"P"}) for a,b in
              (((1000,2000),(2000,2000)),((2000,2000),(2000,2500)))]
    if incomplete:
        m.add_line((1000,1000),(0,1500),dxfattribs={"layer":"P"})
    label_entity = m.add_text("EHP", height=100).set_placement((0,2000))
    m.add_line((6000,1000),(7000,1000),dxfattribs={"layer":"P"})
    roof,plan = (-500,0,4000,4000),(5000,0,8000,4000)
    frames = {roof:"옥상",plan:"1층"}
    reader = cg._Reader(doc, {"U":"UNKNOWN","P":"REFRIGERANT_PIPE"}, frames, tuple(frames))
    g = cg._Graph(reader, 1)
    mark = sm.Mark("1","OUTDOOR",40,1,(0,2000),100,(label_entity.dxf.handle,))
    sm._ehp_assemblies(g, frames, {roof:[mark],plan:[]}, {"1":[mark]}, {})
    root, = [v for v in g.kind if g.kind[v]=="OUTDOOR"]
    outlet = cg._outdoor_end(g,root)
    assert g.at[outlet] == (2000,2500)
    if not incomplete:
        _, edges = g.component(root)
        handles = {reader.pipes[g.edges[e][2][1]].handle for e in edges}
        assert handles == {entity.dxf.handle for entity in common}
    else:
        assert cg._link_hints(g,[{"from":list(g.at[root]),"to":[6000,1000],"floors":-1}],500) == 0
        assert cg._hold_reason(g,*g.component(root)) == "DISCONNECTED"


@pytest.mark.parametrize("manual_unit", [False, True])
def test_fitting_ports_on_continuous_trunk_connect_the_side_pipe(monkeypatch, manual_unit):
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    for kind in ("ODU","IDU"):
        doc.blocks.new(kind).add_point((0,0))
    fitting=doc.blocks.new("branch")
    for point in ((-100,0),(100,0),(0,100)):
        fitting.add_point(point)
    for block,point in (("ODU",(1000,2000)),("IDU",(5000,2000)),("IDU",(3000,4000))):
        m.add_blockref(block,point,dxfattribs={"layer":"U"})
    m.add_blockref("branch",(3000,2000),dxfattribs={"layer":"B"})
    m.add_line((1000,2000),(5000,2000),dxfattribs={"layer":"P"})
    m.add_line((3000,2100),(3000,4000),dxfattribs={"layer":"P"})
    box=(0,0,6000,5000)
    roles={"U":"UNIT_LABEL","B":"BRANCH_FITTING","P":"REFRIGERANT_PIPE"}
    if manual_unit:
        doc.blocks.new("untyped").add_point((0,0))
        selected=m.add_blockref("untyped",(3000,2400),dxfattribs={"layer":"U"})
        monkeypatch.setattr(cg.cad_sheets, "select_plans", lambda *_: ({box:"1층"}, (box,)))
        result=cg.build(doc,roles,{"layerRoles":roles,"unit":"MM","pipingMode":"NEW_ROUTE",
                                 "topologyHints":{"units":[{"x":3000,"y":2400,"kind":"INDOOR"}]}})
        assert result["stats"]["trees"]==1 and result["stats"]["unmatchedUnitHints"]==0
        assert any(node["kind"]=="INDOOR" and node["handle"]==selected.dxf.handle
                   for system in result["systems"] for node in system["graph"]["nodes"])
        return
    reader=cg._Reader(doc,roles,{box:"1층"},(box,))
    graph=cg._Graph(reader,1)
    root=next(v for v in graph.kind if graph.kind[v]=="OUTDOOR")
    vertices,edges=graph.component(root)
    assert sum(graph.kind[v]=="INDOOR" for v in vertices)==2
    assert cg._hold_reason(graph,vertices,edges) is None


def test_nested_outdoor_module_contact_is_read_in_confirmed_plan():
    doc=ezdxf.new(units=4)
    leaf=doc.blocks.new("module")
    leaf.add_point((0,0))
    middle=doc.blocks.new("assembly")
    middle.add_blockref("module",(100,0))
    outdoor=doc.blocks.new("ODU")
    outdoor.add_point((0,0))
    outdoor.add_blockref("assembly",(100,0))
    doc.blocks.new("IDU").add_point((0,0))
    m=doc.modelspace()
    m.add_blockref("ODU",(1000,2000),dxfattribs={"layer":"U"})
    m.add_blockref("IDU",(4000,2000),dxfattribs={"layer":"U"})
    m.add_line((1200,2000),(4000,2000),dxfattribs={"layer":"P"})
    box=(0,0,5000,5000)
    reader=cg._Reader(doc,{"U":"UNIT_LABEL","P":"REFRIGERANT_PIPE"},{box:"1층"},(box,))
    graph=cg._Graph(reader,1)
    root=next(v for v in graph.kind if graph.kind[v]=="OUTDOOR")
    vertices,edges=graph.component(root)
    assert cg._hold_reason(graph,vertices,edges) is None


@pytest.mark.parametrize("offset", [0,20])
def test_overlapping_pipe_ends_can_include_intermediate_joins(offset):
    reader=cg._Reader(ezdxf.new(),{})
    g=cg._Graph(reader,1)
    reader.nodes.append(cg.Node("IDU","","U","UNIT_LABEL",(-1000,0),{}, {},clues={"INDOOR"}))
    joint,mid,long,short,device=("join",1),("join",2),("open",1),("open",2),("n",0)
    points={joint:(0,0),mid:(500,0),long:(1000,0),short:(750,offset),device:(-1000,0)}
    for a,b in ((joint,mid),(mid,long),(joint,short),(device,joint)):
        i=len(reader.pipes)
        reader.pipes.append(cg.Pipe(str(i),"",[(*points[a],0),(*points[b],0)],layer="P"))
        g._edge(a,b,("pipe",i))
    g.at.update(points)
    g.kind[joint]="BRANCH"
    end,collapse=sm._single_end(g,set(points))
    if offset:
        assert end is None
    else:
        assert end==long
        root=("n",1)
        reader.nodes.append(cg.Node("ODU","","U","UNIT_LABEL",(2000,0),{}, {},clues={"OUTDOOR"}))
        g._vertex(root)
        reader.manual_link_points=(g.at[long],g.at[root])
        sm.normalize_ends(g)
        assert not g.adj[short] and g.end_aliases[long]==[points[short]]
        assert cg._link_hints(g,[{"from":[2000,0],"to":[1000,0],"floors":0}],500)==0
        assert cg._hold_reason(g,*g.component(root)) is None
        path=[g.adj[root][0],1,0,3]
        assert cg._measure(g,reader,root,path,{},.001,None)["lengthM"]==1.875


def test_mixed_explicit_owners_are_held_even_without_diagram():
    doc = ezdxf.new(units=4)
    block = doc.blocks.new("IDU")
    block.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True)
    block.add_point((0, 0))
    for x in (1000, 4000):
        unit = doc.modelspace().add_blockref("IDU", (x, 2500), dxfattribs={"layer": "U"})
        unit.add_attrib("MNAME", "AM060CN2DBH1", (x, 2500))
    box = (0, 0, 6000, 5000)
    reader = cg._Reader(doc, {"U": "UNIT_LABEL"}, {box: "1층"}, (box,))
    for i, node in enumerate(reader.nodes):
        node.xdata["OWNER_ID"] = str(i+1)
    g = cg._Graph(reader, 1)
    g._edge(("n", 0), ("n", 1), ("riser", 0))
    sm._connect_plans(g, stack("A-1", "IAC", "6", 1000, 1300), {}, {}, {}, {}, {box: "1층"}, (box,), [], True)
    assert not g.system_names
    assert "개체 연결 1, 2" in g.name_reasons["n", 0]


def test_existing_installation_needs_an_isolated_device_without_equipment_mark():
    doc = ezdxf.new(units=4)
    block = doc.blocks.new("IDU")
    block.add_lwpolyline([(-400, -400), (400, -400), (400, 400), (-400, 400)], close=True)
    block.add_point((0, 0))
    for x in (1000, 4000):
        unit = doc.modelspace().add_blockref("IDU", (x, 2500), dxfattribs={"layer": "U"})
        unit.add_attrib("MNAME", "AM060CN2DBH1", (x, 2500))
    box = (0, 0, 6000, 5000)
    reader = cg._Reader(doc, {"U": "UNIT_LABEL"}, {box: "1층"}, (box,))
    g = cg._Graph(reader, 1)
    g._edge(("n", 1), ("open", 0, 0), ("riser", 0))
    sm._exclude_existing(g, [label("*기존 설치", 1000, 1850), label("*기존 설치", 4000, 1850)], [], box, {})
    assert g.kind["n", 0] == "EXISTING_UNIT"
    assert g.kind["n", 1] == "INDOOR"


@pytest.mark.parametrize("blocked_pipe", [False, True])
def test_mixed_layer_role_requires_device_contact_and_diameter_pairs(blocked_pipe):
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    block = doc.blocks.new("unit")
    block.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True)
    frame, diagram = (0, 0, 10000, 5000), (11000, 0, 21000, 5000)
    hardware = [m.add_blockref("unit", (x, 3000), dxfattribs={"layer": "mixed"}) for x in (2000, 6000)]
    pipe_layer = "architecture" if blocked_pipe else "mixed"
    pipes = [m.add_line((x+200, 3000), (x+1500, 3000), dxfattribs={"layer": pipe_layer, "color": 2}) for x in (2000, 6000)]
    nearby = [m.add_line((x+200, 2800), (x+1500, 2800), dxfattribs={"layer": "mixed", "color": 4}) for x in (2000, 6000)]
    control = m.add_line((1000, 4500), (7000, 4500), dxfattribs={"layer": "mixed", "color": 4})
    m.add_leader([(3000, 3000), (3000, 3100)])
    for mark in [*stack("1F-1", "IAC", "6", 2000, 1800), *stack("1F-1", "IAC", "6", 6000, 1800),
                 *stack("1F-1", "IAC", "6", 13000, 1800), *stack("1F-1", "IAC", "6", 15000, 1800),
                 *stack("1F-1", "OAC", "12", 18000, 1800),
                 label("냉난방 배관 계통도", 13000, 500),
                 label("6.35 / 12.7", 3000, 3100), label("6.35 / 12.7", 7000, 3100)]:
        m.add_text(mark.text, height=mark.height).set_placement((mark.x, mark.y))
    reader = cg._Reader(doc, {"mixed": "UNKNOWN", "architecture": "ARCH_BACKGROUND"}, {frame: "1층"}, (frame, diagram))
    roles, units = cad_mark_roles.infer(reader, [], 1)
    assert {device.dxf.handle for device in hardware} == units.keys()
    if blocked_pipe:
        assert all(pipe.dxf.handle not in roles for pipe in pipes)
    else:
        assert all(roles[pipe.dxf.handle] == "REFRIGERANT_PIPE" for pipe in pipes)
    assert all(pipe.dxf.handle not in roles for pipe in nearby)
    assert control.dxf.handle not in roles


def test_attribute_membership_uses_annotation_parent_and_unique_full_number():
    doc = ezdxf.new()
    doc.appids.new("LATS_PARENT")
    m = doc.modelspace()
    for name in ("ODU", "IDU", "label"):
        doc.blocks.new(name).add_point((0, 0))
    root1, root2, indoor = [m.add_blockref(name, (i*1000, 0)) for i, name in enumerate(("ODU", "ODU", "IDU"))]
    for unit, no in ((root1, "1"), (root2, "2"), (indoor, "2")):
        mark = m.add_blockref("label", (0, 1000))
        mark.add_attrib("OAC_GRP", "GROUP-1", (0, 0))
        mark.add_attrib("OAC_ID", no, (0, 0))
        mark.set_xdata("LATS_PARENT", [(1005, unit.dxf.handle)])
    roles = {"0": "UNIT_LABEL"}
    reader = cg._Reader(doc, roles)
    g = cg._Graph(reader, 1)
    names = sm.attribute_names(reader)
    assert names[0].name == "GROUP-1/1"
    assert names[1].name == names[2].name == "GROUP-1/2"
    assert sm.attribute_membership(g, names) == {2: 1}
    # 같은 전체 번호를 다시 쓰면 이름만으로 고를 수 없다.
    names[0] = names[1]
    assert not sm.attribute_membership(g, names)


@pytest.mark.parametrize("outdoor_kind", ["ODU", "equipment"])
def test_automatic_link_reanalysis_preserves_manual_hints_and_exclusions(monkeypatch, outdoor_kind):
    doc = ezdxf.new(units=4)
    m = doc.modelspace()
    roles = {"U": "UNIT_LABEL", "P": "REFRIGERANT_PIPE", "TEXT": "ANNOTATION"}
    frames = {(0, 0, 5000, 5000): "1층", (6000, 0, 11000, 5000): "옥상"}
    diagram = (12000, 0, 17000, 5000)
    monkeypatch.setattr(cg.cad_sheets, "select_plans", lambda *_: (frames, (*frames, diagram)))
    for symbol in (outdoor_kind, "IDU"):
        block = doc.blocks.new(symbol)
        block.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True)
        if symbol == "equipment":
            block.add_point((200, 0))
    indoor = m.add_blockref("IDU", (2000, 2500), dxfattribs={"layer": "U"})
    outdoor = m.add_blockref(outdoor_kind, (8000, 2500), dxfattribs={"layer": "U"})
    m.add_line((2200, 2500), (3500, 2500), dxfattribs={"layer": "P"})
    m.add_line((8200, 2500), (9500, 2500), dxfattribs={"layer": "P"})
    for x, y, name, kind, cap in ((2000, 1300, "1F-1", "IAC", "6"),
                                  (8000, 1300, "1F-1", "OAC", "12"),
                                  (14000, 1300, "1F-1", "IAC", "6"),
                                  (15500, 1300, "1F-1", "OAC", "12")):
        for mark in stack(name, kind, cap, x, y):
            m.add_text(mark.text, height=mark.height, dxfattribs={"layer": "TEXT"}).set_placement((mark.x, mark.y))
    m.add_text("냉난방 배관 계통도", height=100).set_placement((13000, 200))
    inp = {"layerRoles": roles, "unit": "MM", "pipingMode": "NEW_ROUTE", "floorHeightM": 3}
    result = cg.build(doc, roles, inp)
    system, = result["systems"]
    link, = system["graph"]["automaticLinks"]
    assert result["stats"]["trees"] == 1
    segment, = system["graph"]["segments"]
    assert segment["lengthM"] is None and segment["heightDiffM"] == -3
    assert link["floors"] == -1
    excluded = {"excludedAutoLinks": [link["id"]]}
    held = cg.build(doc, roles, {**inp, "topologyHints": excluded})
    assert held["stats"]["trees"] == 0
    excluded_link, = [row for system in held["systems"] for row in system["graph"].get("excludedAutomaticLinks", [])]
    assert excluded_link["id"] == link["id"] and excluded_link["from"] == link["from"]
    root_manual = {"links": [{"from": [8000, 2500], "to": link["to"], "floors": -1}]}
    root_result = cg.build(doc, roles, {**inp, "topologyHints": root_manual})
    assert root_result["stats"]["trees"] == 1 and root_result["stats"]["unmatchedLinkHints"] == 0
    cap = next(e for e in m.query("TEXT") if e.dxf.text == "6" and e.get_placement()[1].x == 14000)
    cap.dxf.text = "8"
    assert cg.build(doc, roles, inp)["stats"]["trees"] == 0
    cap.dxf.text = "6"
    missing = next(e for e in m.query("TEXT") if e.dxf.text == "IAC" and e.get_placement()[1].x == 14000)
    missing.dxf.text = "?"
    assert cg.build(doc, roles, inp)["stats"]["trees"] == 0
    missing.dxf.text = "IAC"
    failed_manual = {"links": [{"from": [100000, 100000], "to": link["to"], "floors": -1}]}
    failed = cg.build(doc, roles, {**inp, "topologyHints": failed_manual})
    assert failed["stats"]["trees"] == 0 and failed["stats"]["unmatchedLinkHints"] == 1
    failed_unit = {"units": [{"x": 100000, "y": 100000, "kind": "INDOOR"}]}
    failed = cg.build(doc, roles, {**inp, "topologyHints": failed_unit})
    assert failed["stats"]["trees"] == 0 and failed["stats"]["unmatchedUnitHints"] == 1
    manual = {"links": [{"from": link["from"], "to": link["to"], "floors": -1}],
              "units": [{"x": 8000, "y": 2500, "kind": "OUTDOOR"}], **excluded}
    again = cg.build(doc, roles, {**inp, "topologyHints": manual})
    assert again["stats"]["trees"] == 1
    assert again["stats"]["unmatchedLinkHints"] == again["stats"]["unmatchedUnitHints"] == 0
    assert not again["systems"][0]["graph"].get("automaticLinks")
    assert {n["handle"] for n in again["systems"][0]["graph"]["nodes"] if n["kind"] in ("OUTDOOR", "INDOOR")} == {
        indoor.dxf.handle, outdoor.dxf.handle}


def test_another_physical_terminal_prevents_unique_open_end():
    g = cg._Graph(cg._Reader(ezdxf.new(), {}), 1)
    for v, kind, at in ((("join", 0), "BRANCH", (0, 0)), (("open", 1), "OPEN", (1000, 0)),
                        (("join", 2), "PASS", (0, 1000))):
        g.kind[v], g.at[v] = kind, at
    g._edge(("join", 0), ("open", 1), ("riser", 0))
    g._edge(("join", 0), ("join", 2), ("riser", 0))
    assert sm._single_end(g, set(g.kind)) == (None, None)


def test_manual_end_protects_component_and_collapsed_alias_without_blocking_neighbor():
    g = cg._Graph(cg._Reader(ezdxf.new(), {}), 1)
    root, end, short, neighbor = ("n", 0), ("open", 0), ("open", 1), ("open", 2)
    for vertex, kind, point in ((root, "OUTDOOR", (0, 0)), (end, "OPEN", (1000, 0)),
                               (short, "OPEN", (980, 0)), (neighbor, "OPEN", (1050, 0))):
        g.kind[vertex], g.at[vertex] = kind, point
    g._edge(root, end, ("riser", 0))
    g.r.manual_link_points = (g.at[root],)
    g.manual_link_targets = {g.at[root]: root}
    assert sm._manual_end(g, end)
    assert not sm._manual_end(g, neighbor)
    g.end_aliases[end].append(g.at[short])
    g.r.manual_link_points = (g.at[short],)
    g.manual_link_targets = {g.at[short]: short}
    assert sm._manual_end(g, end)
    assert not sm._manual_end(g, neighbor)
    g.manual_link_targets = {g.at[short]: None}
    assert sm._manual_end(g, end) and sm._manual_end(g, neighbor)


def test_disjoint_recommendations_for_one_outdoor_are_alternatives():
    frames = {(0, 0, 5000, 5000): "1층", (6000, 0, 11000, 5000): "옥상"}
    root, indoor = ("n", 0), ("n", 1)
    mark = sm.Mark("A-1", "OUTDOOR", 12, 1, (8000, 2500), 100, ("A",))
    member = sm.Mark("A-1", "INDOOR", 6, 1, (2000, 2500), 100, ("B",))

    def graph(hints=()):
        g = cg._Graph(cg._Reader(ezdxf.new(), {}, frames, tuple(frames)), 1)
        for node, kind, center, handle in ((root, "OUTDOOR", mark.at, "A"), (indoor, "INDOOR", member.at, "B")):
            g.r.nodes.append(cg.Node(handle, "", "U", "UNIT_LABEL", center, {}, {}, hint=kind))
            g.kind[node], g.at[node] = kind, center
            for side in (-1, 1):
                end = ("open", len(g.r.pipes))
                point = (center[0]+side*800, center[1])
                g.kind[end], g.at[end] = "OPEN", point
                g.r.pipes.append(cg.Pipe(str(end), "", [(*center, 0), (*point, 0)]))
                g._edge(node, end, ("pipe", end[1]))
        g.confirmations = list(hints)
        sm._weak_risers(g, [(root, mark, "옥상")], [(g.component(indoor)[0], [member], "1층")],
                        {"옥상": 2, "1층": 1}, [mark, member], "소속이 같습니다.")
        return g

    suggestions = graph().suggestions[root]
    assert len(suggestions) == 4 and len({s["choiceGroup"] for s in suggestions}) == 1
    first = suggestions[0]
    other = next(s for s in suggestions if s["from"] != first["from"] and s["to"] != first["to"])
    rejected = graph([cg.cad_connections.link_fields(first), cg.cad_connections.link_fields(other)])
    assert len(rejected.confirmations) == 2 and not rejected.applied_links and not rejected.directed_risers
    accepted = graph([cg.cad_connections.link_fields(first)])
    assert not accepted.confirmations and len(accepted.directed_risers) == 1
    assert accepted.applied_links[root][0]["candidate"] == first["candidate"]


def test_disputed_marks_do_not_fill_unlabelled_components(monkeypatch):
    g = cg._Graph(cg._Reader(ezdxf.new(), {}), 1)
    components = []
    for i in range(2):
        vertices = set()
        for j in range(4):
            v = ("n", len(g.r.nodes))
            g.r.nodes.append(cg.Node(str(v), "", "U", "UNIT_LABEL", (1000*i, 100*j), {}, {}, clues={"INDOOR"}))
            g.kind[v], g.at[v] = "INDOOR", g.r.nodes[-1].at
            vertices.add(v)
        components.append((vertices, set()))
    two = sm.Mark("2", "INDOOR", 6, 4, (1000, 0), 100, ("A",))
    five = sm.Mark("5", "INDOOR", 6, 4, (1000, 0), 100, ("B",))
    monkeypatch.setattr(sm, "_component_tags", lambda *_: {1: [two, five]})
    monkeypatch.setattr(sm, "_complete_floor_marks", lambda *_: None)
    diagram = {"2": [two], "5": [sm.replace(five, quantity=8)]}
    result = sm._floor_members(g, components, [two, five], (-1, -1, 2000, 1000), diagram, {}, lambda: {})
    assert not result
