"""A04A 건축 배경과 방 이름. 작은 DXF로 좌표, 선 묶기, 한도, 방 이름을 보고 작업 경로에서 실패가 분석을 막지 않는지 본다."""
import io
import json
import logging
import math
import types

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment
from ezdxf.lldxf.const import DXFValueError
from ezdxf.lldxf.tags import Tags
from ezdxf.lldxf.types import dxftag
from ezdxf.math import Vec3
from ezdxf.xclip import (
    ACAD_INVERTEDCLIP_ROUNDTRIP,
    ACAD_INVERTEDCLIP_ROUNDTRIP_COMPARE,
    XClip,
    new_roundtrip_xrecord,
)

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


def roundtrip(doc):
    stream = io.StringIO()
    doc.write(stream)
    stream.seek(0)
    return ezdxf.read(stream)


def set_clip_section(record, name, vertices):
    record.set_section(name, Tags(dxftag(10, Vec3(p)) for p in vertices))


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


@pytest.mark.parametrize("enabled", [True, False])
def test_nested_xclip_limits_background_lines_and_room_labels(doc, enabled):
    floor = doc.blocks.new("FLOOR")
    floor.add_line((-5, 5), (15, 5))
    floor.add_lwpolyline([(2, 2), (12, 2), (12, 8), (2, 8)])
    floor.add_text("예배실", dxfattribs={"insert": (6, 6)})
    floor.add_text("복도", dxfattribs={"insert": (3, 3)})
    floor.add_text("계단", dxfattribs={"insert": (12, 6)})

    wing = doc.blocks.new("WING")
    inner = XClip(wing.add_blockref("FLOOR", (10, 0)))
    inner.set_block_clipping_path([(0, 0), (10, 10)])
    outer = XClip(doc.modelspace().add_blockref("WING", (100, 200), dxfattribs={
        "layer": "ARCH", "rotation": 90,
    }))
    outer.set_block_clipping_path([(15, -5), (30, 15)])
    if not enabled:
        inner.disable_clipping()
        outer.disable_clipping()
    doc.modelspace().add_line((300, 0), (310, 0), dxfattribs={"layer": "ARCH"})

    result = make(doc, 100.0)
    assert [(30000, 0), (31000, 0)] in lines(result)
    if enabled:
        assert lines(result)[:3] == [
            [(9500, 21500), (9500, 22000)],
            [(9800, 21500), (9800, 22000)],
            [(9200, 22000), (9200, 21500)],
        ]
        assert result["rooms"] == [{"text": "예배실", "x": 9400, "y": 21600}]
    else:
        assert lines(result)[0] == [(9500, 20500), (9500, 22500)]
        assert {r["text"] for r in result["rooms"]} == {"예배실", "복도", "계단"}


def test_inverted_xclip_hides_inside_of_boundary(doc):
    block = doc.blocks.new("FLOOR")
    block.add_line((0, 0), (1000, 0))
    block.add_text("복도", dxfattribs={"insert": (500, 0)})
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (100, 0), dxfattribs={"layer": "ARCH"}))
    clip.set_block_clipping_path([(300, -100), (700, 100)])
    clip.invert_clipping_path([(-100, -200), (1100, 200)], ignore_acad_compatibility=True)

    result = make(doc)
    assert lines(result) == [[(100, 0), (400, 0)], [(800, 0), (1100, 0)]]
    assert result["rooms"] == []


@pytest.mark.parametrize(("compare", "swap_boundaries"), [
    (None, False),
    ([], False),
    ([(-100, -200), (1100, 200)], False),
    ([(-100, -200), (1100, 200)], True),
])
def test_inverted_xclip_expands_saved_diagonal_before_rotation(doc, compare, swap_boundaries):
    block = doc.blocks.new("FLOOR")
    insert = doc.modelspace().add_blockref("FLOOR", (100, 50), dxfattribs={
        "layer": "ARCH", "rotation": 45,
    })
    inverse = insert.matrix44()
    inverse.inverse()
    block.add_line(inverse.transform((0, 0)), inverse.transform((1000, 0)))
    block.add_text("복도", dxfattribs={"insert": inverse.transform((500, 0))})
    block.add_text("계단", dxfattribs={"insert": inverse.transform((100, 0))})

    clip = XClip(insert)
    primary, saved = [(-100, -200), (1100, 200)], [(300, -200), (700, 200)]
    if swap_boundaries:
        primary, saved = saved, primary
    clip.set_block_clipping_path(primary)
    spatial = clip.get_spatial_filter()
    spatial.set_inverse_insert_matrix(inverse)
    record = new_roundtrip_xrecord(spatial)
    set_clip_section(record, ACAD_INVERTEDCLIP_ROUNDTRIP, saved)
    if compare is not None:
        set_clip_section(record, ACAD_INVERTEDCLIP_ROUNDTRIP_COMPARE, compare)

    result = make(roundtrip(doc))
    assert lines(result) == [[(0, 0), (300, 0)], [(700, 0), (1000, 0)]]
    assert result["rooms"] == [{"text": "계단", "x": 100, "y": 0}]


