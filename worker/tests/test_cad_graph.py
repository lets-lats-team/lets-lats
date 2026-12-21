"""S3 연결, S4 측정, S7 검토 항목 (PR 12 SYSTEM-GRAPH). 합성 DXF로 대상 도면(도면 A)의 구조를 흉내 낸다.

층 평면은 블록(지붕층 R, 2층 F2, 1층 F1)이고 장비와 분기관 접속점, DVM 확장 데이터 입상 피트, 관경 기호와 인출선, 기호표, 장비 표기가 있다.
계통: 실외기(지붕) → 입상 2층 → 분기관 J1 → (실내기 A, 분기관 J2 → (실내기 B, 실내기 C))
"""
import json
import math
import os
from pathlib import Path

import ezdxf
import pytest

from worker import cad_graph as cg
from worker.export.shd_archive import read_shd, verify_tree, write_shd
from worker.export.shd_tree import build_tree

ROLES = {"PIPE": "REFRIGERANT_PIPE", "OD": "UNIT_LABEL", "ID": "UNIT_LABEL", "J": "BRANCH_FITTING", "TAG": "PIPE_TAG",
         "LEG": "LEGEND_TABLE", "MARK": "UNIT_LABEL", "PIT": "UNKNOWN", "DRAIN": "DRAIN_PIPE"}
ARC = math.tan(math.radians(90) / 4)          # 90도 원호의 볼록 값


def xdata(e, **values):
    tags = []
    for k, v in values.items():
        tags += [(1000, k), (1071, v) if isinstance(v, int) else (1000, v)]
    e.set_xdata("DVM", tags)


def drawing(*, idu_c_kind="INDOOR", c_end=(3000, 3200), extra_pipes=(), exit_tag=("B", "E", "2.00"),
            j2_tags=(("B", "D", "0.95"),), j2_leader=True, legend_extra=(), insunits=4, extra_marks=(), second_floor_pit=True, c_pipe=True,
            roof_tag=("B", "E", "2.00"), roof_parent=0, j2_decoy=False, f1_scale=(1, 1), dup_root=False):
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = insunits
    doc.appids.new("DVM")
    for name in ROLES:
        doc.layers.add(name)
    unit = doc.blocks.new("UNITB")
    unit.add_circle((0, 0), 50)
    pit = doc.blocks.new("PITB")
    pit.add_circle((0, 0), 75)
    for dx, dy in ((-75, -75), (75, -75), (-75, 75), (75, 75)):
        pit.add_point((dx, dy), dxfattribs={"layer": "PIT"})       # 외곽 점(옆 피트 접속점과 겹칠 수 있다)
    joint = doc.blocks.new("JB")
    for p in ((0, 0), (-100, 100), (100, 100)):
        joint.add_point(p)
    mark = doc.blocks.new("MK")
    tagb = doc.blocks.new("TAGB")
    for name in ("MNAME", "CAP", "INAME", "NO"):
        mark.add_attdef(name, (0, 0))
    for name in ("L", "G", "T"):
        tagb.add_attdef(name, (0, 0))

    def put_mark(block, at, model, cap, name, no):
        ref = block.add_blockref("MK", at, dxfattribs={"layer": "MARK"})
        for tag, text in (("MNAME", model), ("CAP", cap), ("INAME", name), ("NO", no)):
            ref.add_attrib(tag, text, dxfattribs={"layer": "MARK"})

    def put_tag(block, at, values, leader_to=None):
        ref = block.add_blockref("TAGB", at, dxfattribs={"layer": "TAG"})
        for tag, text in zip(("L", "G", "T"), values):
            ref.add_attrib(tag, text, dxfattribs={"layer": "TAG"})
        if leader_to:
            block.add_lwpolyline([(at[0] + 100, at[1]), leader_to], dxfattribs={"layer": "TAG"})

    def pipe(block, points):
        block.add_lwpolyline(points, format="xyb", dxfattribs={"layer": "PIPE"})

    def put_pit(block, pit_id, parent):
        xdata(block.add_blockref("PITB", (1000, 1000), dxfattribs={"layer": "PIT"}), PIT_ID=pit_id, PARENT_PITID=parent)

    roof, f2, f1 = doc.blocks.new("R"), doc.blocks.new("F2"), doc.blocks.new("F1")
    xdata(roof.add_blockref("UNITB", (0, 0), dxfattribs={"layer": "OD"}), OBJECT_TYPE="OUTDOOR", SYSTEM_ID="7")
    put_mark(roof, (0, -500), "AM.AXVHHH1", "080", "실외기1", "1")
    pipe(roof, [(0, 0, 0), (1000, 0, 0), (1000, 1000, 0)])
    put_tag(roof, (500, 400), roof_tag, leader_to=(500, 0))
    put_pit(roof, 1, roof_parent)
    if second_floor_pit:
        put_pit(f2, 2, 1)
    if dup_root:
        put_pit(f2, 1, 0)                                     # 같은 PIT_ID가 둘: 1층 피트의 부모가 하나로 안 정해진다                                     # 배관 없는 피트: 입상이 지나가는 층
    put_pit(f1, 3, 1)
    pipe(f1, [(1000, 1000, 0), (1000, 3000, 0)])
    if exit_tag:
        put_tag(f1, (1300, 2000), exit_tag, leader_to=(1000, 2000))
    f1.add_blockref("JB", (1000, 3000), dxfattribs={"layer": "J"})
    f1.add_blockref("JB", (2000, 3100), dxfattribs={"layer": "J"})
    for at, kind in (((0, 4000), "INDOOR"), ((2100, 5000), "INDOOR"), (c_end, idu_c_kind)):
        ref = f1.add_blockref("UNITB", at, dxfattribs={"layer": "ID"})
        if kind:
            xdata(ref, OBJECT_TYPE=kind)
        put_mark(f1, (at[0], at[1] - 300), "AM.JNGDBH1", "072", "회의실", "1")
    pipe(f1, [(900, 3100, 0), (900, 4000, 0), (0, 4000, 0)])                       # 실내기 A: 1.8 m, 꺾임 1
    pipe(f1, [(1100, 3100, 0), (2000, 3100, 0)])                                   # J1 → J2: 평면 0.9 m
    for values in j2_tags:
        put_tag(f1, (1500, 3400), values, leader_to=(1500, 3100) if j2_leader else None)
    if j2_decoy:                                                                   # 기호에 더 가까운 인출선이 배관에 안 닿는다
        f1.add_lwpolyline([(1500, 3400), (1500, 3700)], dxfattribs={"layer": "TAG"})
    pipe(f1, [(1900, 3200, 0), (1900, 4800, ARC), (2100, 5000, 0)])                # 실내기 B: 1.6 m + 원호, 엘보 1
    if c_pipe:
        pipe(f1, [(2100, 3200, 0), c_end])                                         # 실내기 C
    for points in extra_pipes:
        pipe(f1, points)
    f1.add_lwpolyline([(0, 0), (5000, 0)], dxfattribs={"layer": "DRAIN"})          # 드레인은 읽지 않는다
    for at, values in extra_marks:
        put_mark(f1, at, *values)
    msp = doc.modelspace()
    for i, name in enumerate(("F1", "F2", "R")):
        msp.add_blockref(name, (i * 10000, 0), dxfattribs={"xscale": f1_scale[0], "yscale": f1_scale[1]} if name == "F1" else {})
    msp.add_text("냉매 관경", height=100, dxfattribs={"layer": "LEG"}).set_placement((500, -500))
    for y, (symbol, mm) in zip(range(-1000, -4000, -500), (("B", "ø9.52"), ("D", "ø15.88"), ("E", "ø19.05"), *legend_extra)):
        msp.add_text(symbol, height=100, dxfattribs={"layer": "LEG"}).set_placement((0, y))
        msp.add_text(mm, height=100, dxfattribs={"layer": "LEG"}).set_placement((500, y))
    return doc


def run(doc=None, **inp):
    return cg.build(doc or drawing(), ROLES, {"floorHeightM": 3.0, "pipingMode": "NEW_ROUTE", **inp})


def system(out, key="ODU-1"):
    return next(s for s in out["systems"] if s["key"] == key)


def items(s):
    return {i["targetKey"].split(":", 1)[1]: i for i in s["items"]}


def test_drawing_specs_stay_on_the_branch_and_do_not_change_shd():
    doc = drawing()
    first, second = doc.blocks["F1"].query('INSERT[name=="JB"]')
    first.add_attrib("MNAME", "PBL-3501H2")
    xdata(second, MODEL="PBL-1601H2")
    graph = system(run(doc))["graph"]
    root = graph["root"]
    assert root["drawing"]["branchModel"] == "PBL-3501H2"
    assert root["drawing"]["liquidSource"] == "LEGEND"
    assert root["drawing"]["gasMm"] == 19.05
    assert root["children"][1]["drawing"]["branchSource"] == "XDATA"
    assert root["children"][1]["drawing"]["branchModel"] == "PBL-1601H2"
    plain = system(run())["graph"]
    assert "branchModel" not in plain["root"]["drawing"]
    assert write_shd(build_tree(graph)) == write_shd(build_tree(plain))
    xdata(first, MODEL="PBL-1601H2")
    conflict = system(run(doc))["graph"]["root"]["drawing"]
    assert conflict["branchSource"] == "CONFLICT" and "branchModel" not in conflict


