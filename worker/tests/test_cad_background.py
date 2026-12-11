"""A04A 건축 배경과 방 이름. 작은 DXF로 좌표, 선 묶기, 한도, 방 이름을 보고 작업 경로에서 실패가 분석을 막지 않는지 본다."""
import json
import logging
import math
import types

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment

from worker import cad_background as bg
from worker import jobs

from .test_skeleton_worker import FakeDb, FakeStorage

ROLES = {"ARCH": "ARCH_BACKGROUND", "ROOM": "ROOM_NAME", "PIPE": "REFRIGERANT_PIPE"}


@pytest.fixture
def doc():
    d = ezdxf.new("R2018")
    for name in ROLES:
        d.layers.add(name)
    return d


def make(doc, scale=1.0, roles=ROLES):
    return bg.build(doc, roles, scale)


def lines(result):
    return [[tuple(p) for p in line["points"]] for line in result["polylines"]]


def test_line_scales_to_mm(doc):
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "ARCH"})
    result = make(doc, 1000.0)
    assert lines(result) == [[(0.0, 0.0), (1000.0, 0.0)]]
    assert result["bounds"] == {"minX": 0.0, "minY": 0.0, "maxX": 1000.0, "maxY": 0.0}
    assert result["simplifiedToleranceMm"] == 10.0 and result["rooms"] == []


def test_bulge_closed_circle_and_arc_become_chords_in_tolerance(doc):
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0, 1), (2000, 0, 0)], format="xyb", dxfattribs={"layer": "ARCH"})          # 아래로 부푼 반원
    msp.add_lwpolyline([(5000, 0), (6000, 0), (6000, 1000), (5000, 1000)], close=True, dxfattribs={"layer": "ARCH"})
    msp.add_circle((0, 5000), 500, dxfattribs={"layer": "ARCH"})
    msp.add_arc((0, 8000), 1000, 0, 90, dxfattribs={"layer": "ARCH"})
    by_start = {line[0]: line for line in lines(make(doc))}
    half = by_start[(0.0, 0.0)]
    assert min(p[1] for p in half) == pytest.approx(-1000, abs=10)
    assert all(abs(math.dist(p, (1000, 0)) - 1000) < 1 for p in half)
    box = next(line for line in by_start.values() if line[0] == (5000.0, 0.0))
    assert box[0] == box[-1] and len(box) == 5
    circle = next(line for line in by_start.values() if abs(line[0][1] - 5000) < 600 and len(line) > 8)
    assert all(abs(math.dist(p, (0, 5000)) - 500) < 0.2 for p in circle)
    arc = next(line for line in by_start.values() if line[0][1] >= 8000 and line[0][0] > 900)
    assert arc[0] == (1000.0, 8000.0) and arc[-1] == pytest.approx((0.0, 9000.0), abs=0.1)


def test_mirrored_block_and_extrusion(doc):
    block = doc.blocks.new("B")
    block.add_line((100, 0), (300, 0))                       # 블록 안 0 레이어
    block.add_arc((200, 500), 100, 0, 90)
    msp = doc.modelspace()
    msp.add_blockref("B", (1000, 0), dxfattribs={"layer": "ARCH", "xscale": -1})
    msp.add_blockref("B", (0, 3000), dxfattribs={"layer": "ARCH", "extrusion": (0, 0, -1)})
    found = lines(make(doc))
    assert [(900.0, 0.0), (700.0, 0.0)] in found or [(700.0, 0.0), (900.0, 0.0)] in found
    mirrored_arc = next(line for line in found if line[0][1] > 400 and line[0][1] < 700 and line[0][0] > 600)
    assert {mirrored_arc[0], mirrored_arc[-1]} == {(700.0, 500.0), (800.0, 600.0)}     # 1000 - (300, 500), 1000 - (200, 600)
    # extrusion -1은 x를 뒤집는다(OCS). 선은 (-100..-300, 3000)
    assert [(-100.0, 3000.0), (-300.0, 3000.0)] in found or [(-300.0, 3000.0), (-100.0, 3000.0)] in found