@pytest.mark.parametrize("damage", ["zero", "one", "flat", "empty_inner", "compare_only", "unrelated"])
def test_xclip_with_incomplete_boundary_keeps_block_under_parent_clip(doc, damage):
    floor = doc.blocks.new("FLOOR")
    floor.add_line((-100, 50), (600, 50))
    floor.add_text("복도", dxfattribs={"insert": (250, 50)})
    wing = doc.blocks.new("WING")
    clip = XClip(wing.add_blockref("FLOOR", (0, 0)))
    clip.set_block_clipping_path([(200, 0), (300, 100)])
    spatial = clip.get_spatial_filter()
    if damage in ("zero", "one"):
        with pytest.raises(DXFValueError):
            spatial.set_boundary_vertices([] if damage == "zero" else [(0, 0)])
    elif damage == "flat":
        spatial.set_boundary_vertices([(200, 0), (200, 100)])
    else:
        record = new_roundtrip_xrecord(spatial)
        if damage == "empty_inner":
            set_clip_section(record, ACAD_INVERTEDCLIP_ROUNDTRIP, [])
        if damage != "unrelated":
            set_clip_section(record, ACAD_INVERTEDCLIP_ROUNDTRIP_COMPARE, [(-100, -100), (600, 200)])
        else:
            set_clip_section(record, "UNRELATED", [(0, 0)])

    parent = XClip(doc.modelspace().add_blockref("WING", (100, 0), dxfattribs={"layer": "ARCH"}))
    parent.set_block_clipping_path([(0, 0), (500, 100)])
    result = make(roundtrip(doc))
    expected = [[(300, 50), (400, 50)]] if damage == "unrelated" else [[(100, 50), (600, 50)]]
    assert lines(result) == expected
    assert result["rooms"] == [{"text": "복도", "x": 350, "y": 50}]


def test_rotated_xclip_expands_saved_diagonal_before_nested_transform(doc):
    floor = doc.blocks.new("FLOOR")
    wing = doc.blocks.new("WING")
    child = wing.add_blockref("FLOOR", (100, 50), dxfattribs={"rotation": 45})
    inverse = child.matrix44()
    inverse.inverse()
    floor.add_line(inverse.transform((-100, 250)), inverse.transform((1100, 250)))
    floor.add_text("복도", dxfattribs={"insert": inverse.transform((500, 500))})
    floor.add_text("계단", dxfattribs={"insert": inverse.transform((500, -100))})
    clip = XClip(child)
    clip.set_block_clipping_path([(0, 0), (1000, 1000)])
    clip.get_spatial_filter().set_inverse_insert_matrix(inverse)
    parent = XClip(doc.modelspace().add_blockref("WING", (100, 200), dxfattribs={
        "layer": "ARCH", "rotation": 90, "xscale": 2, "yscale": 3,
    }))
    parent.set_block_clipping_path([(100, -500), (900, 1000)])

    result = make(roundtrip(doc), 10.0)
    assert lines(result) == [[(-6500, 4000), (-6500, 20000)]]
    assert result["rooms"] == [{"text": "복도", "x": -14000, "y": 12000}]


@pytest.mark.parametrize(("boundary", "origin", "rotation"), [
    ([(0, 0), (100, 0), (0, 1e-11)], (0, 0), 0),
    ([(0, 0), (100, 0), (0, 1e-11), (0, 0)], (0, 0), 0),
    ([(0, 0), (100, 5e-12)], (0, 0), 0),
    ([(100, 100), (200, 200), (400, 400)], (1000, 1000), 15),
    ([(100, 100), (200, 200), (400, 400)], (10_000_000, 10_000_000), 15),
])
def test_xclip_ignores_degenerate_boundary(doc, boundary, origin, rotation):
    block = doc.blocks.new("FLOOR")
    block.add_line((0, 0), (100, 0))
    block.add_text("복도", dxfattribs={"insert": (50, 0)})
    insert = doc.modelspace().add_blockref("FLOOR", origin, dxfattribs={
        "layer": "ARCH", "rotation": rotation,
    })
    expected = make(doc)
    XClip(insert).set_block_clipping_path(boundary)

    assert make(roundtrip(doc)) == expected