def test_cascade_values():
    out = run()
    s = system(out)
    segs = [{k: seg[k] for k in ("lengthKind", "lengthM", "elbowCount", "heightDiffM", "liquidMm", "gasMm", "legendSymbol")}
            for seg in s["graph"]["segments"]]
    assert segs == [
        {"lengthKind": "FIELD_INPUT", "lengthM": 10.0, "elbowCount": 3, "heightDiffM": -6.0, "liquidMm": 9.52, "gasMm": 19.05, "legendSymbol": "B/E"},
        {"lengthKind": "PLANAR", "lengthM": 1.8, "elbowCount": 1, "heightDiffM": 0.0, "liquidMm": None, "gasMm": None, "legendSymbol": None},
        {"lengthKind": "DWG_RECORDED", "lengthM": 0.95, "elbowCount": 0, "heightDiffM": 0.0, "liquidMm": 9.52, "gasMm": 15.88, "legendSymbol": "B/D"},
        {"lengthKind": "PLANAR", "lengthM": round(1.6 + 0.1 * math.pi, 3), "elbowCount": 1, "heightDiffM": 0.0, "liquidMm": None, "gasMm": None, "legendSymbol": None},
        {"lengthKind": "PLANAR", "lengthM": 0.9, "elbowCount": 0, "heightDiffM": 0.0, "liquidMm": None, "gasMm": None, "legendSymbol": None},
    ]
    assert s["graph"]["segments"][0]["estimated"] == ["riserLength", "riserElbows", "installationHeightMissing"] and s["graph"]["segments"][0]["riserFloors"] == 2
    root = s["graph"]["root"]
    assert (root["type"], [c["type"] for c in root["children"]]) == ("BRANCH", ["INDOOR", "BRANCH"])
    assert [c["targetKey"] for c in root["children"][1]["children"]] == ["idu-2", "idu-3"]
    assert s["graph"]["outdoor"] == {"model": "AM080AXVHHH1", "tag": "실외기1", "targetKey": "odu"}
    assert root["children"][0]["model"] == "AM072JNGDBH1" and root["children"][0]["height_diff_m"] == -6.0
    assert out["stats"]["trees"] == 1 and out["stats"]["indoor"] == [3]
    assert len(out["automaticRiserLinks"]) == 1 and out["automaticRiserLinks"][0]["floors"] == 2
    assert not out["unconnectedOutdoorCandidates"]


def test_review_items_follow_shd_rules():
    out = run()
    by = items(system(out))
    assert set(by) == {"odu", "idu-1", "idu-2", "idu-3", "unit",
                       *(f"seg-{n}:{v}" for n in range(1, 6) for v in ("length", "height", "diameter"))}
    assert all(i["status"] == "PENDING" and i["kind"] == "CAD_VALUE" for i in by.values())
    assert {k for k, i in by.items() if not i["shdRequired"]} == {f"seg-{n}:diameter" for n in range(1, 6)}
    assert by["seg-1:length"]["original"] == {"valueType": "SEGMENT_LENGTH", "lengthKind": "FIELD_INPUT", "lengthM": 10.0, "elbowCount": 3}
    assert by["idu-3"]["original"] == {"valueType": "EQUIPMENT", "elementKind": "INDOOR_UNIT", "tag": "회의실", "model": "AM072JNGDBH1", "capacityKw": None}
    assert by["unit"]["original"] == {"valueType": "DRAWING_UNIT", "unit": "MM", "scale": None}
    legend = {i["targetKey"]: (i["kind"], i["status"], i["original"]["liquidMm"]) for i in out["items"]}
    assert legend == {"legend:B": ("LEGEND", "PENDING", 9.52), "legend:D": ("LEGEND", "PENDING", 15.88), "legend:E": ("LEGEND", "PENDING", 19.05)}
    statuses = [i["status"] for s in out["systems"] for i in s["items"]] + [i["status"] for i in out["items"]]
    assert "CONFIRMED" not in statuses                                    # 워커는 확정하지 않는다(G7)


def test_missing_floor_height_holds_only_riser_segment():
    by = items(system(run(floorHeightM=None)))
    assert [(by[k]["status"], by[k]["holdCode"], by[k]["original"].get("lengthM", by[k]["original"].get("heightDiffM")))
            for k in ("seg-1:length", "seg-1:height")] == [("HELD", "NEEDS_FLOOR_HEIGHT", None)] * 2
    assert by["seg-2:length"]["status"] == by["seg-2:height"]["status"] == "PENDING"


def test_riser_without_floor_groups_still_marks_estimated_elbows():
    doc = drawing()
    for block in list(doc.modelspace().query('INSERT')):
        block.explode()

    seg, *flat = system(run(doc))["graph"]["segments"]
    assert (seg["riserFloors"], seg["lengthM"], seg["elbowCount"]) == (None, None, 3)
    assert seg["estimated"] == ["riserElbows", "installationHeightMissing"]
    # 입상이 없는 구간은 층 수가 0이고 설치 높이 누락만 표시한다
    assert [(s["riserFloors"], s["estimated"]) for s in flat] == [(0, ["installationHeightMissing"])] * 4


def test_reuse_pipe_makes_diameter_required_and_holds_unread():
    by = items(system(run(pipingMode="REUSE_PIPE")))
    assert all(by[f"seg-{n}:diameter"]["shdRequired"] for n in range(1, 6))
    assert [by[f"seg-{n}:diameter"]["holdCode"] for n in range(1, 6)] == [None, "CAD_UNREADABLE", None, "CAD_UNREADABLE", "CAD_UNREADABLE"]


@pytest.mark.parametrize("change, reason", [
    ({"c_pipe": False}, "NOT_BINARY"),                                                              # 분기관 가지 하나가 비었다
    ({"extra_pipes": [[(1100, 3100, 0), (1500, 3500, 0), (2000, 3100, 0)]]}, "CYCLE"),
    ({"idu_c_kind": "OUTDOOR"}, "MULTIPLE_OUTDOOR"),
    ({"idu_c_kind": "INDOOR OUTDOOR"}, "UNKNOWN_UNIT_KIND"),
    ({"extra_pipes": [[(3000, 3200, 0), (3000, 3900, 0)]]}, "DISCONNECTED"),                       # 열린 끝
    ({"second_floor_pit": False, "exit_tag": None}, None),                                          # 지나가는 층 표시가 없으면 1층 차
])
def test_hold_reasons(change, reason):
    out = run(drawing(**change))
    s = out["systems"][0]
    assert s["graph"].get("holdReason") == reason
    if reason:
        assert [(i["targetKey"], i["status"], i["holdCode"]) for i in s["items"]] == [(f"{s['key']}:odu", "HELD", f"CAD_{reason}")]
        assert "root" not in s["graph"]
    else:
        assert s["graph"]["segments"][0]["riserFloors"] == 1


def test_too_deep_is_held(monkeypatch):
    monkeypatch.setattr(cg, "MAX_DEPTH", 1)
    assert run()["systems"][0]["graph"]["holdReason"] == "TOO_DEEP"


def test_diameter_conflict_in_one_segment_is_held():
    by = items(system(run(drawing(exit_tag=("C", "E", "2.00")))))
    assert (by["seg-1:diameter"]["status"], by["seg-1:diameter"]["holdCode"]) == ("HELD", "CAD_CONFLICT")
    assert by["seg-1:diameter"]["original"]["liquidMm"] is None


def test_legend_conflict_holds_symbol_and_leaves_diameter_empty():
    out = run(drawing(legend_extra=(("B", "ø12.70"),)))
    legend = {i["targetKey"]: i for i in out["items"]}
    assert (legend["legend:B"]["status"], legend["legend:B"]["holdCode"], legend["legend:B"]["original"]["liquidMm"]) == ("HELD", "CAD_CONFLICT", None)
    assert items(system(out))["seg-3:diameter"]["original"]["liquidMm"] is None
    spec = system(out)["graph"]["root"]["drawing"]
    assert spec["liquidSource"] == "CONFLICT" and "liquidMm" not in spec
    assert spec["gasSource"] == "LEGEND" and spec["gasMm"] == 19.05


def test_conflicting_xdata_only_affects_the_conflicting_diameter():
    doc = drawing(roof_tag=("B", "Z", "2.00"), exit_tag=("B", "Z", "2.00"))
    doc.appids.new("LATS_PIPEINDEX")
    for block in ("R", "F1"):
        for pipe in doc.blocks[block].query('LWPOLYLINE[layer=="PIPE"]'):
            pipe.set_xdata("LATS_PIPEINDEX", [(1000, "6.35"), (1000, "19.05")])
    root = system(run(doc))["graph"]["root"]
    spec = root["drawing"]
    assert spec["liquidSource"] == "CONFLICT" and "liquidMm" not in spec
    assert spec["gasSource"] == "XDATA" and spec["gasMm"] == 19.05
    assert root["pipe"]["liquid_mm"] == 9.52


def test_length_tags_without_leader_and_in_conflict():
    """인출선이 없으면 가장 가까운 배관(1.5 m)에 붙는다. 한 배관에 길이가 다른 기호가 둘이면 평면 길이"""
    seg3 = lambda doc: system(run(doc))["graph"]["segments"][2]
    assert (seg3(drawing(j2_leader=False))["lengthKind"], seg3(drawing(j2_leader=False))["lengthM"]) == ("DWG_RECORDED", 0.95)
    both = seg3(drawing(j2_tags=(("B", "D", "0.95"), ("B", "D", "0.97"))))
    assert (both["lengthKind"], both["lengthM"]) == ("PLANAR", 0.9)


