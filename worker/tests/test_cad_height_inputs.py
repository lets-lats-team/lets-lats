import pytest

from worker import cad_graph, cad_height_inputs
from worker.tests.test_cad_geometry import lats_riser, lats_heights, verloc, ROLES
from worker.tests.test_cad_graph import blank, unit


def floor_profile(*values):
    return [{"level": level, "floor": f"{level}층", "heightM": height, "source": "MANUAL"}
            for level, height in values]


@pytest.mark.parametrize("boundaries, expected", [
    (((4, 1000), (2, 5000)), -7.3),
    (((2, 1000), (4, 5000)), 7.3),
])
def test_different_floor_heights_follow_the_direction(boundaries, expected):
    doc = lats_riser(boundaries=boundaries)
    graph = cad_graph.build(doc, ROLES, {"floorHeights": floor_profile((2, 3.1), (3, 4.2))})["systems"][0]["graph"]
    segment, = graph["segments"]
    assert segment["heightDiffM"] == expected
    assert segment["lengthM"] == 11.3
    assert graph["root"]["height_diff_m"] == expected


def test_missing_floor_height_uses_common_value_or_holds():
    doc = lats_riser()
    profile = floor_profile((2, 3.1))
    segment, = cad_graph.build(doc, ROLES, {"floorHeights": profile})["systems"][0]["graph"]["segments"]
    assert segment["heightDiffM"] is None and segment["lengthM"] is None
    segment, = cad_graph.build(doc, ROLES, {"floorHeights": profile, "floorHeightM": 3.0})["systems"][0]["graph"]["segments"]
    assert (segment["heightDiffM"], segment["lengthM"]) == (-6.1, 10.1)


def test_confirmed_floor_profile_changes_the_recorded_floor_difference():
    doc = lats_heights(lats_riser())
    before, = cad_graph.build(doc, ROLES, {})["systems"][0]["graph"]["segments"]
    after, = cad_graph.build(doc, ROLES, {"floorHeights": floor_profile((2, 3.1), (3, 4.2))})["systems"][0]["graph"]["segments"]
    assert before["heightDiffM"] == -4.3
    assert (after["heightDiffM"], after["lengthM"]) == (-4.6, 8.6)


def test_profile_preserves_lats_direction_conflict():
    doc = lats_heights(lats_riser(), indoor=4.3)
    segment, = cad_graph.build(doc, ROLES, {"floorHeights": floor_profile((2, 3.1), (3, 4.2))})["systems"][0]["graph"]["segments"]
    assert segment["heightDiffM"] is None and segment["lengthM"] is None
    assert segment["elevConflict"]


def test_profile_does_not_add_height_to_recorded_length(monkeypatch):
    original = cad_graph._pipe_length
    def recorded(pipe, scale):
        planar, _ = original(pipe, scale)
        return planar, planar * 2
    monkeypatch.setattr(cad_graph, "_pipe_length", recorded)
    doc = lats_riser()
    inp = {"floorHeights": floor_profile((2, 3.1), (3, 4.2)), "branchHeightM": 3.2, "indoorHeightM": 2.7}
    segment, = cad_graph.build(doc, ROLES, inp)["systems"][0]["graph"]["segments"]
    assert (segment["heightDiffM"], segment["lengthM"]) == (-4.6, 8.0)
    assert "recordedLengthUnchanged" in segment["estimated"]


def lats_floor_example(conflict=False):
    doc = blank()
    for app in ("LATS_VERLOC", "LATS_RELATIONOBJECT", "LATS_BOUNDARY", "LATS_MODELDATA"):
        doc.appids.new(app)
    doc.blocks.new("HEIGHTBRANCH").add_circle((0, 0), 30)
    m = doc.modelspace()
    for level, x in ((1, 0), (2, 5000), (3, 10000)):
        boundary = m.add_lwpolyline([(x-500,-500),(x+500,-500),(x+500,500),(x-500,500)],close=True)
        boundary.set_xdata("LATS_BOUNDARY", [(1002,"{"),(1070,1),(1070,level),(1000,"RF" if level==3 else f"{level}F"),(1002,"}")])
    root = unit(m,(10000,0),"OUTDOOR")
    root.set_xdata("LATS_VERLOC", verloc(6, 0.0))
    for x, base in ((0,-6.5),(5000,-3.4)):
        child = unit(m,(x,0))
        child.set_xdata("LATS_VERLOC", verloc(3, base+2.7))
        child.set_xdata("LATS_RELATIONOBJECT", [(1005,root.dxf.handle)])
        fitting = m.add_blockref("HEIGHTBRANCH",(x,100))
        fitting.set_xdata("LATS_VERLOC", verloc(5, base+3.2))
        fitting.set_xdata("LATS_MODELDATA", [(1000,"BRANCH-MODEL")])
        fitting.set_xdata("LATS_RELATIONOBJECT", [(1005,root.dxf.handle)])
    if conflict:
        child=unit(m,(5000,150))
        child.set_xdata("LATS_VERLOC",verloc(3,-1.0))
        child.set_xdata("LATS_RELATIONOBJECT",[(1005,root.dxf.handle)])
    return doc