def test_xclip_applies_to_block_contents_but_only_parent_clips_own_attrib(doc):
    floor = doc.blocks.new("FLOOR")
    floor.add_text("복도", dxfattribs={"insert": (50, 50)})
    floor.add_text("계단", dxfattribs={"insert": (250, 50)})
    wing = doc.blocks.new("WING")
    child = wing.add_blockref("FLOOR", (100, 0))
    child.add_attrib("CHILD_VISIBLE", "101호", (350, 50), dxfattribs={"layer": "ROOM"})
    child.add_attrib("CHILD_HIDDEN", "102호", (700, 50), dxfattribs={"layer": "ROOM"})
    XClip(child).set_block_clipping_path([(0, 0), (100, 100)])
    parent = doc.modelspace().add_blockref("WING", (1000, 0), dxfattribs={"layer": "ARCH"})
    parent.add_attrib("PARENT_VISIBLE", "201호", (1700, 50), dxfattribs={"layer": "ROOM"})
    XClip(parent).set_block_clipping_path([(0, 0), (500, 100)])

    result = make(roundtrip(doc))
    assert result["rooms"] == [
        {"text": "201호", "x": 1700, "y": 50},
        {"text": "101호", "x": 1350, "y": 50},
        {"text": "복도", "x": 1150, "y": 50},
    ]


def test_inverted_xclip_keeps_geometry_beyond_compare_bounds(doc):
    block = doc.blocks.new("FLOOR")
    block.add_line((-900, 0), (1900, 0))
    block.add_lwpolyline([(1900, 50), (1500, 50), (1500, 400)])
    block.add_line((100, 100), (900, 100))
    block.add_text("계단", dxfattribs={"insert": (1500, 50)})
    block.add_text("입구", dxfattribs={"insert": (500, 100)})
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (0, 0), dxfattribs={"layer": "ARCH"}))
    clip.set_block_clipping_path([(300, -100), (700, 100)])
    clip.invert_clipping_path([(-100, -200), (1100, 200)], ignore_acad_compatibility=True)

    result = make(roundtrip(doc))
    assert lines(result) == [
        [(-900, 0), (300, 0)],
        [(700, 0), (1900, 0)],
        [(1900, 50), (1500, 50), (1500, 400)],
        [(100, 100), (900, 100)],
    ]
    assert result["rooms"] == [{"text": "계단", "x": 1500, "y": 50}, {"text": "입구", "x": 500, "y": 100}]


def test_inverted_concave_xclip_preserves_visible_runs_in_original_direction(doc):
    block = doc.blocks.new("FLOOR")
    block.add_lwpolyline([(1100, 500), (500, 500), (-100, 500)])
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (0, 0), dxfattribs={"layer": "ARCH"}))
    clip.set_block_clipping_path([
        (0, 0), (1000, 0), (1000, 1000), (700, 1000),
        (700, 300), (300, 300), (300, 1000), (0, 1000),
    ])
    clip.invert_clipping_path([(-10, -10), (1010, 1010)], ignore_acad_compatibility=True)

    assert lines(make(roundtrip(doc))) == [
        [(1100, 500), (1000, 500)],
        [(700, 500), (500, 500), (300, 500)],
        [(0, 500), (-100, 500)],
    ]


def test_inverted_xclip_keeps_saved_polygon_when_bounds_match(doc):
    block = doc.blocks.new("FLOOR")
    block.add_line((-500, 500), (1500, 500))
    block.add_text("중앙", dxfattribs={"insert": (500, 500)})
    block.add_text("모서리", dxfattribs={"insert": (100, 100)})
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (0, 0), dxfattribs={"layer": "ARCH"}))
    clip.set_block_clipping_path([(500, 0), (1000, 500), (500, 1000), (0, 500)])
    clip.invert_clipping_path([(0, 0), (1000, 1000)], ignore_acad_compatibility=True)

    result = make(roundtrip(doc))
    assert lines(result) == [[(-500, 500), (0, 500)], [(1000, 500), (1500, 500)]]
    assert result["rooms"] == [{"text": "모서리", "x": 100, "y": 100}]