def test_mixed_recorded_and_planar_in_segment_is_planar():
    """한 구간에 기록 길이 배관과 기호 없는 배관이 섞이면 기록 길이(지붕 2.50)도 버리고 평면 길이(2.0)로 다시 센다(버그 검토 25)"""
    seg1 = system(run(drawing(exit_tag=None, roof_tag=("B", "E", "2.50"))))["graph"]["segments"][0]
    assert (seg1["lengthKind"], seg1["lengthM"]) == ("FIELD_INPUT", 2.0 + 2.0 + 6.0)
    seg1 = system(run(drawing(roof_tag=("B", "E", "2.50"))))["graph"]["segments"][0]
    assert seg1["lengthM"] == 2.5 + 2.0 + 6.0                                          # 둘 다 기록 길이면 기록 길이


def test_ambiguous_mark_leaves_model_empty():
    doc = drawing(extra_marks=[((3300, 3200), ("AM.OTHER", "100", "다른실", "2")), ((2700, 3200), ("AM.OTHER", "100", "다른실", "3"))])
    by = items(system(run(doc)))
    assert (by["idu-3"]["status"], by["idu-3"]["holdCode"], by["idu-3"]["original"]["model"]) == ("HELD", "CAD_UNREADABLE", None)
    assert by["idu-1"]["original"]["model"] == "AM072JNGDBH1"


@pytest.mark.parametrize("insunits, length_m", [(0, 1.8), (1, 45.72), (5, 18.0)])
def test_unit_other_than_mm_or_m_holds_unit_and_lengths(insunits, length_m):
    by = items(run(drawing(insunits=insunits))["systems"][0])                 # 단위가 바뀌면 장비 표기와 짝이 안 맞을 수 있다
    assert (by["unit"]["status"], by["unit"]["holdCode"], by["unit"]["original"]["unit"]) == ("HELD", "CAD_UNREADABLE", None)
    lengths = [i for k, i in by.items() if k.endswith(":length")]
    assert lengths and {(i["status"], i["holdCode"]) for i in lengths} == {("HELD", "NEEDS_UNIT")}
    assert by["seg-2:length"]["original"]["lengthM"] == pytest.approx(length_m)      # 계산값은 남긴다
    assert by["seg-2:height"]["status"] == "PENDING"                          # 고저차는 층고로 계산한다


def test_unknown_unit_keeps_the_missing_floor_height_code():
    by = items(system(run(drawing(insunits=0), floorHeightM=None)))
    assert (by["seg-1:length"]["holdCode"], by["seg-2:length"]["holdCode"]) == ("NEEDS_FLOOR_HEIGHT", "NEEDS_UNIT")


def test_segment_points_run_from_parent_to_child_and_items_point_at_the_drawing():
    s = system(run())
    graph, by = s["graph"], items(s)
    at = {n["targetKey"]: (n["x"], n["y"]) for n in graph["nodes"]}
    assert graph["mmPerUnit"] == 1.0
    for seg in graph["segments"]:
        first, last = seg["points"][0], seg["points"][-1]
        assert math.dist(last, at[seg["to"]]) < math.dist(first, at[seg["to"]]), seg["targetKey"]
        start = {"handle": seg["pipes"][0], "layer": "PIPE", "x": first[0], "y": first[1], "unit": "mm"}
        assert all(by[f"{seg['targetKey']}:{k}"]["evidence"] == start for k in ("length", "height", "diameter"))
    odu = graph["nodes"][0]
    assert by["odu"]["evidence"] == {**{k: odu[k] for k in ("handle", "layer", "x", "y")}, "unit": "mm"}
    assert by["unit"]["evidence"] is None


def test_unit_position_keeps_three_decimals_like_the_pipe_end():
    """미터 도면에서 장비 위치를 거칠게 반올림하면 맞닿은 배관 끝과 떨어져 보인다"""
    doc = drawing()
    for e in doc.modelspace():
        e.translate(0.04, 0, 0)
    for n in system(run(doc))["graph"]["nodes"]:
        assert round(n["x"] % 1, 3) == 0.04, n


def test_input_unit_overrides_header():
    by = items(system(run(drawing(insunits=0), unit="MM")))
    assert by["unit"]["status"] == "PENDING" and by["unit"]["original"]["unit"] == "MM"


def shd_units(graph):
    """실외기부터 같은 자식 위치를 따라가며 양끝 키로 역읽기 값을 비교한다.
    cad_graph 결과는 도면 원본(타사) 모델이라 LG 카탈로그 검사 전 단계인 build_tree와 write_shd와 verify_tree로 확인한다."""
    built = build_tree(graph)
    tree = read_shd(write_shd(built))
    verify_tree(built, tree)
    system, = (s for s in tree.values() if isinstance(s, dict) and "UnitObject" in s)
    odu = system["UnitObject"]
    actual, expected = {}, {}

    def value(n):
        return (n["m_strUnitModelName"], round(n["Pipe"]["m_fRealPipeLength"], 3), n["Pipe"]["m_dElbowCount"])

    def walk(parent, n, restored):
        key = parent, n["targetKey"]
        actual[key] = value(restored)
        height = n["height_diff_m"]
        if n["type"] == "INDOOR":
            assert restored["m_iHeightDiv"] == int(height > 0)
            height = abs(height)
        assert restored["m_fHeightDiff"] == pytest.approx(height)
        for source, target in (("liquid_mm", "m_strLiquidDiameter"), ("gas_mm", "m_strGasDiameter")):
            if n["pipe"][source] is not None:
                assert float(restored[target]) == pytest.approx(n["pipe"][source]), key
        expected[key] = (n.get("model") or "PBL-1601H2", round(n["pipe"]["real_m"], 3), n["pipe"]["elbows"])
        if n["type"] == "BRANCH":
            children = [v for k, v in sorted(restored["Child"].items())]
            for child, other in zip(n["children"], children, strict=True):
                walk(n["targetKey"], child, other)

    first, = odu["Child"].values()
    walk("odu", graph["root"], first)
    return value(odu), actual, expected


def test_graph_json_builds_shd_and_reads_back_same_values():
    graph = system(run())["graph"]
    odu, found, want = shd_units(graph)
    assert odu == ("AM080AXVHHH1", 0.0, 0)
    assert found == want
    assert sum(m == "AM072JNGDBH1" for m, _, _ in found.values()) == 3


def test_keys_are_unique_and_unnamed_outdoor_gets_position_key():
    systems = [{"no": "1", "at": (5, 0), "graph": {}}, {"no": "1", "at": (9, 0), "graph": {}}, {"no": None, "at": (1, 0), "graph": {}}]
    cg._assign_keys(systems)
    assert [s["key"] for s in systems] == ["ODU-1", "ODU-1-2", "ODU-x1"]


def test_elbows_and_arc_length():
    assert cg.elbows([(0, 0, 0), (10, 0, 0), (10, 10, 0), (10.0, 10.0, 0)]) == 1
    assert cg.elbows([(0, 0, 0), (10, 0, 0), (20, 1, 0)]) == 0                      # 30도보다 작게 꺾임
    assert math.isclose(cg.length_units([(0, 0, ARC), (1, 1, 0)]), math.pi / 2)


@pytest.mark.skipif(not os.environ.get("LATSER_TEST_DXF"), reason="도면 A 원본은 저장소 밖에 있다")
def test_drawing_a_matches_expected():
    """LATSER_TEST_DXF(도면 A DXF), LATSER_TEST_ROLES(역할 JSON), LATSER_TEST_EXPECTED(기대값 JSON). 계통 집합, 구간 수, 장비 모델,
    실외기 표기(맞거나 비어야 한다), 시연 계통의 .shd 역읽기까지 본다(버그 검토 27)"""
    from worker.cad import read_dxf
    expected = json.loads(Path(os.environ["LATSER_TEST_EXPECTED"]).read_text(encoding="utf-8"))
    roles = json.loads(Path(os.environ["LATSER_TEST_ROLES"]).read_text(encoding="utf-8"))
    out = cg.build(read_dxf(Path(os.environ["LATSER_TEST_DXF"])), roles, {"floorHeightM": 4.0, "pipingMode": "NEW_ROUTE"})
    systems = out["systems"]
    keys = [s["key"] for s in systems]
    assert all(isinstance(key, str) and key.strip() for key in keys)
    assert len(set(keys)) == len(keys)

    # 도면에 번호가 없는 미연결 묶음도 배관 잇기 화면에 남아야 한다.
    unnamed = [s["graph"] for s in systems if s["graph"]["dvmSystemId"] is None]
    assert len(unnamed) == 28
    for graph in unnamed:
        assert graph["holdReason"] == "DISCONNECTED"
        assert "root" not in graph and graph["segments"] == []

    named = [s for s in systems if s["graph"]["dvmSystemId"] is not None]
    got = {s["graph"]["dvmSystemId"]: s for s in named}
    assert len(got) == len(named)
    assert got.keys() == expected["systems_by_dvm_system_id"].keys()
    for sid, want in expected["systems_by_dvm_system_id"].items():
        graph = got[sid]["graph"]
        if "indoor" in want:
            assert "root" in graph and sum(n["kind"] == "INDOOR" for n in graph["nodes"]) == want["indoor"], sid
            assert len(graph["segments"]) == 2 * want["indoor"] - 1, sid                # 이진 트리: 구간 = 실내기 + 분기관
        else:
            assert graph["holdReason"] == want["holdReason"], sid
        if sid in ("54", "59", "69"):
            assert graph["outdoor"]["tag"] == expected["outdoor_tag_by_dvm_system_id"][sid]
        assert graph["outdoor"]["tag"] in (None, expected["outdoor_tag_by_dvm_system_id"][sid]), sid
    demo = expected["system_44"]
    s = got["44"]
    assert s["key"] == demo["systemKey"] and s["graph"]["outdoor"] == {**demo["outdoor"], "targetKey": "odu"}
    assert len(s["graph"]["segments"]) == len(demo["segments"])
    keys = [("odu", "branch-1"), ("branch-1", "idu-1"), ("branch-1", "branch-2"),
            ("branch-2", "idu-2"), ("branch-2", "idu-3")]
    have = {(seg["from"], seg["to"]): seg for seg in s["graph"]["segments"]}
    assert set(have) == set(keys)
    for key, want in zip(keys, demo["segments"], strict=True):
        seg = have[key]
        assert seg["lengthM"] == pytest.approx(want["lengthM"], abs=0.01)
        for field in ("lengthKind", "elbowCount", "heightDiffM", "liquidMm", "gasMm"):
            assert seg[field] == want[field], (key, field)
    by_key = {n["targetKey"]: n for n in s["graph"]["nodes"]}
    assert by_key["idu-2"]["x"] < by_key["idu-3"]["x"] < by_key["idu-1"]["x"]
    models = []

    def walk(n):
        if n["type"] == "INDOOR":
            models.append(n["model"])
        for c in n.get("children", []):
            walk(c)

    walk(s["graph"]["root"])
    assert models == [demo["indoor_model"]] * 3
    odu, found, want = shd_units(s["graph"])
    assert odu == (demo["outdoor"]["model"], 0.0, 0) and found == want
    assert sum(m == demo["indoor_model"] for m, _, _ in found.values()) == 3