def test_nested_insert_inherits_layer_zero_up_the_chain(doc):
    inner = doc.blocks.new("IN")
    inner.add_line((0, 0), (100, 0))
    outer = doc.blocks.new("OUT")
    outer.add_blockref("IN", (0, 50))
    msp = doc.modelspace()
    msp.add_blockref("OUT", (1000, 0), dxfattribs={"layer": "ARCH"})
    msp.add_blockref("OUT", (5000, 0), dxfattribs={"layer": "PIPE"})          # 다른 역할이면 빠진다
    assert lines(make(doc)) == [[(1000.0, 50.0), (1100.0, 50.0)]]


def test_consecutive_lines_join_and_junctions_break(doc):
    msp = doc.modelspace()
    for a, b in (((0, 0), (1000, 0)), ((1000, 0.04), (1000, 1000)), ((1000, 1000), (2000, 1000)),
                 ((1000, 1000), (1000, 1000))):                  # 길이 0은 버린다
        msp.add_line(a, b, dxfattribs={"layer": "ARCH"})
    msp.add_line((2000, 1000), (1000, 1000), dxfattribs={"layer": "ARCH"})     # 방향만 다른 같은 선
    assert lines(make(doc)) == [[(0.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (2000.0, 1000.0)]]
    for a, b in (((5000, 0), (6000, 0)), ((6000, 0), (7000, 0)), ((6000, 0), (6000, 1000))):
        msp.add_line(a, b, dxfattribs={"layer": "ARCH"})                        # 6000에서 셋이 만난다
    assert len([line for line in lines(make(doc)) if line[0][0] >= 5000]) == 3


def test_other_roles_and_unsupported_entities_are_excluded(doc):
    msp = doc.modelspace()
    msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": "PIPE"})
    msp.add_line((0, 0), (1000, 0), dxfattribs={"layer": "NOTSET"})
    hatch = msp.add_hatch(dxfattribs={"layer": "ARCH"})
    hatch.paths.add_polyline_path([(0, 0), (100, 0), (100, 100)])
    assert make(doc) is None


def test_point_budget_raises_tolerance_then_drops_shortest(doc, monkeypatch):
    monkeypatch.setattr(bg, "MAX_POINTS", 100)
    msp = doc.modelspace()
    msp.add_lwpolyline([(i * 100, 30 * math.sin(i)) for i in range(500)], dxfattribs={"layer": "ARCH"})
    result = make(doc)
    assert result["simplifiedToleranceMm"] > 10
    assert sum(len(line["points"]) for line in result["polylines"]) <= 100
    for i in range(80):                                          # 더 줄일 수 없는 2점 선
        msp.add_line((i * 1000, 5000), (i * 1000 + 10 + i, 5000), dxfattribs={"layer": "ARCH"})
    result = make(doc)
    assert result["simplifiedToleranceMm"] == 640
    kept = lines(result)
    assert sum(map(len, kept)) <= 100
    assert any(line[-1][0] == 79 * 1000 + 89 for line in kept)            # 긴 선이 남는다


def test_rooms_from_room_layer_arch_text_aligned_text_and_mtext(doc):
    msp = doc.modelspace()
    msp.add_text("회의실", dxfattribs={"layer": "ROOM", "insert": (100, 200)})
    msp.add_text("회의실", dxfattribs={"layer": "ROOM", "insert": (100, 200)})            # 같은 위치와 글자는 한 번
    msp.add_mtext("{\\C1;사무실}\\P201", dxfattribs={"layer": "ROOM", "insert": (3000, 4000)})
    for text, at in (("화장실", (10, 10)), ("A", (20, 20)), ("3500", (30, 30)), ("가" * 21, (40, 40)), ("EV홀", (50, 50))):
        msp.add_text(text, dxfattribs={"layer": "ARCH", "insert": at})
    msp.add_text("PIPE 한글", dxfattribs={"layer": "PIPE", "insert": (60, 60)})           # 다른 역할은 빠진다
    aligned = msp.add_text("대회의실", dxfattribs={"layer": "ROOM"})
    aligned.set_placement((500, 600), align=TextEntityAlignment.MIDDLE_CENTER)
    block = doc.blocks.new("RM")
    block.add_attdef("NAME", (0, 0))
    ref = msp.add_blockref("RM", (7000, 8000), dxfattribs={"layer": "ROOM"})
    ref.add_attrib("NAME", "101호", insert=(7000, 8000))
    hidden = ref.add_attrib("NAME", "숨김", insert=(7100, 8000))
    hidden.dxf.flags = 1
    result = make(doc)
    got = {(r["text"], r["x"], r["y"]) for r in result["rooms"]}
    assert got == {("회의실", 100.0, 200.0), ("사무실 201", 3000.0, 4000.0), ("화장실", 10.0, 10.0), ("EV홀", 50.0, 50.0),
                   ("대회의실", 500.0, 600.0), ("101호", 7000.0, 8000.0)}
    assert result["polylines"] == []
    assert result["bounds"] == {"minX": 10.0, "minY": 10.0, "maxX": 7000.0, "maxY": 8000.0}


def test_room_cap_keeps_room_layer_first(doc, monkeypatch):
    monkeypatch.setattr(bg, "MAX_ROOMS", 2)
    msp = doc.modelspace()
    for i in range(3):
        msp.add_text(f"배경{i}", dxfattribs={"layer": "ARCH", "insert": (i, 0)})
    msp.add_text("회의실", dxfattribs={"layer": "ROOM", "insert": (9, 9)})
    texts = [r["text"] for r in make(doc)["rooms"]]
    assert texts == ["회의실", "배경0"]


def test_empty_drawing_has_no_background(doc):
    assert make(doc) is None


def test_limits_raise(doc, monkeypatch):
    for i in range(3):
        doc.modelspace().add_line((i * 100, 0), (i * 100 + 50, 0), dxfattribs={"layer": "ARCH"})
    monkeypatch.setattr(bg, "MAX_RAW_POINTS", 5)
    with pytest.raises(bg.BackgroundLimit):
        make(doc)
    monkeypatch.setattr(bg, "MAX_RAW_POINTS", 100)
    monkeypatch.setattr(bg, "TIME_LIMIT_S", -1)
    with pytest.raises(bg.BackgroundLimit):
        make(doc)


def points_of(result):
    return [p for line in lines(result) for p in line]


def test_nonuniform_block_scale_flattens_in_final_units(doc):
    block = doc.blocks.new("S")
    block.add_circle((0, 0), 1000)
    doc.modelspace().add_blockref("S", (0, 0), dxfattribs={"layer": "ARCH", "xscale": 2})
    pts = points_of(make(doc))
    assert max(p[0] for p in pts) == pytest.approx(2000, abs=1) and min(p[0] for p in pts) == pytest.approx(-2000, abs=1)
    assert max(p[1] for p in pts) == pytest.approx(1000, abs=1) and min(p[1] for p in pts) == pytest.approx(-1000, abs=1)


def test_ellipse_in_scaled_block_stays_within_tolerance(doc):
    block = doc.blocks.new("E")
    block.add_ellipse((0, 0), major_axis=(100, 0), ratio=1.0)
    doc.modelspace().add_blockref("E", (0, 0), dxfattribs={"layer": "ARCH", "xscale": 100, "yscale": 100})
    result = make(doc)
    line = lines(result)[0]
    assert all(abs(math.hypot(*p) - 10000) < 5 for p in line)     # 베지어 근사 오차를 포함한다
    mids = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(line, line[1:])]
    assert all(10000 - math.hypot(*m) <= result["simplifiedToleranceMm"] + bg.CURVE_MM + 5 for m in mids)