@pytest.mark.parametrize(("rotation", "origin"), [
    *((angle, (100, 200)) for angle in range(0, 360, 5)),
    (5, (10_000_000, 10_000_000)),
])
def test_inverted_concave_xclip_hides_segments_touching_inside_corner(doc, rotation, origin):
    block = doc.blocks.new("FLOOR")
    block.add_line((-100, 700), (700, -100))
    block.add_line((200, 400), (400, 200))
    block.add_line((-100, 300), (1100, 300))
    room_labels = {"복도": (500, 300), "창고": (300, 500), "계단": (1000, 500), "입구": (250, 0)}
    for name, position in room_labels.items():
        block.add_text(name, dxfattribs={"insert": position})
    block.add_text("중앙", dxfattribs={"insert": (500, 150)})
    insert = doc.modelspace().add_blockref("FLOOR", origin, dxfattribs={
        "layer": "ARCH", "rotation": rotation,
    })
    clip = XClip(insert)
    clip.set_block_clipping_path([
        (0, 0), (1000, 0), (1000, 1000), (700, 1000),
        (700, 300), (300, 300), (300, 1000), (0, 1000),
    ])
    clip.invert_clipping_path([(-10, -10), (1010, 1010)], ignore_acad_compatibility=True)

    expected = [
        [(-100, 700), (0, 600)],
        [(600, 0), (700, -100)],
        [(-100, 300), (0, 300)],
        [(300, 300), (700, 300)],
        [(1000, 300), (1100, 300)],
    ]
    matrix = insert.matrix44()
    result = make(roundtrip(doc))
    assert lines(result) == [
        [(round(point.x, 1), round(point.y, 1)) for point in matrix.transform_vertices(run)]
        for run in expected
    ]
    assert [room["text"] for room in result["rooms"]] == list(room_labels)


@pytest.mark.parametrize("inverted", [False, True])
@pytest.mark.parametrize("rotation", [5, 15, 20, 25, 35, 50, 65, 130, 180])
def test_rotated_xclip_keeps_short_lines_and_rooms_on_a_long_edge(doc, rotation, inverted):
    block = doc.blocks.new("FLOOR")
    block.add_line((20000, 0), (20100, 0))
    block.add_text("복도", dxfattribs={"insert": (12345, 0)})
    insert = doc.modelspace().add_blockref("FLOOR", (100_000, 100_000), dxfattribs={
        "layer": "ARCH", "rotation": rotation,
    })
    clip = XClip(insert)
    clip.set_block_clipping_path([(0, 0), (50000, 50000)])
    if inverted:
        clip.invert_clipping_path([(-100, -100), (50100, 50100)], ignore_acad_compatibility=True)

    result = make(roundtrip(doc))
    expected = [(round(p.x, 1), round(p.y, 1)) for p in insert.matrix44().transform_vertices([
        (20000, 0), (20100, 0),
    ])]
    assert lines(result) == [expected]
    assert [room["text"] for room in result["rooms"]] == ["복도"]


@pytest.mark.parametrize("rotation", [120, 215, 225, 240, 250, 280])
def test_rotated_concave_xclip_keeps_segments_inside_and_on_boundary(doc, rotation):
    block = doc.blocks.new("FLOOR")
    block.add_line((-100, 300), (1100, 300))
    block.add_line((200, 200), (500, 500))
    insert = doc.modelspace().add_blockref("FLOOR", (100, 200), dxfattribs={
        "layer": "ARCH", "rotation": rotation,
    })
    XClip(insert).set_block_clipping_path([
        (0, 0), (1000, 0), (1000, 1000), (700, 1000),
        (700, 300), (300, 300), (300, 1000), (0, 1000),
    ])

    matrix = insert.matrix44()
    assert lines(make(roundtrip(doc))) == [
        [(round(point.x, 1), round(point.y, 1)) for point in matrix.transform_vertices(run)]
        for run in [[(0, 300), (1000, 300)], [(200, 200), (300, 300)]]
    ]