# ---------- 버그 검토 반영 (D-075). 번호는 1차 검토 1~27, 2차 검토 N1~N9 ----------

def blank():
    """빈 도면: 역할 레이어, DVM appid, 장비 블록(UNITB), 표기 블록(MK), 분기관 블록(JB)"""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    doc.appids.new("DVM")
    for name in ROLES:
        doc.layers.add(name)
    doc.blocks.new("UNITB").add_circle((0, 0), 50)
    joint = doc.blocks.new("JB")
    for p in ((0, 0), (-100, 100), (100, 100)):
        joint.add_point(p)
    doc.blocks.new("MK")
    return doc


def unit(layout, at, kind="INDOOR", **x):
    ref = layout.add_blockref("UNITB", at, dxfattribs={"layer": "OD" if kind == "OUTDOOR" else "ID"})
    if kind:
        xdata(ref, OBJECT_TYPE=kind, **x)
    return ref


def mark(layout, at, name, model="AM.X", cap="080", **x):
    ref = layout.add_blockref("MK", at, dxfattribs={"layer": "MARK"})
    for tag, text in (("MNAME", model), ("CAP", cap), ("INAME", name), ("NO", name[-1])):
        ref.add_attrib(tag, text, dxfattribs={"layer": "MARK"})
    if x:
        xdata(ref, **x)
    return ref


def line(layout, *points):
    layout.add_lwpolyline([(*p, 0) for p in points], format="xyb", dxfattribs={"layer": "PIPE"})


def middle_gap(count=1, scale=1, gap=400):
    doc = blank()
    doc.blocks.get("UNITB").query("CIRCLE").first.dxf.radius /= scale
    doc.layers.add("middle")
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (5200/scale, 0))
    line(m, (0, 0), (1200/scale, 0))
    line(m, (4000/scale, 0), (5200/scale, 0))
    xs = [(1200 + gap + i*(2800-2*gap)/count)/scale for i in range(count+1)]
    for x, y in zip(xs, xs[1:]):
        m.add_line((x, 0), (y, 0), dxfattribs={"layer": "middle"})
    roles = dict(ROLES, middle="REFRIGERANT_PIPE")
    return doc, roles, {"pipingMode": "NEW_ROUTE", "layerRoles": roles, "unit": "MM" if scale == 1 else "M"}


def open_ends(result, scale=1):
    return sorted(round(t["x"]*scale) for s in result["systems"] for t in s["graph"]["terminals"] if t["kind"] == "OPEN")


@pytest.mark.parametrize("count,scale,offset", [(1, 1, 0), (2, 1, 0), (1, 1000, 0), (3, 1, 0), (1, 1, 10)])
def test_middle_gap_both_orders_and_unknown_length(count, scale, offset):
    doc, roles, inp = middle_gap(count, scale)
    before = cg.build(doc, roles, inp)
    assert open_ends(before, scale) == [1200, 1600, 3600, 4000]
    assert not before["stats"]["trees"] and all(not s["graph"].get("suggestions") for s in before["systems"])
    links = [{"from": [x, offset], "to": [y, offset], "floors": 0} for x, y in ((1200, 1600), (3600, 4000))]
    for order in (links, links[::-1]):
        first = cg.build(doc, roles, dict(inp, topologyHints={"links": order[:1]}))
        assert open_ends(first, scale) == [order[1]["from"][0], order[1]["to"][0]]
        done = cg.build(doc, roles, dict(inp, topologyHints={"links": order}))
        assert done["stats"]["trees"] == 1 and done["stats"]["unmatchedLinkHints"] == 0
        segment, = done["systems"][0]["graph"]["segments"]
        assert segment["lengthM"] is None and segment["lengthKind"] == "FIELD_INPUT" and segment["connectionGap"]
        assert any(item["holdCode"] == "CAD_UNREADABLE" and item["targetKey"].endswith(":length")
                   for item in done["systems"][0]["items"])


@pytest.mark.parametrize("case", ["distant", "crossing", "ambiguous", "angled", "reuse", "missing"])
def test_middle_gap_does_not_expose_unrelated_lines(case):
    doc, roles, inp = middle_gap(gap=501 if case == "distant" else 400)
    m = doc.modelspace()
    if case == "crossing":
        line(m, (1400, -800), (1400, 800))
    if case == "ambiguous":
        line(m, (1550, 150), (1550, 1000))
    if case == "angled":
        m.query("LINE").first.dxf.end = (3600, 50)
    if case == "reuse":
        inp["pipingMode"] = "REUSE_PIPE"
    if case == "missing":
        roles["middle"] = "UNKNOWN"
    assert open_ends(cg.build(doc, roles, inp)) == [1200, 4000]


@pytest.mark.parametrize("existing", [49, 50])
def test_middle_gap_respects_fragment_limit(existing):
    doc, roles, inp = middle_gap()
    m = doc.modelspace()
    for i in range(existing-1):
        unit(m, (0, 5000+i*1200))
        line(m, (0, 5000+i*1200), (1000, 5000+i*1200))
    original = cg.build(doc, roles, dict(inp, pipingMode="REUSE_PIPE"))
    current = cg.build(doc, roles, inp)
    assert len(current["systems"]) == 51
    assert current["systems"][:existing+1] == original["systems"]
    assert (1600 in open_ends(current)) == (existing == 49)


def test_middle_gap_not_across_frames(monkeypatch):
    doc, roles, inp = middle_gap()
    frames = {(-100, -500, 1300, 500): "1층", (1500, -500, 5400, 500): "2층"}
    monkeypatch.setattr(cg.cad_sheets, "select_plans", lambda *_: (frames, tuple(frames)))
    assert open_ends(cg.build(doc, roles, inp)) == [1200, 4000]


@pytest.mark.parametrize("length", [400, 500, 501])
def test_middle_gap_excludes_own_opposite_end(length):
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (4000, 0))
    line(m, (0, 0), (1200, 0))
    line(m, (1600, 0), (1600+length, 0))
    line(m, (2000+length, 0), (4000, 0))
    result = cg.build(doc, ROLES, {"pipingMode": "NEW_ROUTE", "layerRoles": ROLES})
    assert open_ends(result) == [1200, 1600, 1600+length, 2000+length]


@pytest.mark.parametrize("start,floors,mode", [(0, 0, "NEW_ROUTE"), (1200, 1, "NEW_ROUTE"), (1200, 0, "REUSE_PIPE")])
def test_middle_gap_preserves_outdoor_floor_and_reuse_links(start, floors, mode):
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (3000, 0))
    line(m, (0, 0), (1200, 0))
    line(m, (1600, 0), (3000, 0))
    link = {"from": [start, 0], "to": [1600, 0], "floors": floors}
    inp = {"pipingMode": mode, "layerRoles": ROLES, "floorHeightM": 3, "topologyHints": {"links": [link]}}
    result = cg.build(doc, ROLES, inp)
    seg, = result["systems"][0]["graph"]["segments"]
    assert seg["lengthM"] == 2.6 + 3*floors and not seg.get("connectionGap")