def test_simplify_keeps_spike_that_returns_past_the_end(doc):
    doc.modelspace().add_lwpolyline([(0, 0), (1000, 0), (10, 0)], dxfattribs={"layer": "ARCH"})
    assert lines(make(doc)) == [[(0.0, 0.0), (1000.0, 0.0), (10.0, 0.0)]]


def test_time_is_checked_inside_simplify_and_before_return(doc, monkeypatch):
    doc.modelspace().add_lwpolyline([(i * 100, 30 * math.sin(i)) for i in range(50)], dxfattribs={"layer": "ARCH"})
    now = [0.0]
    monkeypatch.setattr(bg, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    original_rdp, original_simplify = bg._rdp, bg._simplify
    monkeypatch.setattr(bg, "_rdp", lambda *args: (now.__setitem__(0, 21.0), original_rdp(*args))[1])
    with pytest.raises(bg.BackgroundLimit):
        make(doc)
    now[0] = 0.0
    monkeypatch.setattr(bg, "_rdp", original_rdp)
    monkeypatch.setattr(bg, "_simplify", lambda *args: (r := original_simplify(*args), now.__setitem__(0, 21.0))[0])
    with pytest.raises(bg.BackgroundLimit):
        make(doc)


def test_json_bytes_stay_under_cap_and_room_text_is_cut(doc, monkeypatch):
    monkeypatch.setattr(bg, "MAX_BYTES", 3000)
    msp = doc.modelspace()
    msp.add_line((0, 0), (5000, 0), dxfattribs={"layer": "ARCH"})
    for i in range(60):
        msp.add_text("방" * 600, dxfattribs={"layer": "ROOM", "insert": (i * 100, 10)})
    result = make(doc)
    assert len(bg.to_json(result)) <= 3000 and result["rooms"] and len(lines(result)) == 1
    assert all(len(r["text"]) == bg.ROOM_TEXT_MAX for r in result["rooms"])
    assert [r["x"] for r in result["rooms"]] == [i * 100.0 for i in range(len(result["rooms"]))]       # 끝에서부터 뺀다


def test_endpoints_join_by_distance_not_rounded_cell(doc):
    msp = doc.modelspace()
    msp.add_line((-1000, 0), (0.049, 0), dxfattribs={"layer": "ARCH"})
    msp.add_line((0.051, 0), (1000, 0), dxfattribs={"layer": "ARCH"})
    assert len(lines(make(doc))) == 1


def test_closed_polyline_counts_at_junction(doc):
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (1000, 0), (1000, 1000), (0, 1000)], close=True, dxfattribs={"layer": "ARCH"})
    msp.add_line((-1000, 0), (0, 0), dxfattribs={"layer": "ARCH"})
    msp.add_line((0, -1000), (0, 0), dxfattribs={"layer": "ARCH"})
    assert len(lines(make(doc))) == 3