def test_xclip_keeps_boundary_geometry_after_conversion_to_mm(doc):
    block = doc.blocks.new("FLOOR")
    block.add_line((0, 10), (10, 10))
    block.add_text("복도", dxfattribs={"insert": (5, 10)})
    insert = doc.modelspace().add_blockref("FLOOR", (123.456, 123.456), dxfattribs={"layer": "ARCH"})
    XClip(insert).set_block_clipping_path([(0, 0), (10, 10)])

    result = make(roundtrip(doc), 1000)
    assert lines(result) == [[(123456, 133456), (133456, 133456)]]
    assert result["rooms"] == [{"text": "복도", "x": 128456, "y": 133456}]


def test_xclip_keeps_boundary_geometry_after_nested_rotation(doc):
    block = doc.blocks.new("FLOOR")
    block.add_line((0, 0), (1000, 0))
    block.add_text("복도", dxfattribs={"insert": (500, 0)})
    wing = doc.blocks.new("WING")
    wing.add_blockref("FLOOR", (1000, 1000), dxfattribs={"rotation": 180})
    insert = doc.modelspace().add_blockref("WING", (0, 0), dxfattribs={"layer": "ARCH"})
    XClip(insert).set_block_clipping_path([(0, 0), (1000, 1000)])

    result = make(roundtrip(doc))
    assert lines(result) == [[(1000, 1000), (0, 1000)]]
    assert result["rooms"] == [{"text": "복도", "x": 500, "y": 1000}]


@pytest.mark.parametrize(("rotation", "half_span"), [(30, 500_000), (359, 300_000)])
def test_inverted_concave_xclip_cuts_long_line_through_corner(doc, rotation, half_span):
    block = doc.blocks.new("FLOOR")
    start, end = (300 - half_span, 300 + half_span), (300 + half_span, 300 - half_span)
    block.add_line(start, end)
    insert = doc.modelspace().add_blockref("FLOOR", (100, 200), dxfattribs={
        "layer": "ARCH", "rotation": rotation,
    })
    clip = XClip(insert)
    clip.set_block_clipping_path([
        (0, 0), (1000, 0), (1000, 1000), (700, 1000),
        (700, 300), (300, 300), (300, 1000), (0, 1000),
    ])
    clip.invert_clipping_path([(-10, -10), (1010, 1010)], ignore_acad_compatibility=True)

    matrix = insert.matrix44()
    assert lines(make(roundtrip(doc))) == [
        [(round(p.x, 1), round(p.y, 1)) for p in matrix.transform_vertices(run)]
        for run in [[start, (0, 600)], [(600, 0), end]]
    ]


@pytest.mark.parametrize(("boundary", "rotation", "half_span", "y"), [
    ([(0, 0), (1000, 1000)], 20, 5_000_000, 0),
    ([(0, 0), (1000, 0), (1000, 1000), (700, 1000),
      (700, 300), (300, 300), (300, 1000), (0, 1000)], 30, 1_500_000, 300),
])
def test_xclip_keeps_long_lines_along_rotated_edges(doc, boundary, rotation, half_span, y):
    block = doc.blocks.new("FLOOR")
    block.add_line((-half_span, y), (half_span, y))
    insert = doc.modelspace().add_blockref("FLOOR", (100, 200), dxfattribs={
        "layer": "ARCH", "rotation": rotation,
    })
    XClip(insert).set_block_clipping_path(boundary)

    matrix = insert.matrix44()
    assert lines(make(roundtrip(doc))) == [
        [(round(p.x, 1), round(p.y, 1)) for p in matrix.transform_vertices([(0, y), (1000, y)])],
    ]


@pytest.mark.parametrize("boundary", [[(0, 0), (1000, 1000)], [(0, 0), (1000, 0), (500, 1000)]])
def test_xclip_keeps_polyline_on_boundary(doc, boundary):
    block = doc.blocks.new("FLOOR")
    block.add_lwpolyline([(-100, 0), (300, 0), (1200, 0)])
    block.add_lwpolyline([(-100, -1), (300, -1), (1200, -1)])
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (0, 0), dxfattribs={"layer": "ARCH"}))
    clip.set_block_clipping_path(boundary)

    assert lines(make(doc)) == [[(0, 0), (1000, 0)]]


