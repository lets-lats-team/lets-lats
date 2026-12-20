"""같은 도곽에 그린 신설과 철거 평면도의 판독 범위를 확인한다."""
import json

import ezdxf
import pytest

from worker import cad_background, cad_graph, cad_sheets, jobs

from .test_skeleton_worker import FakeDb, FakeStorage


ROLES = {"P": "REFRIGERANT_PIPE", "BG": "ARCH_BACKGROUND", "OD": "UNIT_LABEL"}
NEW = {"pipingMode": "NEW_ROUTE", "layerRoles": ROLES}


def plans():
    doc = ezdxf.new(units=4)
    frame = doc.blocks.new("frame", base_point=(10, 20))
    frame.add_lwpolyline([(10, 20), (1010, 20), (1010, 620), (10, 620)], close=True)
    frame.add_text("TITLE")
    m = doc.modelspace()
    for y, title in [(100, "1층 냉난방배관 평면도"), (2100, "1층 냉난방배관 철거 평면도")]:
        m.add_blockref("frame", (100, y), dxfattribs={"xscale": 2, "yscale": 2})
        m.add_text(title, height=30).set_placement((500, y+100))
        m.add_text(title, height=10).set_placement((1800, y+200))
        for x in (500, 600, 700):
            m.add_line((x, y+400), (x+100, y+400), dxfattribs={"layer": "P"})
        m.add_line((400, y+600), (700, y+600), dxfattribs={"layer": "BG"})
        m.add_text("회의실", dxfattribs={"layer": "BG"}).set_placement((550, y+650))
    return doc