def test_near_identical_arcs_are_not_deduplicated(doc):
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0, 0.5), (1e6, 0, 0)], format="xyb", dxfattribs={"layer": "ARCH"})
    msp.add_lwpolyline([(0, 0, 0.50004), (1e6, 0, 0)], format="xyb", dxfattribs={"layer": "ARCH"})
    assert make(doc)["bounds"]["minY"] < -250_010       # 끝점이 같아 하나로 이어지지만 두 번째 호가 남는다(호 높이 250,020 mm)


def test_no_background_roles_skips_walking(doc, monkeypatch):
    doc.modelspace().add_line((0, 0), (1000, 0), dxfattribs={"layer": "ARCH"})
    monkeypatch.setattr(bg._Collector, "_visit", lambda *a: pytest.fail("개체를 돌면 안 된다"))
    assert make(doc, roles={"PIPE": "REFRIGERANT_PIPE"}) is None


def test_attrib_role_follows_its_own_layer(doc):
    block = doc.blocks.new("RM")
    block.add_attdef("NAME", (0, 0))
    msp = doc.modelspace()
    inside = msp.add_blockref("RM", (100, 100), dxfattribs={"layer": "ARCH"})
    inside.add_attrib("NAME", "방이름", insert=(100, 100), dxfattribs={"layer": "ROOM"})
    outside = msp.add_blockref("RM", (900, 900), dxfattribs={"layer": "ROOM"})
    outside.add_attrib("NAME", "배경속성", insert=(900, 900), dxfattribs={"layer": "ARCH"})
    inherited = msp.add_blockref("RM", (500, 500), dxfattribs={"layer": "ROOM"})
    inherited.add_attrib("NAME", "상속", insert=(500, 500))
    assert {r["text"] for r in make(doc)["rooms"]} == {"방이름", "상속"}


def test_fit_text_sits_at_midpoint_of_both_points(doc):
    text = doc.modelspace().add_text("회의실", dxfattribs={"layer": "ROOM"})
    text.set_placement((100, 0), (500, 0), align=TextEntityAlignment.FIT)
    assert [(r["x"], r["y"]) for r in make(doc)["rooms"]] == [(300.0, 0.0)]