@pytest.mark.parametrize("inverted", [True, False])
def test_xclip_simplification_does_not_cross_hidden_area(doc, inverted):
    block = doc.blocks.new("FLOOR")
    visible = [(100, 505), (295, 499), (705, 499), (900, 505)]
    block.add_lwpolyline(visible)
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (0, 0), dxfattribs={"layer": "ARCH"}))
    if inverted:
        clip.set_block_clipping_path([(300, 500), (700, 1000)])
        clip.invert_clipping_path([(0, 0), (1000, 1200)], ignore_acad_compatibility=True)
    else:
        clip.set_block_clipping_path([
            (0, 0), (1000, 0), (1000, 1000), (700, 1000),
            (700, 500), (300, 500), (300, 1000), (0, 1000),
        ])

    assert lines(make(doc)) == [visible]


def test_xclip_does_not_join_lines_from_different_boundaries(doc):
    left = doc.blocks.new("LEFT")
    right = doc.blocks.new("RIGHT")
    left.add_line((100, 495), (500, 500))
    right.add_line((500, 500), (900, 509))
    msp = doc.modelspace()
    XClip(msp.add_blockref("LEFT", (0, 0), dxfattribs={"layer": "ARCH"})).set_block_clipping_path([(0, 0), (500, 500)])
    XClip(msp.add_blockref("RIGHT", (0, 0), dxfattribs={"layer": "ARCH"})).set_block_clipping_path([(500, 0), (1000, 1000)])

    assert lines(make(doc)) == [[(100, 495), (500, 500)], [(500, 500), (900, 509)]]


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


def test_recommendation_diagram_lines_are_visible_only_in_the_source_frame(doc):
    msp = doc.modelspace()
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "ARCH"})
    msp.add_line((1000, 0), (1100, 0), dxfattribs={"layer": "P"})
    msp.add_line((0, 10), (100, 10), dxfattribs={"layer": "P"})
    roles = {"ARCH": "ARCH_BACKGROUND", "P": "REFRIGERANT_PIPE"}
    result = bg.build(doc, roles, 1, [(-1,-1,101,20)], [(999,-1,1101,20)])
    assert {tuple(map(tuple, line["points"])) for line in result["polylines"]} == {
        ((0.0, 0.0), (100.0, 0.0)), ((1000.0, 0.0), (1100.0, 0.0))}


def test_clipped_block_lines_remain_in_floor_frame(doc):
    floor = doc.blocks.new("FLOOR")
    floor.add_line((-5, 5), (15, 5))
    clip = XClip(doc.modelspace().add_blockref("FLOOR", (100, 0), dxfattribs={"layer": "ARCH"}))
    clip.set_block_clipping_path([(0, 0), (10, 10)])
    result = bg.build(doc, ROLES, 1, [(99, -1, 111, 11)])
    assert lines(result) == [[(100., 5.), (110., 5.)]]


def test_background_budget_keeps_plan_floors_and_diagram(doc, monkeypatch):
    msp = doc.modelspace()
    for x, layer in [(0, "ARCH"), (200, "ARCH"), (400, "PIPE")]:
        for y in range(10):
            msp.add_line((x, y*10), (x+100, y*10), dxfattribs={"layer": layer})
    monkeypatch.setattr(bg, "MAX_POINTS", 12)
    result = bg.build(doc, ROLES | {"PIPE": "REFRIGERANT_PIPE"}, 1,
                      [(-1,-1,101,100), (199,-1,301,100)], [(399,-1,501,100)])
    assert sum(map(len, lines(result))) <= 12
    assert {line[0][0] for line in lines(result)} == {0, 200, 400}


def test_diagram_evidence_has_priority_at_collection_and_final_budget(doc, monkeypatch):
    msp = doc.modelspace()
    block = doc.blocks.new("PIPE_DETAIL")
    block.add_line((0, 0), (2, 0), dxfattribs={"layer": "PIPE"})
    msp.add_blockref(block.name, (410, 10))
    msp.add_line((410, 20), (413, 20), dxfattribs={"layer": "BRANCH"})
    msp.add_line((410, 30), (414, 30), dxfattribs={"layer": "LABEL"})
    for x in (0, 400):
        for y in range(5):
            msp.add_line((x, y*10), (x+100, y*10), dxfattribs={"layer": "ARCH"})
    roles = ROLES | {"PIPE": "REFRIGERANT_PIPE", "BRANCH": "BRANCH_FITTING", "LABEL": "UNIT_LABEL"}
    monkeypatch.setattr(bg, "MAX_POINTS", 12)
    result = bg.build(doc, roles, 1, [(-1,-1,101,50)], [(399,-1,501,50)])
    kept = {frozenset(line) for line in lines(result)}
    for y, end in ((10, 412), (20, 413), (30, 414)):
        assert frozenset(((410., float(y)), (float(end), float(y)))) in kept
    assert any(line[0][0] == 0 for line in lines(result))
    assert sum(map(len, lines(result))) <= 12