def test_floor_height_suggestions_from_referenced_lats_records():
    doc = lats_floor_example()
    m = doc.modelspace()
    m.add_text("2층 층고: 4.0 m", dxfattribs={"insert":(5000,200),"height":20})
    m.add_text("CH:2700", dxfattribs={"insert":(0,200),"height":20})
    result = cad_height_inputs.suggest(doc, {}, None)
    rows = {r["level"]: r for r in result["floorHeights"]}
    assert (rows[1]["heightM"], rows[2]["heightM"]) == (3.1, 3.4)
    assert rows[1]["source"] == rows[2]["source"] == "LATS"
    assert rows[3].get("heightM") is None
    assert result["indoorHeight"]["heightM"] == 2.7
    assert result["branchHeight"]["heightM"] == 3.2
    assert any("CH:2700" in note["text"] for note in result["ceilingNotes"])


def test_conflicting_lats_levels_remain_unconfirmed():
    doc = lats_floor_example(conflict=True)
    doc.modelspace().add_text("2층 층고: 4.0 m")
    result = cad_height_inputs.suggest(doc, {}, None)
    rows = {r["level"]: r for r in result["floorHeights"]}
    assert rows[1].get("heightM") is None and rows[2].get("heightM") is None


def test_branch_height_requires_its_own_outdoor_and_floor():
    doc = lats_floor_example()
    m = doc.modelspace()
    root = unit(m, (10100, 0), "OUTDOOR")
    root.set_xdata("LATS_VERLOC", verloc(6, 0))
    branch = m.add_blockref("HEIGHTBRANCH", (5100, 100))
    branch.set_xdata("LATS_VERLOC", verloc(5, .6, 4.0))
    branch.set_xdata("LATS_RELATIONOBJECT", [(1005, root.dxf.handle)])
    assert cad_height_inputs.suggest(doc, {}, None)["branchHeight"]["heightM"] == 3.2


def test_conflicting_installation_heights_are_not_replaced_by_drawing_text():
    doc = lats_floor_example()
    m = doc.modelspace()
    root = next(e for e in m.query("INSERT") if cad_graph._xdata(e).get(cad_graph.VERLOC_KEY, (None,))[0] == 6)
    child = unit(m, (5100, 0))
    child.set_xdata("LATS_VERLOC", verloc(3, -.4, 3.0))
    child.set_xdata("LATS_RELATIONOBJECT", [(1005, root.dxf.handle)])
    m.add_text("실내기 설치 높이: 2.7 m")
    assert "indoorHeight" not in cad_height_inputs.suggest(doc, {}, None)


def test_named_drawing_height_is_used_and_ceiling_is_reference_only():
    doc = blank()
    m = doc.modelspace()
    for text in ("1층", "2층", "1층 층고: 3.6 m", "2층 CH:2700", "분기관 설치 높이: 3200 mm",
                 "실내기 설치 높이: 2.7 m"):
        m.add_text(text)
    result = cad_height_inputs.suggest(doc, {}, {"value": 2, "evidenceText": "1층, 2층"})
    rows = {r["level"]: r for r in result["floorHeights"]}
    assert rows[1]["heightM"] == 3.6 and rows[1]["source"] == "DRAWING"
    assert rows[2].get("heightM") is None
    assert result["branchHeight"]["heightM"] == 3.2
    assert result["indoorHeight"]["heightM"] == 2.7
    assert result["ceilingNotes"] == [{"floor": "2층", "text": "2층 CH:2700"}]