def test_same_room_in_both_roles_counts_once_before_cap(doc, monkeypatch):
    monkeypatch.setattr(bg, "MAX_ROOMS", 2)
    msp = doc.modelspace()
    msp.add_text("회의실", dxfattribs={"layer": "ROOM", "insert": (100, 200)})
    msp.add_text("회의실", dxfattribs={"layer": "ARCH", "insert": (100, 200)})
    msp.add_text("복도", dxfattribs={"layer": "ARCH", "insert": (300, 200)})
    assert [r["text"] for r in make(doc)["rooms"]] == ["회의실", "복도"]


def test_big_entity_is_refused_before_expansion(doc, monkeypatch):
    doc.modelspace().add_lwpolyline([(i, 0) for i in range(10)], dxfattribs={"layer": "ARCH"})
    monkeypatch.setattr(bg, "MAX_RAW_POINTS", 5)
    monkeypatch.setattr(bg.geo, "polyline_points", lambda *args: pytest.fail("펼치기 전에 막아야 한다"))
    with pytest.raises(bg.BackgroundLimit):
        make(doc)


def test_unreadable_entity_is_counted_and_warned_once(doc, monkeypatch, caplog):
    for i in range(2):
        doc.modelspace().add_line((i * 100, 0), (i * 100 + 50, 0), dxfattribs={"layer": "ARCH"})
    original = bg.geo.polyline_points
    calls = []

    def flaky(e, matrix):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("깨진 개체")
        return original(e, matrix)

    monkeypatch.setattr(bg.geo, "polyline_points", flaky)
    with caplog.at_level(logging.WARNING, logger=bg.log.name):
        result = make(doc)
    assert len(lines(result)) == 1
    assert [r.getMessage() for r in caplog.records if r.name == bg.log.name] == ["배경 개체 1개를 읽지 못해 건너뜀"]


@pytest.fixture
def dxf(tmp_path, doc):
    doc.units = 4
    doc.modelspace().add_line((0, 0), (5000, 0), dxfattribs={"layer": "ARCH"})
    doc.modelspace().add_text("회의실", dxfattribs={"layer": "ROOM", "insert": (100, 200)})
    path = tmp_path / "plan.dxf"
    doc.saveas(path)
    return path


def analysis(roles=ROLES):
    return FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf", "input_json": {"layerRoles": roles}})


def test_job_uploads_background_and_flags_it(dxf):
    db, storage = analysis(), FakeStorage(dxf)
    assert jobs.run_once(db, storage)
    assert db.calls[-1][0] == "finish_analysis" and db.background == "analyses/a1/background-1.json"
    saved = json.loads(storage.uploaded["analyses/a1/background-1.json"])
    assert saved["polylines"] == [{"points": [[0.0, 0.0], [5000.0, 0.0]]}]      # 단위 없는 도면은 mm
    assert saved["rooms"] == [{"text": "회의실", "x": 100.0, "y": 200.0}]


def test_background_key_carries_attempt_number(dxf):
    db, storage = analysis(), FakeStorage(dxf)
    db.analysis["attempt"] = 3
    assert jobs.run_once(db, storage)
    assert db.background == "analyses/a1/background-3.json" and list(storage.uploaded) == [db.background]


def test_first_analysis_has_no_background(dxf):
    db, storage = analysis(roles=None), FakeStorage(dxf)
    db.analysis["input_json"] = {}
    jobs.run_once(db, storage)
    assert db.background is None and storage.uploaded == {}


@pytest.mark.parametrize("how", ["build", "limit", "upload"])
def test_background_failure_or_limit_keeps_analysis_in_review(dxf, monkeypatch, caplog, how):
    db, storage = analysis(), FakeStorage(dxf)
    if how == "build":
        monkeypatch.setattr(bg, "build", lambda *args: (_ for _ in ()).throw(RuntimeError("버그")))
    elif how == "limit":
        monkeypatch.setattr(bg, "MAX_RAW_POINTS", 1)
    else:
        storage.upload = lambda key, data: (_ for _ in ()).throw(OSError("S3 끊김"))
    assert jobs.run_once(db, storage)
    assert [c[0] for c in db.calls] == ["record_source", "finish_analysis"]
    assert db.background is None and storage.uploaded == {}
    assert "배경" in caplog.text