@pytest.mark.parametrize("candidate", [None, "AGENT-abc123abc123abcd"])
def test_middle_gap_manual_path_survives_full_list(candidate):
    doc = blank()
    m = doc.modelspace()
    for i in range(50):
        for j in range(3):
            line(m, (j*1000, i*1000), ((j+1)*1000, i*1000))
    line(m, (0, -5000), (1200, -5000))
    line(m, (1600, -5000), (3000, -5000))
    link = {"from": [1200, -5000], "to": [1600, -5000], "floors": 0}
    if candidate is not None:
        link["candidate"] = candidate
    inp = {"pipingMode": "NEW_ROUTE", "layerRoles": ROLES, "topologyHints": {"links": [link]}}
    result = cg.build(doc, ROLES, inp)
    assert len(result["systems"]) == 50
    assert len([t for s in result["systems"] for t in s["graph"]["terminals"] if t["y"] == -5000]) == 2
    if candidate is not None:
        assert any(row.get("candidate") == candidate for s in result["systems"] for row in s["graph"]["appliedLinks"])


def test_investigation_link_length_stays_for_field_verification():
    doc = blank()
    m = doc.modelspace()
    unit(m, (0, 0), "OUTDOOR")
    unit(m, (3000, 0))
    line(m, (0, 0), (1200, 0))
    line(m, (1600, 0), (3000, 0))
    link = {"from": [1200, 0], "to": [1600, 0], "floors": 1, "candidate": "AGENT-abc123abc123abcd"}
    inp = {"pipingMode": "NEW_ROUTE", "layerRoles": ROLES, "floorHeightM": 3, "topologyHints": {"links": [link]}}
    result = cg.build(doc, ROLES, inp)
    seg, = result["systems"][0]["graph"]["segments"]
    assert seg["lengthM"] is None and seg["lengthKind"] == "FIELD_INPUT"


def test_analysis_can_stop_at_investigation_deadline():
    def deadline_check():
        raise TimeoutError("조사 검산 시간 상한")
    with pytest.raises(TimeoutError, match="조사 검산 시간 상한"):
        cg.build(blank(), ROLES, {"pipingMode": "NEW_ROUTE", "layerRoles": ROLES}, deadline_check=deadline_check)


def test_1_keys_never_repeat():
    systems = [{"no": n, "at": (i, 0), "graph": {}} for i, n in enumerate(("1", "1", "1-2", None))]
    systems.append({"no": "x1", "at": (9, 0), "graph": {}})
    cg._assign_keys(systems)
    keys = [s["key"] for s in systems]
    assert len(set(keys)) == 5 and set(keys) == {"ODU-1", "ODU-1-2", "ODU-1-2-2", "ODU-x1", "ODU-x1-2"}


def test_2_floor_blocks_at_same_origin_stay_apart():
    doc = blank()
    floor = doc.blocks.new("FL")
    unit(floor, (0, 0), "OUTDOOR")
    unit(floor, (1000, 0))
    line(floor, (0, 0), (1000, 0))
    doc.modelspace().add_blockref("FL", (0, 0))
    doc.modelspace().add_blockref("FL", (0, 0))
    out = cg.build(doc, ROLES, {})
    assert [s["graph"].get("holdReason") for s in out["systems"]] == [None, None]


def test_3_no_outdoor_preserves_component_for_review():
    doc = blank()
    unit(doc.modelspace(), (0, 0), kind=None)                  # 종류 모를 장비
    unit(doc.modelspace(), (1000, 0))
    line(doc.modelspace(), (0, 0), (1000, 0))
    out = cg.build(doc, ROLES, {})
    fragment, = out["systems"]
    assert (fragment["key"], fragment["graph"]["holdReason"]) == ("PIPE-1", "NO_OUTDOOR")
    item, = fragment["items"]
    assert (item["targetKey"], item["status"], item["holdCode"]) == ("PIPE-1:odu", "HELD", "CAD_NO_OUTDOOR")
    assert (out["stats"]["unknownUnits"], out["stats"]["isolatedIndoor"]) == (1, 1)


def test_isolated_manufacturer_units_remain_visible_without_resolving_duplicate_owner():
    doc = blank()
    space = doc.modelspace()
    for i in range(2):
        unit(space, (1000 * i, 0), "OUTDOOR", OBJECT_ID=10)
    expected = {unit(space, (1000*i, 5000), OBJECT_ID=20, OWNER_ID=10, MARK_HANDLE="FFFF").dxf.handle
                for i in range(52)}
    unit(space, (0, 5000), OBJECT_ID=20, OWNER_ID=10, MARK_HANDLE="FFFF")
    empty = space.add_blockref("MK", (0, 10000), dxfattribs={"layer": "ID"})
    xdata(empty, OBJECT_TYPE="INDOOR", OBJECT_ID=20, OWNER_ID=10)
    for i in range(3):
        line(space, (1000*i, -5000), (1000*(i+1), -5000))
    out = cg.build(doc, ROLES, {})
    held = [s["graph"] for s in out["systems"] if s["graph"]["holdReason"] == "NO_OUTDOOR"]
    assert len(held) == len(expected) + 1
    assert held[0]["pipes"] and not held[0]["candidates"]
    assert {c["handle"] for graph in held[1:] for c in graph["candidates"]} == expected
    assert all(len(graph["candidates"]) == 1 and not graph["pipes"] and not graph["segments"]
               and not graph.get("automaticLinks") for graph in held[1:])
    assert all("root" not in graph for graph in held)


def test_isolated_equipment_keeps_existing_short_pipe_recovery():
    doc, roles, inp = middle_gap()
    space = doc.modelspace()
    for i in range(48):
        unit(space, (0, 5000+i*1200))
        line(space, (0, 5000+i*1200), (1000, 5000+i*1200))
    before = cg.build(doc, roles, inp)
    assert 1600 in open_ends(before)
    unit(space, (1000, -5000), OBJECT_ID=20, OWNER_ID=99)
    after = cg.build(doc, roles, inp)
    assert after["systems"][:-1] == before["systems"]
    assert 1600 in open_ends(after)
    assert after["systems"][-1]["graph"]["holdReason"] == "NO_OUTDOOR"


def test_isolated_duplicate_parent_copy_preserves_distinct_floor_and_location():
    doc = blank()
    doc.appids.add("LATS_IDUEXDATA")
    space = doc.modelspace()
    floor = doc.blocks.new("FL")
    floor.add_attdef("FLOOR", (0, 0))
    child = floor.add_blockref("UNITB", (200, 200), dxfattribs={"layer": "ID"})
    xdata(child, OBJECT_ID=20)
    child.set_xdata("LATS_IDUEXDATA", [(1070, 1)])
    for at, level in (((0, 0), "1F"), ((0, 0), "1F"), ((0, 0), "2F"), ((2000, 0), "1F")):
        space.add_blockref("FL", at).add_auto_attribs({"FLOOR": level})
    for _ in range(2):
        ref = space.add_blockref("UNITB", (4000, 0), dxfattribs={"layer": "ID"})
        xdata(ref, OBJECT_ID=20)
        ref.set_xdata("LATS_IDUEXDATA", [(1070, 1)])
    result = cg.build(doc, ROLES, {}, collect_units=True)
    assert result["stats"]["indoorUnits"] == result["stats"]["isolatedIndoor"] == 6
    assert len(result["comparisonUnits"]) == 6
    assert len(result["systems"]) == 4
    assert all(s["graph"]["holdReason"] == "NO_OUTDOOR" for s in result["systems"])
    assert sum("복사본" in " ".join(s["graph"].get("connectionReasons", ())) for s in result["systems"]) == 2
    hinted = cg.build(doc, ROLES, {"topologyHints": {"units": [{"x": 4000, "y": 0, "kind": "INDOOR"}]}})
    assert hinted["stats"]["unmatchedUnitHints"] == 0 and len(hinted["systems"]) == 4


def test_isolated_copy_does_not_choose_between_ambiguous_pipe_contacts():
    doc = blank()
    space = doc.modelspace()
    unit(space, (0, 0), "OUTDOOR")
    unit(space, (1000, 0))
    unit(space, (1000, 0))
    line(space, (0, 0), (1000, 0))
    result = cg.build(doc, ROLES, {})
    assert not result["stats"]["trees"]
    assert result["stats"]["indoorUnits"] == 2
    assert sum(c["kind"] == "INDOOR" for s in result["systems"] for c in s["graph"]["candidates"]) == 1


def test_copied_floor_with_pipe_groups_keeps_both_systems_and_isolated_units():
    doc = blank()
    floor = doc.blocks.new("FL")
    unit(floor, (0, 0), "OUTDOOR", OBJECT_ID=10)
    unit(floor, (1000, 0), OBJECT_ID=20, OWNER_ID=10)
    unit(floor, (2000, 2000), OBJECT_ID=30, OWNER_ID=10)
    line(floor, (0, 0), (1000, 0))
    for _ in range(2):
        doc.modelspace().add_blockref("FL", (0, 0))
    result = cg.build(doc, ROLES, {})
    assert result["stats"]["trees"] == 2
    assert sum(s["graph"].get("holdReason") == "NO_OUTDOOR" for s in result["systems"]) == 2


def test_4_chained_loose_ends_are_open_in_any_order():
    import itertools
    pipes = [[(0, 0), (5000, 0)], [(5000.75, 0), (5000.75, 3000)], [(5001.5, 0), (5001.5, -3000)]]
    reasons = set()
    for order in itertools.permutations(pipes):
        doc = blank()
        msp = doc.modelspace()
        unit(msp, (0, 0), "OUTDOOR")
        unit(msp, (5000.75, 3000))
        unit(msp, (5001.5, -3000))
        for p in order:
            line(msp, *p)
        reasons.add(cg.build(doc, ROLES, {})["systems"][0]["graph"].get("holdReason"))
    assert reasons == {"DISCONNECTED"}