def test_lats_room_boundary_in_unknown_layer_is_visible(doc):
    doc.appids.new("LATS_BOUNDARY")
    msp = doc.modelspace()
    for x, boundary_type in [(0, 2), (1000, 1)]:
        shape = msp.add_lwpolyline([(x, 0), (x+100, 0), (x+100, 100), (x, 100)], close=True,
                                   dxfattribs={"layer": "NOTSET"})
        shape.set_xdata("LATS_BOUNDARY", [(1070, boundary_type), (1070, 1)])
    assert lines(make(doc, roles={})) == [[(0., 0.), (100., 0.), (100., 100.), (0., 100.), (0., 0.)]]


def test_dense_lines_outside_floor_do_not_remove_visible_curves(doc, monkeypatch):
    msp = doc.modelspace()
    unused = doc.blocks.new("UNUSED")
    for i in range(20):
        unused.add_line((0,i), (10,i), dxfattribs={"layer":"ARCH"})
        msp.add_line((1000,i), (1100,i), dxfattribs={"layer":"ARCH"})
    msp.add_circle((0,0), 100, dxfattribs={"layer":"ARCH"})
    monkeypatch.setattr(bg, "MAX_POINTS", 12)
    result = bg.build(doc, ROLES, 1, [(-101,-101,101,101)])
    assert len(lines(result)) == 1 and len(lines(result)[0]) >= 3


@pytest.mark.parametrize("straight_count", [12,20])
def test_dense_floor_does_not_remove_curves_from_other_floor(doc, monkeypatch, straight_count):
    msp = doc.modelspace()
    for i in range(straight_count):
        msp.add_line((0,i*10),(100,i*10),dxfattribs={"layer":"ARCH"})
    msp.add_circle((1000,0),100,dxfattribs={"layer":"ARCH"})
    monkeypatch.setattr(bg,"MAX_POINTS",12)
    result = bg.build(doc,ROLES,1,[(-1,-1,101,191),(899,-101,1101,101)])
    kept=lines(result)
    assert sum(map(len,kept))<=12
    assert any(all(x<101 for x,y in line) for line in kept)
    assert any(all(x>899 for x,y in line) and len(line)>=3 for line in kept)


def test_curves_outside_floor_are_rejected_before_expansion(doc, monkeypatch):
    msp=doc.modelspace()
    for i in range(10):
        msp.add_arc((1000+i*100,1000),50,0,180,dxfattribs={"layer":"ARCH"})
    msp.add_circle((0,0),50,dxfattribs={"layer":"ARCH"})
    expanded=[]
    original=bg.make_path

    def count(entity):
        expanded.append(entity.dxftype())
        return original(entity)

    monkeypatch.setattr(bg,"make_path",count)
    assert lines(bg.build(doc,ROLES,1,[(-100,-100,100,100)]))
    assert expanded==["CIRCLE"]


def test_block_bounds_are_shared_between_plan_and_diagram(doc, monkeypatch):
    block=doc.blocks.new("BACK")
    block.add_line((0,0),(100,0),dxfattribs={"layer":"ARCH"})
    msp=doc.modelspace()
    msp.add_blockref(block.name,(0,0))
    msp.add_blockref(block.name,(1000,0))
    calls=[]
    original=bg.cad_sheets._local_bounds

    def count(key,entities,cache):
        calls.append(key)
        return original(key,entities,cache)

    monkeypatch.setattr(bg.cad_sheets,"_local_bounds",count)
    result=bg.build(doc,ROLES,1,[(-1,-1,101,1)],[(999,-1,1101,1)])
    assert len(lines(result))==2 and len(calls)==1


def test_visible_clip_bounds_skip_block_extent_calculation(doc, monkeypatch):
    block=doc.blocks.new("CLIPPED")
    block.add_line((-10,0),(10,0),dxfattribs={"layer":"ARCH"})
    msp=doc.modelspace()
    clip=XClip(msp.add_blockref(block.name,(1000,0)))
    clip.set_block_clipping_path([(-10,-10),(10,10)])
    msp.add_line((0,0),(100,0),dxfattribs={"layer":"ARCH"})
    monkeypatch.setattr(bg.cad_sheets,"_local_bounds",lambda *args:pytest.fail("잘린 블록 전체 범위를 계산함"))
    result=bg.build(doc,ROLES,1,[(-1,-1,101,1)])
    assert lines(result)==[[(0.,0.),(100.,0.)]]