def test_bounds_are_local_to_the_shape_not_the_placement(monkeypatch):
    from ezdxf.math import Matrix44

    docs = [ezdxf.new(), ezdxf.new()]
    cache = {}
    frame = ((0, 0, 100, 100),)
    original = cad_sheets.bbox.extents
    calls = []

    def measure(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(cad_sheets.bbox, "extents", measure)
    for doc, x in zip(docs, (10, 200)):
        block = doc.blocks.new("same")
        circle = block.add_circle((x, 10), 2)
        ref = doc.modelspace().add_blockref("same", (0, 0))
        for shape in (circle, ref):
            assert cad_sheets.includes(frame, frame, shape, Matrix44(), {}, cache) == (x == 10)
            assert not cad_sheets.includes(frame, frame, shape, Matrix44.z_rotate(3.14), {}, cache)
            assert not cad_sheets.includes(frame, frame, shape, Matrix44.translate(200, 0, 0), {}, cache)
    assert len(cache) == len(calls) == 4


def test_bounds_limit_and_failed_measurement(monkeypatch):
    from ezdxf.math import Matrix44

    doc = ezdxf.new()
    frame = ((0, 0, 100, 100),)
    cache = {}
    monkeypatch.setattr(cad_sheets, "MAX_CACHED_BOUNDS", 1)
    path = doc.modelspace().add_lwpolyline([])
    with pytest.raises(ValueError):
        cad_sheets.includes(frame, frame, path, Matrix44(), {}, cache)
    assert not cache
    path.append_points([(5, 5), (float("inf"), 10)])
    with pytest.raises(ValueError):
        cad_sheets.includes(frame, frame, path, Matrix44(), {}, cache)
    assert not cache
    path.clear()
    path.append_points([(5, 5), (10, 10)])
    assert cad_sheets.includes(frame, frame, path, Matrix44(), {}, cache)
    other = doc.modelspace().add_circle((150, 50), 5)
    assert not cad_sheets.includes(frame, frame, other, Matrix44(), {}, cache)
    assert len(cache) == 1


def test_shared_bounds_do_not_share_roles():
    doc = plans()
    doc.modelspace().add_lwpolyline([(800, 500), (950, 500)], dxfattribs={"layer": "ALT"})
    cache = {}
    for role in ("UNKNOWN", "REFRIGERANT_PIPE", "BRANCH_FITTING", "UNKNOWN"):
        roles = dict(ROLES, ALT=role)
        inp = dict(NEW, layerRoles=roles)
        assert cad_graph.build(doc, roles, inp, bounds_cache=cache) == cad_graph.build(doc, roles, inp)
    assert cache


def test_new_graph_and_background_share_transformed_frames():
    doc = plans()
    result = cad_graph.build(doc, ROLES, NEW)
    assert result["stats"]["pipes"] == 3
    assert len(result["systems"]) == 1
    assert result["systems"][0]["graph"]["holdReason"] == "NO_OUTDOOR"
    bg = cad_background.build(doc, ROLES, 1, result["planFrames"])
    assert bg["bounds"] == {"minX": 400, "minY": 700, "maxX": 700, "maxY": 750}
    assert len(bg["rooms"]) == 1
    regions = result["systems"][0]["graph"]["floorRegions"]
    assert [region["label"] for region in regions] == ["1층 (설치)", "1층 (철거)"]
    assert [region["purpose"] for region in regions] == ["INSTALLATION", "DEMOLITION"]
    assert "indoorCount" not in regions[1]
    full_bg = cad_background.build(doc, ROLES, 1, result["backgroundFrames"])
    assert len(full_bg["rooms"]) == 2


def test_before_and_after_revision_selects_only_installed_pipes():
    doc = plans()
    for entity in doc.modelspace().query("TEXT"):
        if "철거" in entity.dxf.text:
            entity.dxf.text = entity.dxf.text.replace(" 철거", "") + " (변경전)"
        else:
            entity.dxf.text += " (1차변경후)"
    assert cad_graph.build(doc, ROLES, NEW)["stats"]["pipes"] == 3
    for inp in ({"pipingMode": "NEW_ROUTE"}, {**NEW, "pipingMode": "REUSE_PIPE"}, {}):
        assert cad_graph.build(doc, ROLES, inp)["stats"]["pipes"] == 6


def test_replacement_separates_pipe_plans_from_demolition_and_auxiliary():
    doc = plans()
    m = doc.modelspace()
    doc.blocks.get("frame").query("TEXT").first.dxf.text = "도   면   명"
    for t in m.query("TEXT"):
        t.dxf.text = t.dxf.text.replace("냉난방배관 철거", "냉난방 철거")
    m.add_blockref("frame", (100, 4100), dxfattribs={"xscale": 2, "yscale": 2})
    m.add_text("1층 냉난방배관 부대공사 평면도").set_placement((500, 4200))
    m.add_line((500, 4500), (600, 4500), dxfattribs={"layer": "P"})
    result = cad_graph.build(doc, ROLES, {**NEW, "pipingMode": "REPLACE_AFTER_DEMO"})
    assert result["stats"]["pipes"] == 3
    preview = cad_graph.build(doc, ROLES, {}, select_unconfirmed_plans=True)
    assert preview["stats"]["pipes"] == 3
    frames, _, kinds = cad_sheets.classify_sheets(doc, None, 1.0)
    assert len(frames) == 1 and set(kinds.values()) == {"newPlan", "demolitionPlan", "auxiliaryPlan"}


def test_invalid_manual_point_does_not_restore_demolition_and_diagram():
    doc = plans()
    m = doc.modelspace()
    m.add_blockref("frame", (100, 4100), dxfattribs={"xscale": 2, "yscale": 2})
    m.add_text("냉난방 배관 계통도", height=30).set_placement((500, 4200))
    m.add_line((500, 4500), (600, 4500), dxfattribs={"layer": "P"})
    hints = {"units": [{"kind": "INDOOR", "x": 500, "y": 2500}]}
    result = cad_graph.build(doc, ROLES, {**NEW, "topologyHints": hints})
    assert result["stats"]["pipes"] == 3
    assert result["stats"]["unmatchedUnitHints"] == 1


@pytest.mark.parametrize("title", ["도면목록표", "1층 냉난방 부대공사 평면도", "냉난방 배관 계통도"])
def test_conflicting_sheet_title_does_not_drop_other_plans(title):
    doc = plans()
    doc.modelspace().add_text(title, height=15).set_placement((1200, 200))
    assert not cad_sheets.select_plans(doc, None, 1.0)
    assert cad_graph.build(doc, ROLES, NEW)["stats"]["pipes"] == 6


@pytest.mark.parametrize("variant", ["floor_alias", "third_title", "wrapped_title"])
def test_index_with_actual_plan_titles_does_not_silently_exclude_floor(variant):
    doc = plans()
    m = doc.modelspace()
    texts = list(m.query("TEXT"))
    for y, index in ((100, 0), (2100, 3)):
        m.add_text("도면목록표", height=12).set_placement((1200, y+250))
        if variant == "floor_alias":
            texts[index].dxf.text = "지상" + texts[index].dxf.text
        elif variant == "wrapped_title":
            texts[index+1].dxf.text = "1층 냉난방배관"
            m.add_text("평면도" if index == 0 else "철거 평면도", height=10).set_placement((1800, y+180))
        else:
            m.add_text(texts[index].dxf.text, height=12).set_placement((1200, y+350))
    for y, title in ((4100, "2층 냉난방배관 평면도"), (6100, "2층 냉난방배관 철거 평면도")):
        m.add_blockref("frame", (100, y), dxfattribs={"xscale": 2, "yscale": 2})
        m.add_text(title, height=30).set_placement((500, y+100))
        m.add_text(title, height=10).set_placement((1800, y+200))
    assert not cad_sheets.select_plans(doc, None, 1.0)


def test_nested_pipe_and_remote_equipment_origin():
    doc = plans()
    m = doc.modelspace()
    doc.blocks.new("path").add_line((50, 0), (200, 0), dxfattribs={"layer": "P"})
    doc.blocks.new("outer").add_blockref("path", (50, 0))
    doc.blocks.new("실외기").add_circle((10000, 10000), 10)
    for y in (500, 2500):
        m.add_blockref("outer", (700, y))
        m.add_blockref("실외기", (-9050, y-10000), dxfattribs={"layer": "OD"})
    result = cad_graph.build(doc, ROLES, NEW)
    assert result["stats"]["pipes"] == 4
    assert result["stats"]["outdoorUnits"] == 1


def test_job_includes_only_new_sheet_with_index_and_wrapped_title(tmp_path):
    doc = plans()
    m = doc.modelspace()
    m.query("TEXT")[4].dxf.text = "1층 냉난방배관"
    m.add_text("철거 평면도", height=10).set_placement((1800, 2280))
    m.add_blockref("frame", (2100, 100))
    m.add_text("도 면 목 록 표").set_placement((2200, 200))
    m.add_text("1층 냉난방배관 평면도").set_placement((2200, 300))
    m.add_text("장비기초 평면도").set_placement((300, 300))
    path = tmp_path / "sheets.dxf"
    doc.saveas(path)
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf", "input_json": NEW})
    storage = FakeStorage(path)
    assert jobs.run_once(db, storage)
    assert json.loads(storage.uploaded[db.background])["bounds"]["maxY"] == 2750
    assert len(json.loads(storage.uploaded[db.background])["rooms"]) == 2


def test_hint_units_and_background_use_mm():
    doc = plans()
    inp = {**NEW, "unit": "M", "topologyHints": {"units": [{"kind": "INDOOR", "x": 500000, "y": 500000}]}}
    result = cad_graph.build(doc, ROLES, inp)
    assert result["stats"]["pipes"] == 3
    assert result["stats"]["unmatchedUnitHints"] == 0
    bg = cad_background.build(doc, ROLES, result["mmPerUnit"], result["planFrames"])
    assert bg["bounds"]["maxY"] == 750000


def test_equipment_schedule_sees_all_text_but_pipe_marks_only_see_selected_sheet(monkeypatch):
    doc = plans()
    m = doc.modelspace()
    m.add_blockref("frame", (100, 4000))
    for text, y in [("신설표기", 600), ("철거표기", 2600), ("장비일람표", 4100)]:
        m.add_text(text).set_placement((600, y))
    schedule, marks = set(), set()
    monkeypatch.setattr(cad_graph.cad_text, "equipment_schedule", lambda labels: schedule.update(t.text for t in labels) or [])
    monkeypatch.setattr(cad_graph, "_unit_marks", lambda reader, scale, labels: marks.update(t.text for t in labels) or {})
    cad_graph.build(doc, ROLES, NEW)
    assert {"장비일람표", "철거표기", "신설표기"} <= schedule
    assert "신설표기" in marks and not marks.intersection({"철거표기", "장비일람표"})


@pytest.mark.parametrize("case", ["partial", "touch", "array", "wrapped"])
def test_uncertain_sheet_or_equipment_does_not_drop_pipes(case):
    doc = plans()
    m = doc.modelspace()
    if case == "partial":
        m.add_blockref("frame", (100, 4100))
        m.add_text("2층 냉난방").set_placement((300, 4200))
        m.add_text("배관 평면도").set_placement((300, 4190))
    elif case == "touch":
        m.add_blockref("frame", (2099.9995, 100))
        m.add_text("1층 냉난방제어 평면도").set_placement((2300, 400))
        m.add_line((2099.9997, 300), (2099.9997, 600), dxfattribs={"layer": "P"})
    elif case == "array":
        doc.blocks.new("실외기").add_circle((0, 0), 10)
        m.add_blockref("실외기", (300, 500), dxfattribs={"layer": "OD"})
        m.add_blockref("실외기", (600, 500), dxfattribs={"layer": "OD", "row_count": 2, "row_spacing": 2000})
    else:
        m.add_blockref("frame", (1000, 1500))
        m.query("TEXT")[4].dxf.text = "1층 냉난방배관"
        m.query("TEXT")[4].set_placement((1800, 2105))
        m.add_text("철거 평면도", height=10).set_placement((1800, 2090))
    assert cad_graph.build(doc, ROLES, NEW) == cad_graph.build(doc, ROLES, {})


@pytest.mark.parametrize("case", ["missing", "duplicate", "rotate", "cross", "equipment", "linked", "manual", "other",
                                  "blank", "overlap", "different_floor", "only_old"])
def test_ambiguous_or_linked_drawing_keeps_original(case):
    doc = plans()
    m = doc.modelspace()
    if case == "missing":
        m.delete_entity(m.query("TEXT")[0])
    elif case == "duplicate":
        m.add_blockref("frame", (100, 4100), dxfattribs={"xscale": 2, "yscale": 2})
        for x, h in ((500, 30), (1800, 10)):
            m.add_text("1층 냉난방배관 평면도", height=h).set_placement((x, 4200))
    elif case == "rotate":
        m.query("INSERT")[0].dxf.rotation = 10
    elif case == "cross":
        m.add_line((0, 600), (3000, 600), dxfattribs={"layer": "P"})
    elif case == "equipment":
        doc.blocks.new("실외기").add_circle((0, 0), 50)
        m.add_blockref("실외기", (110, 700), dxfattribs={"layer": "OD"})
    elif case == "linked":
        m.query("LINE")[0].set_xdata("LATS_NODELINK", [(1005, "AA")])
    elif case == "other":
        m.add_text("2층 냉난방배관 평면도").set_placement((200, 5000))
    elif case == "blank":
        m.add_blockref("frame", (100, 4100))
    elif case == "overlap":
        m.add_blockref("frame", (2000, 200))
    elif case == "different_floor":
        for e in m.query("TEXT"):
            e.dxf.text = e.dxf.text.replace("1층 냉난방배관 철거", "2층 냉난방배관 철거")
    elif case == "only_old":
        for line in m.query("LINE")[:3]:
            line.dxf.layer = "BG"
    hints = {"units": [{"kind": "INDOOR", "x": 500, "y": 2500}]} if case == "manual" else {}
    inp = {**NEW, "topologyHints": hints}
    assert cad_graph.build(doc, ROLES, inp) == cad_graph.build(doc, ROLES, {**inp, "pipingMode": "REUSE_ROUTE"})