def test_5_mark_on_unit_insertion_point_is_not_a_port():
    out = run(drawing(extra_marks=[((0, 4000), ("AM.JNGDBH1", "072", "회의실", "1"))]))
    assert "holdReason" not in system(out)["graph"]


def test_6_pit_parent_cycle_is_not_a_riser():
    assert system(run(drawing(roof_parent=3)))["graph"]["holdReason"] == "DISCONNECTED"


def test_7_nested_matrices_compose_and_nonuniform_arc_holds():
    doc = blank()
    inner, outer = doc.blocks.new("IN"), doc.blocks.new("OUT")
    inner.add_line((0, 0), (1000, 0), dxfattribs={"layer": "PIPE"})
    outer.add_blockref("IN", (0, 0), dxfattribs={"rotation": 45})
    doc.modelspace().add_blockref("OUT", (0, 0), dxfattribs={"xscale": 2, "yscale": 1})
    end = cg._Reader(doc, ROLES).pipes[0].points[-1]
    assert math.isclose(end[0], 1414.2136, abs_tol=0.01) and math.isclose(end[1], 707.1068, abs_tol=0.01)
    s = system(run(drawing(f1_scale=(2, 1))))                    # 1층에 원호 배관이 있다
    assert s["graph"]["holdReason"] == "UNREADABLE" and s["items"][0]["holdCode"] == "CAD_UNREADABLE"


def test_8_flipped_insert_uses_world_position():
    doc = blank()
    ref = unit(doc.modelspace(), (-1000, 0), "OUTDOOR")
    ref.dxf.extrusion = (0, 0, -1)                               # OCS x가 뒤집힌다: 세계 좌표 (1000, 0)
    unit(doc.modelspace(), (1000, 2000))
    line(doc.modelspace(), (1000, 0), (1000, 2000))
    out = cg.build(doc, ROLES, {})
    assert out["systems"][0]["graph"].get("holdReason") is None


def test_9_depth_limit_matches_exporter(monkeypatch):
    """합성 계통 최대 깊이 2(분기관 J1 0, J2 1, 실내기 2). 출력기는 실외기 아래 1단부터 방 노드까지 센다"""
    from worker.export import shd_tree
    for limit, ok in ((4, True), (3, False)):
        monkeypatch.setattr(cg, "MAX_DEPTH", limit)
        monkeypatch.setattr(shd_tree, "MAX_DEPTH", limit)
        graph = system(run())["graph"]
        assert ("root" in graph) is ok
        if ok:
            built = build_tree(graph)
            verify_tree(built, read_shd(write_shd(built)))
        else:
            assert (graph["holdReason"], len(graph["nodes"]), graph["segments"]) == ("TOO_DEEP", 1, [])     # N8


def test_11_closed_polyline_keeps_closing_side():
    doc = blank()
    doc.modelspace().add_lwpolyline([(0, 0), (1000, 0), (0, 1000)], close=True, dxfattribs={"layer": "PIPE"})
    pts = cg._Reader(doc, ROLES).pipes[0].points
    assert pts[0][:2] == pts[-1][:2] and len(pts) == 4


def test_12_block_reached_too_deep_is_still_read_when_inserted_shallow():
    doc = blank()
    doc.blocks.new("L").add_line((0, 0), (1, 0), dxfattribs={"layer": "PIPE"})
    for i in range(8):                                           # N7 안의 L이 깊이 한도(8)에서 처음 보인다
        doc.blocks.new(f"N{i}").add_blockref(f"N{i + 1}" if i < 7 else "L", (0, 0))
    doc.modelspace().add_blockref("N0", (0, 0))
    doc.modelspace().add_blockref("L", (0, 0))
    assert len(cg._Reader(doc, ROLES).pipes) == 1                # 깊이 한도 안쪽의 직접 삽입


def test_13_ports_go_one_block_deep():
    doc = blank()
    deep, mid, box = doc.blocks.new("P2"), doc.blocks.new("P1"), doc.blocks.new("BOX")
    deep.add_point((500, 0))
    mid.add_point((300, 0))
    mid.add_blockref("P2", (0, 0))
    box.add_blockref("P1", (0, 0))
    ref = doc.modelspace().add_blockref("BOX", (0, 0), dxfattribs={"layer": "ID"})
    xdata(ref, OBJECT_TYPE="INDOOR")
    assert cg._Reader(doc, ROLES).nodes[0].ports == [(0.0, 0.0), (300.0, 0.0)]


def test_14_unpiped_units_are_counted():
    doc = blank()
    unit(doc.modelspace(), (0, 0), "OUTDOOR")
    unit(doc.modelspace(), (5000, 0))
    unit(doc.modelspace(), (9000, 0))
    line(doc.modelspace(), (5000, 0), (9000, 0))                # 실외기 없는 실내기 둘(N1)
    out = cg.build(doc, ROLES, {})
    assert [s["graph"]["holdReason"] for s in out["systems"]] == ["DISCONNECTED", "NO_OUTDOOR"]
    assert out["stats"]["isolatedIndoor"] == 2                  # 연결 요소 하나지만 두 대


def test_comparison_counts_the_same_block_at_distinct_unpiped_positions():
    doc = blank()
    level = doc.blocks.new("FLOOR")
    indoor = unit(level, (100, 200), MODEL="AM072BN4DBH1")
    msp = doc.modelspace()
    msp.add_blockref("FLOOR", (0, 0))
    msp.add_blockref("FLOOR", (1000, 0))
    unit(msp, (4000, 0), "OUTDOOR")
    result = cg.build(doc, ROLES, {}, collect_units=True)

    indoors = [item for item in result["comparisonUnits"] if item["kind"] == "INDOOR_UNIT"]
    assert len({item["key"] for item in indoors}) == 2
    assert {item["model"] for item in indoors} == {"AM072BN4DBH1"}
    assert {item["location"]["handle"] for item in indoors} == {indoor.dxf.handle}
    assert {item["location"]["x"] for item in indoors} == {100.0, 1100.0}
    assert sum(item["kind"] == "OUTDOOR_UNIT" for item in result["comparisonUnits"]) == 1


def test_comparison_ignores_model_labels_and_unrelated_symbol_xdata():
    doc = blank()
    doc.blocks.new("INDOOR_LABEL")
    msp = doc.modelspace()
    label = msp.add_blockref("INDOOR_LABEL", (0, 0), dxfattribs={"layer": "MARK"})
    label.add_attrib("MNAME", "AM072BN4DBH1")
    symbol = msp.add_blockref("UNITB", (1000, 0), dxfattribs={"layer": "MARK"})
    xdata(symbol, SHEET_NOTE="note")

    result = cg.build(doc, ROLES, {}, collect_units=True)
    assert result["comparisonUnits"] == []
    assert result["unknownComparisonUnits"] is False


def test_15_n7_marks_need_both_sides_and_own_attributes_win():
    doc = blank()
    msp = doc.modelspace()
    far = unit(msp, (5000, 0))                                   # 먼저 읽히는 먼 장비
    near = unit(msp, (100, 0))
    mark(msp, (0, 0), "회의실")
    own = unit(msp, (20000, 0))
    for tag, text in (("MNAME", "AM.SELF"), ("CAP", "036"), ("INAME", "자기실")):
        own.add_attrib(tag, text)
    unit(msp, (20100, 0), "OUTDOOR")
    reader = cg._Reader(doc, ROLES)
    marks = cg._unit_marks(reader, 0.001)
    at = {n.at: i for i, n in enumerate(reader.nodes)}
    assert marks[at[(100.0, 0.0)]]["INAME"] == "회의실" and at[(5000.0, 0.0)] not in marks
    assert marks[at[(20000.0, 0.0)]]["INAME"] == "자기실" and at[(20100.0, 0.0)] not in marks
    assert far and near


@pytest.mark.parametrize("hints, a, b", [
    (False, None, None),                                        # 거리만: 표기 쪽이 애매해 둘 다 비움
    (True, "실외기1", None),                                    # 가장 가까운 표기와 옛 handle 단서가 같으면 짝(D-075 규칙 B)
])
def test_15_handle_hint_only_confirms_nearest(hints, a, b):
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR", **({"MARK_HANDLE": "10"} if hints else {}))
    unit(msp, (0, -200), "OUTDOOR", **({"MARK_HANDLE": "20"} if hints else {}))
    mark(msp, (0, 1000), "실외기1", **({"OUTDOOR_HANDLE": "F"} if hints else {}))
    mark(msp, (0, -3000), "실외기2", **({"OUTDOOR_HANDLE": "1F"} if hints else {}))
    reader = cg._Reader(doc, ROLES)
    marks = cg._unit_marks(reader, 0.001)
    odus = [i for i, n in enumerate(reader.nodes) if n.kind == "OUTDOOR"]
    assert [marks.get(i, {}).get("INAME") for i in odus] == [a, b]


def test_15_handle_hint_blocks_swapped_distance_pair():
    """거리로는 확실한 짝이지만 옛 handle 단서가 반대를 가리키면 둘 다 비운다(대상 도면 실외기 두 대의 뒤바뀜)"""
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR", MARK_HANDLE="10")
    unit(msp, (8000, 0), "OUTDOOR", MARK_HANDLE="20")
    mark(msp, (0, -1000), "실외기2", OUTDOOR_HANDLE="1F")
    mark(msp, (8000, -1000), "실외기1", OUTDOOR_HANDLE="F")
    reader = cg._Reader(doc, ROLES)
    assert cg._unit_marks(reader, 0.001) == {}