def test_point_budget_splits_long_lines_across_floors():
    source = [[(x, y) for y in range(5)] for x in (0,100)]
    kept = bg._limit_lines(source, 8, lambda: None, [(-1,-1,1,5), (99,-1,101,5)])
    assert sum(map(len, kept)) == 8
    assert {line[0][0] for line in kept} == {0,100}
    assert all(any(all(point in original for point in line) for original in source) for line in kept)


def test_diagram_evidence_survives_plan_background_limit(doc, monkeypatch):
    msp = doc.modelspace()
    for y in (0, 10, 20):
        msp.add_line((0, y), (100, y), dxfattribs={"layer": "ARCH"})
    msp.add_line((1000, 0), (1100, 0), dxfattribs={"layer": "P"})
    monkeypatch.setattr(bg, "MAX_RAW_POINTS", 5)
    result = bg.build(doc, {"ARCH": "ARCH_BACKGROUND", "P": "REFRIGERANT_PIPE"}, 1,
                      [(-1,-1,101,21)], [(999,-1,1101,20)])
    assert lines(result) == [[(1000.0, 0.0), (1100.0, 0.0)]]


def test_diagram_direct_evidence_survives_background_curve_limit(doc, monkeypatch):
    msp=doc.modelspace()
    msp.add_line((0,0),(100,0),dxfattribs={"layer":"ARCH"})
    msp.add_line((1000,0),(1100,0),dxfattribs={"layer":"PIPE"})
    msp.add_circle((1050,0),10,dxfattribs={"layer":"ARCH"})
    original=bg._Collector._line

    def line(collector,entity,kind,*args):
        if collector.diagram_frames and kind == 'CIRCLE':
            raise bg.BackgroundLimit("곡선 수집 제한")
        return original(collector,entity,kind,*args)

    monkeypatch.setattr(bg._Collector,"_line",line)
    result=bg.build(doc,ROLES|{"PIPE":"REFRIGERANT_PIPE"},1,[(-1,-1,101,1)],[(999,-1,1101,1)])
    assert {tuple(line) for line in lines(result)}=={((0.,0.),(100.,0.)),((1000.,0.),(1100.,0.))}


def test_diagram_direct_lines_survive_block_collection_limit(doc, monkeypatch):
    block=doc.blocks.new("MANY")
    block.add_line((0,0),(100,0),dxfattribs={"layer":"ARCH"})
    msp=doc.modelspace()
    msp.add_blockref(block.name,(1000,0))
    msp.add_line((0,0),(100,0),dxfattribs={"layer":"ARCH"})
    msp.add_line((1000,10),(1100,10),dxfattribs={"layer":"PIPE"})
    original=bg._Collector._insert

    def insert(collector,*args):
        if collector.diagram_frames:
            raise bg.BackgroundLimit("블록 수집 제한")
        return original(collector,*args)

    monkeypatch.setattr(bg._Collector,"_insert",insert)
    result=bg.build(doc,ROLES|{"PIPE":"REFRIGERANT_PIPE"},1,[(-1,-1,101,1)],[(999,-1,1101,20)])
    assert {tuple(line) for line in lines(result)}=={((0.,0.),(100.,0.)),((1000.,10.),(1100.,10.))}


def test_diagram_background_skips_blocks_outside_source_by_transformed_bounds(doc, monkeypatch):
    block = doc.blocks.new("source-offset")
    block.add_line((1000, 0), (1100, 0), dxfattribs={"layer": "P"})
    for x in (0, 5000, 10000):
        doc.modelspace().add_blockref(block.name, (x, 0))
    seen = []
    original = bg._Collector._line

    def count(collector, entity, kind, matrix, frames=None, priority=0):
        seen.append(entity.dxf.handle)
        return original(collector, entity, kind, matrix, frames, priority)

    monkeypatch.setattr(bg._Collector, "_line", count)
    result = bg._build(doc, {"P": "REFRIGERANT_PIPE"}, 1, diagram_frames=[(999, -1, 1101, 1)])
    assert lines(result) == [[(1000.0, 0.0), (1100.0, 0.0)]]
    assert len(seen) == 1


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