def test_16_empty_leader_is_skipped():
    doc = drawing()
    doc.blocks.get("F1").add_lwpolyline([(1500, 3400)], dxfattribs={"layer": "TAG"})
    assert system(run(doc))["graph"]["segments"][2]["lengthKind"] == "DWG_RECORDED"


def test_18_second_leader_is_used():
    seg = system(run(drawing(j2_decoy=True)))["graph"]["segments"][2]
    assert (seg["lengthKind"], seg["lengthM"]) == ("DWG_RECORDED", 0.95)


def test_19_length_tags_compare_as_numbers_and_skip_invalid():
    seg = lambda **kw: system(run(drawing(**kw)))["graph"]["segments"][2]
    assert seg(j2_tags=(("B", "D", "0.95"), ("B", "D", "0.950")))["lengthM"] == 0.95
    assert seg(j2_tags=(("B", "D", "0.95"), ("1.5", "2.5", "0.97")))["lengthKind"] == "DWG_RECORDED"


def test_21_n2_legend_tables_by_block_and_aligned_text():
    from ezdxf.enums import TextEntityAlignment
    doc = blank()
    for name, rows in (("T1", (("B", 0), ("ø9.52", 500))), ("T2", (("D", 250), ("ø19.05", 750)))):
        block = doc.blocks.new(name)
        for text, x in rows:
            block.add_text(text, height=100, dxfattribs={"layer": "LEG"}).set_placement((x, 0))
        doc.modelspace().add_blockref(name, (0, 0))
    assert cg._legend(cg._Reader(doc, ROLES).legend) == {"B": (9.52, None), "D": (19.05, None)}
    doc = blank()
    for text, x, y in (("B", 0, 0), ("ø9.52", 500, 0), ("D", 0, -300), ("ø19.05", 500, -300)):
        t = doc.modelspace().add_text(text, height=100, dxfattribs={"layer": "LEG"})
        t.set_placement((x, y), align=TextEntityAlignment.MIDDLE_CENTER)
        t.dxf.insert = (0, 0)                                    # 정렬 글자의 insert는 실제 자리가 아니다
    assert cg._legend(cg._Reader(doc, ROLES).legend) == {"B": (9.52, None), "D": (19.05, None)}


def test_22_n9_elbow_edges():
    assert cg.elbows([(0, 0, math.tan(math.radians(30) / 4)), (1, 1, 0)]) == 1
    c, s30 = math.cos(math.radians(30)), math.sin(math.radians(30))
    assert cg.elbows([(0, 0, 0), (10, 0, 0), (10 + 10 * c, 10 * s30, 0)]) == 1
    assert cg.elbows([(0, 0, 0), (1, 0, 0.4), (1, 0, 0)]) == 0           # 길이 0인 변의 볼록 값


def test_23_24_legend_range_and_description():
    out = run(drawing(legend_extra=(("F", "ø0.001"),)))
    legend = {i["targetKey"]: i["original"] for i in out["items"]}
    assert "legend:F" not in legend
    assert legend["legend:B"]["description"] == "냉매 관경"


def test_n3_exact_port_beats_near_insertion_point():
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0.9, 0))
    msp.add_blockref("JB", (100, -100), dxfattribs={"layer": "J"})        # 블록 안 점 (-100, 100) → (0, 0)
    line(msp, (0, 0), (0, 3000))
    reader = cg._Reader(doc, ROLES)
    g = cg._Graph(reader, 1.0)
    joint = next(i for i, n in enumerate(reader.nodes) if n.kind == "BRANCH")
    assert ("n", joint) in (g.edges[0][0], g.edges[0][1])


def test_n9_empty_gas_symbol_is_one_symbol():
    pipe = cg.Pipe("h", "", [], tags=[{"L": "B", "G": ""}, {"L": "B"}])
    assert cg._pipe_symbols(pipe) == {("B", "")}


# ---------- 최종 검토 조건 반영 (D-075) ----------

def test_direct_handles_do_not_override_ambiguous_distance():
    doc = blank()
    msp = doc.modelspace()
    a = unit(msp, (0, 0), "OUTDOOR")
    b = unit(msp, (0, -200), "OUTDOOR")
    m1 = mark(msp, (0, 5000), "실외기1")
    m2 = mark(msp, (0, -7000), "실외기2")                                           # 6 m 밖
    xdata(a, OBJECT_TYPE="OUTDOOR", MARK_HANDLE=m1.dxf.handle)                     # 지금 도면 handle로 직접 가리킴
    reader = cg._Reader(doc, ROLES)
    odus = [i for i, n in enumerate(reader.nodes) if n.kind == "OUTDOOR"]
    assert [cg._unit_marks(reader, 0.001).get(i, {}).get("INAME") for i in odus] == [None, None]
    xdata(m1, OUTDOOR_HANDLE=b.dxf.handle)                                          # 표기는 다른 실외기를 가리킴: 엇갈림
    reader = cg._Reader(doc, ROLES)
    assert cg._unit_marks(reader, 0.001) == {}
    xdata(a, OBJECT_TYPE="OUTDOOR")                                                 # 표기 둘이 같은 실외기를 가리킴: 개체 순서로 고르지 않는다
    xdata(m2, OUTDOOR_HANDLE=b.dxf.handle)
    reader = cg._Reader(doc, ROLES)
    assert cg._unit_marks(reader, 0.001) == {}


def test_rule_b_needs_a_unique_nearest_mark():
    doc = blank()
    msp = doc.modelspace()
    unit(msp, (0, 0), "OUTDOOR", MARK_HANDLE="10")
    mark(msp, (0, 1000), "실외기1", OUTDOOR_HANDLE="F")
    mark(msp, (0, -1000), "실외기2")                                                # 같은 거리
    assert cg._unit_marks(cg._Reader(doc, ROLES), 0.001) == {}


@pytest.mark.parametrize("change", [{"roof_parent": 1}, {"roof_parent": 99}, {"dup_root": True}])
def test_pit_self_missing_and_duplicate_parent_are_not_risers(change):
    assert system(run(drawing(**change)))["graph"]["holdReason"] == "DISCONNECTED"


@pytest.mark.parametrize("change", [
    None, "recorded_height", "manual", "different_system", "different_pipe", "wrong_pipe_record", "duplicate_root",
    "third_connected", "missing_port", "parent_conflict", "different_root_pipe", "wrong_unit_owner",
    "invalid_pipe_id", "invalid_port", "missing_system_root",
    "conflicting_system_id", "zero_padded_root", "zero_padded_scope_root", "conflicting_pipe_system",
    "conflicting_unit_system", "duplicate_pit_record", "duplicate_pipe_record",
    "duplicate_unit_record", "remote_pipe_conflict", "normalized_lower",
    "paired_pipe_conflict", "paired_pipe_id_conflict", "duplicate_owner_record",
    "owner_alias_conflict", "duplicate_outdoor_object_record",
    "duplicate_owner_fallback", "unknown_owner_outdoor_alias", "normalized_manual",
    "duplicate_owner_manual", "legacy_record",
])
def test_recorded_dvm_root_lower_pair(change):
    doc = blank()
    doc.blocks.new("PITB").add_point((0, 0))
    m = doc.modelspace()
    outdoor = unit(m, (0, 0), "OUTDOOR", SYSTEM_ID="7")
    indoor = unit(m, (10000, 0), SYSTEM_ID="8" if change == "wrong_unit_owner" else "7")
    if change == "conflicting_unit_system":
        xdata(indoor, OBJECT_TYPE="INDOOR", SYSTEM_ID="7", SCHK_SYSTEM_ID=8)
    if change == "duplicate_unit_record":
        xdata(indoor, OBJECT_TYPE="INDOOR", SYSTEM_ID="8")
        indoor.set_xdata("DVM", [*indoor.get_xdata("DVM"), (1000, "SYSTEM_ID"), (1000, "7")])
    if change in ("duplicate_owner_record", "duplicate_owner_fallback", "duplicate_owner_manual"):
        xdata(indoor, OBJECT_TYPE="INDOOR", OWNER_ID="8")
        indoor.set_xdata("DVM", [*indoor.get_xdata("DVM"), (1000, "OWNER_ID"), (1000, "7")])
    if change == "duplicate_owner_fallback":
        xdata(outdoor, OBJECT_TYPE="OUTDOOR", OBJECT_ID="7")
    if change == "legacy_record":
        xdata(outdoor, OBJECT_TYPE="OUTDOOR", OBJECT_ID="7")
        xdata(indoor, OBJECT_TYPE="INDOOR", OWNER_ID="7")
    if change == "owner_alias_conflict":
        xdata(indoor, OBJECT_TYPE="INDOOR", objectidOD="8", OWNER_ID="7")
    if change in ("duplicate_outdoor_object_record", "unknown_owner_outdoor_alias"):
        xdata(outdoor, OBJECT_TYPE="OUTDOOR", OBJECT_ID="8")
        if change == "unknown_owner_outdoor_alias":
            xdata(outdoor, OBJECT_TYPE="OUTDOOR", OWNER_ID="0", OBJECT_ID="8")
        outdoor.set_xdata("DVM", [*outdoor.get_xdata("DVM"), (1000, "objectId"), (1000, "7")])
    if change == "recorded_height":
        doc.appids.new("LATS_VERLOC")
        for ref, kind, height in ((outdoor, 6, 0.0), (indoor, 3, -7.0)):
            ref.set_xdata("LATS_VERLOC", [(1002, "{"), (1070, 4), (1070, kind),
                                          (1040, 0.0), (1040, height), (1040, 0.0), (1002, "}")])

    def pit(at, position, **overrides):
        data = dict(SYSTEM_ID="7", PIT_ID=1, PARENT_PITID=-1, PORT_NO=1,
                    SCHK_PIT_POS=position, SCHK_PIPE_ID="42")
        data.update(overrides)
        if change == "legacy_record":
            del data["SYSTEM_ID"], data["SCHK_PIPE_ID"]
            data["OD_ID"] = 7
        if change == "invalid_pipe_id":
            data["SCHK_PIPE_ID"] = "?"
        if change == "invalid_port":
            data["PORT_NO"] = " "
        if change == "missing_port" and position == "ROOT":
            del data["PORT_NO"]
        if change == "conflicting_system_id" and position == "ROOT":
            data["SCHK_SYSTEM_ID"] = 8
        xdata(m.add_blockref("PITB", at, dxfattribs={"layer": "PIT"}), **data)

    pit((1000, 0), "ROOT")
    pit((9000, 0), "LOWER", SYSTEM_ID={"different_system": "8", "normalized_lower": "007",
                                      "normalized_manual": "007"}.get(change, "7"),
        SCHK_PIPE_ID="43" if change == "different_pipe" else "42",
        PARENT_PITID=2 if change == "parent_conflict" else -1)
    pit((5000, 2000), "ROOT" if change in ("duplicate_root", "different_root_pipe") else "LOWER",
        SCHK_PIPE_ID="43" if change == "different_root_pipe" else "42")
    if change == "missing_system_root":
        xdata(m.add_blockref("PITB", (5000, 4000), dxfattribs={"layer": "PIT"}),
              SCHK_SYSTEM_ID=7, PIT_ID=1, SCHK_PIT_POS="ROOT", SCHK_PIPE_ID="42", PORT_NO=1, PARENT_PITID=-1)
    if change in ("zero_padded_root", "zero_padded_scope_root"):
        pit((5000, 4000), "ROOT", PIT_ID="01" if change == "zero_padded_root" else 1,
            SYSTEM_ID="007" if change == "zero_padded_scope_root" else "7")
    if change == "duplicate_pit_record":
        ref = m.add_blockref("PITB", (5000, 4000), dxfattribs={"layer": "PIT"})
        xdata(ref, SYSTEM_ID="7", PIT_ID=1, SCHK_PIT_POS="ROOT", SCHK_PIPE_ID="42", PORT_NO=1, PARENT_PITID=-1)
        ref.set_xdata("DVM", [*ref.get_xdata("DVM"), (1000, "PIT_ID"), (1071, 2)])

    def pipe(a, b, pipe_id="42"):
        e = m.add_lwpolyline([a, b], dxfattribs={"layer": "PIPE"})
        xdata(e, SCHK_SYSTEM_ID=7, SCHK_PIPE_ID="?" if change == "invalid_pipe_id" else pipe_id)
        if change == "conflicting_pipe_system":
            xdata(e, SYSTEM_ID="8", SCHK_SYSTEM_ID=7, SCHK_PIPE_ID=pipe_id)
        if change == "duplicate_pipe_record":
            xdata(e, SCHK_SYSTEM_ID=7, SCHK_PIPE_ID="43")
            e.set_xdata("DVM", [*e.get_xdata("DVM"), (1000, "SCHK_PIPE_ID"), (1000, pipe_id)])

    if change == "remote_pipe_conflict":
        remote = m.add_lwpolyline([(0, 0), (500, 0)], dxfattribs={"layer": "PIPE"})
        xdata(remote, SCHK_SYSTEM_ID=8, SCHK_PIPE_ID="41")
        pipe((500, 0), (1000, 0))
    else:
        pipe((0, 0), (1000, 0))
    if change in ("paired_pipe_conflict", "paired_pipe_id_conflict"):
        companion = m.add_lwpolyline([(0, 0), (500, 50), (1000, 0)], dxfattribs={"layer": "PIPE"})
        xdata(companion, SCHK_SYSTEM_ID=8 if change == "paired_pipe_conflict" else 7, SCHK_PIPE_ID="43")
    pipe((9000, 0), (10000, 0), "43" if change == "wrong_pipe_record" else "42")
    if change == "third_connected":
        unit(m, (6000, 2000), SYSTEM_ID="7")
        pipe((5000, 2000), (6000, 2000))

    inp = {"layerRoles": ROLES, "pipingMode": "NEW_ROUTE", "floorHeightM": 3.5}
    manual = change in ("manual", "normalized_manual", "duplicate_owner_manual")
    if manual:
        inp["topologyHints"] = {"links": [{"from": [1000, 0], "to": [9000, 0], "floors": -2}]}
    result = cg.build(doc, ROLES, inp)
    if manual:
        assert result["stats"]["trees"] == 1
        assert not result["automaticRiserLinks"]
        seg, = result["systems"][0]["graph"]["segments"]
        assert (seg["lengthM"], seg["heightDiffM"]) == (9.0, -7.0)
    elif change == "legacy_record":
        assert result["stats"]["trees"] == 1
        assert not result["automaticRiserLinks"]
    elif change and change not in ("recorded_height", "normalized_lower"):
        assert result["stats"]["trees"] == 0
        assert not result["automaticRiserLinks"]
    else:
        assert result["stats"]["trees"] == 1
        assert len(result["automaticRiserLinks"]) == 1
        assert result["automaticRiserLinks"][0]["floors"] is None
        values = items(result["systems"][0])
        assert values["seg-1:length"]["original"]["lengthM"] is None
        assert values["seg-1:length"]["holdCode"] == "CAD_NO_RISER_FLOORS"
        assert values["seg-1:height"]["original"]["heightDiffM"] is None
        assert values["seg-1:height"]["holdCode"] == "CAD_NO_RISER_FLOORS"


@pytest.mark.parametrize("copies, reason", [(1, None), (2, "DISCONNECTED")])
def test_model_space_pipe_joins_floor_block_only_when_unique(copies, reason):
    doc = blank()
    floor = doc.blocks.new("FL")
    unit(floor, (0, 0), "OUTDOOR")
    unit(floor, (1000, 0))
    for _ in range(copies):
        doc.modelspace().add_blockref("FL", (0, 0))
    line(doc.modelspace(), (0, 0), (1000, 0))
    out = cg.build(doc, ROLES, {})
    outdoor = [s["graph"] for s in out["systems"] if any(c["kind"] == "OUTDOOR" for c in s["graph"]["candidates"])]
    assert len(outdoor) == copies and {g.get("holdReason") for g in outdoor} == {reason}
    isolated = [s["graph"] for s in out["systems"] if s["graph"].get("holdReason") == "NO_OUTDOOR"]
    assert len(isolated) == copies - 1
    assert all(not g["pipes"] and not g["segments"] and len(g["candidates"]) == 1 for g in isolated)


def test_unused_last_bulge_is_not_unreadable():
    from ezdxf.math import Matrix44
    doc = blank()
    msp = doc.modelspace()
    tail = msp.add_lwpolyline([(0, 0, 0), (1, 0, 0.5)], format="xyb")
    arc = msp.add_lwpolyline([(0, 0, 0.5), (1, 0, 0)], format="xyb")
    stretch = Matrix44.scale(2, 1, 1)
    assert (cg._polyline_points(tail, stretch)[1], cg._polyline_points(arc, stretch)[1]) == (False, True)


def test_empty_own_attributes_do_not_block_outside_mark():
    doc = blank()
    msp = doc.modelspace()
    ref = unit(msp, (0, 0))
    for tag in ("MNAME", "INAME"):
        ref.add_attrib(tag, "")
    mark(msp, (0, -300), "회의실")
    reader = cg._Reader(doc, ROLES)
    assert cg._unit_marks(reader, 0.001)[0]["INAME"] == "회의실"


def test_pipe_layers_report_where_their_indoor_units_are():
    # PIPE는 실외기에서 실내기 하나로 이어지고, PIPE2는 실외기 없이 실내기 둘만 잇는다
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    doc.appids.new("DVM")
    doc.blocks.new("UNITB").add_circle((0, 0), 50)
    msp = doc.modelspace()
    for kind, layer, at in (("OUTDOOR", "OD", (0, 0)), ("INDOOR", "ID", (1000, 0)),
                            ("INDOOR", "ID", (5000, 5000)), ("INDOOR", "ID", (6000, 5000))):
        xdata(msp.add_blockref("UNITB", at, dxfattribs={"layer": layer}), OBJECT_TYPE=kind)
    msp.add_lwpolyline([(0, 0), (1000, 0)], dxfattribs={"layer": "PIPE"})
    msp.add_lwpolyline([(5000, 5000), (6000, 5000)], dxfattribs={"layer": "PIPE2"})
    out = cg.build(doc, ROLES | {"PIPE2": "REFRIGERANT_PIPE"}, {"floorHeightM": 3.0})
    assert out["outdoorPipeLayers"] == ["pipe"]
    assert out["indoorPipeLayers"] == ["pipe", "pipe2"]
    assert out["pipeLayerIndoors"] == {"pipe": {"outdoor": 1, "other": 0}, "pipe2": {"outdoor": 0, "other": 2}}
    assert out["detachedPipeGroups"] == [{"layers": ["pipe2"], "indoors": 2}]
