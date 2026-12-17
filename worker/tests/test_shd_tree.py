"""중간 트리 조립 규칙과 출력 고정값 (M1 PR 5 완료 조건 3, 개발 계획 7장 출력 고정값 시험)."""
import copy

import pytest

from worker.export import shd_tree as T
from worker.export.shd_archive import read_shd, write_shd

from .test_shd_archive import BALANCED, CASCADE


def walk(n):
    yield n
    for _, c in sorted(n.get("Child", {}).items(), key=lambda kv: int(kv[0].split("_")[0])):
        yield from walk(c)


def all_units(tree):
    return [u for k, s in tree.items() if k != "ProjectInfo" for u in walk(s["UnitObject"])]


@pytest.mark.parametrize("height,distance,direction", [
    (4, 4, 1), (-11.3, 11.3, 0), (0, 0, 0), (-0.0, 0, 0), (None, 3, 0),
])
def test_indoor_height_from_outdoor(height, distance, direction):
    indoor = dict(CASCADE["root"]["children"][0], height_diff_m=height)
    snap = dict(CASCADE, root=indoor)
    _, unit, room = all_units(read_shd(write_shd(T.build_tree(snap))))
    assert unit["m_fHeightDiff"] == pytest.approx(distance)
    assert unit["m_iHeightDiv"] == direction
    assert room["m_fHeightDiff"] == pytest.approx(3 if height is None else height)
    assert room["m_iHeightDiv"] == 0


@pytest.mark.parametrize("height", [True, "4", float("inf"), float("nan")])
def test_invalid_indoor_height(height):
    indoor = dict(CASCADE["root"]["children"][0], height_diff_m=height)
    with pytest.raises(T.SnapshotError, match="height_diff_m"):
        T.build_tree(dict(CASCADE, root=indoor))


def test_omitted_indoor_height_keeps_template():
    _, indoor, room = all_units(T.build_tree(dict(CASCADE, root=CASCADE["root"]["children"][0])))
    for unit in (indoor, room):
        assert (unit["m_fHeightDiff"], unit["m_iHeightDiv"]) == (3, 0)


def test_direct_indoor_direction_check():
    from worker.scripts.skeleton_e2e import check_shd

    indoor = dict(CASCADE["root"]["children"][0], height_diff_m=4)
    tree = T.build_tree(dict(CASCADE, root=indoor))
    all_units(tree)[1]["m_iHeightDiv"] = 0
    values = {"s:seg-1:height": {"valueType": "SEGMENT_HEIGHT", "heightDiffM": 4}}
    elements = [{"elementId": "seg-1", "fromNodeId": "odu", "toNodeId": "idu-1"}]
    with pytest.raises(SystemExit, match="실내기 방향"):
        check_shd(write_shd(tree), "s", values, False, elements)


def test_indoor_height_check_after_branches():
    from worker.scripts.skeleton_e2e import check_shd

    snap = copy.deepcopy(CASCADE)
    root = snap["root"]
    first, branch = root["children"]
    nodes = [root, first, branch, *branch["children"]]
    values = {"s:odu": {"valueType": "EQUIPMENT", **snap["outdoor"]}}
    for i, node, delta, height in zip([1, 3, 2, 4, 5], nodes, [-4, 6, 5, -2, -1], [-4, 2, 1, -1, 0], strict=True):
        node["height_diff_m"] = height
        values[f"s:seg-{i}:height"] = {"valueType": "SEGMENT_HEIGHT", "heightDiffM": delta}
        values[f"s:seg-{i}:length"] = {"valueType": "SEGMENT_LENGTH", "lengthM": node["pipe"]["real_m"],
                                      "elbowCount": node["pipe"]["elbows"]}
        if node["type"] == "INDOOR":
            values[f"s:{i}"] = {"valueType": "EQUIPMENT", "model": node["model"]}
    tree = T.build_tree(snap)
    elements = [{"elementId": f"seg-{i}", "fromNodeId": start, "toNodeId": end}
                for i, start, end in [(1, "odu", "a"), (3, "a", "idu-1"), (2, "a", "b"),
                                      (4, "b", "idu-2"), (5, "b", "idu-3")]]
    check_shd(write_shd(tree), "s", values, False, elements)
    units = all_units(tree)
    assert [(n["m_fHeightDiff"], n["m_iHeightDiv"]) for n in units if n["m_dUnitType"] == 2] == [(-4, 0), (1, 0)]
    units[5]["m_fHeightDiff"] = 99
    with pytest.raises(SystemExit, match="고저차"):
        check_shd(write_shd(tree), "s", values, False, elements)


@pytest.mark.parametrize("snap,branches", [(CASCADE, 2), (BALANCED, 3)], ids=["cascade", "balanced"])
def test_output_fixed_values(snap, branches):
    data = write_shd(T.build_tree(snap))
    back = read_shd(data)
    units = all_units(back)
    assert sum(1 for u in units if u["m_dUnitType"] == 2) == branches
    assert back["ProjectInfo"]["m_strPJTPath"] == "C:\\LATS\\HVAC"
    assert all(u.get("Accessories") == [] for u in units if u["m_dUnitType"] in (0, 3))
    assert all(u["m_strUnitModelName"] == "PBL-1601H2" for u in units if u["m_dUnitType"] == 2)
    assert not any(u["m_dUnitType"] == 7 for u in units)              # 헤더 분기관 없음
    assert "C:\\Users".encode("utf-16-le") not in data and b"C:\\Users" not in data
    odu = units[0]
    assert odu["m_dUnitType"] == 0 and odu["m_sCOMBINATION"] == "RPUW082X9V" and odu["m_dChildCount"] == 2


def test_intermediate_json_fixed_values():
    tree = T.build_tree(CASCADE)
    assert tree["ProjectInfo"]["sVer"] == "1.9.14.0"
    assert tree["ProjectInfo"]["m_strPJTName"] == "합성 캐스케이드"
    assert list(tree) == ["ProjectInfo", "000_Multi V 1"]


def test_cascade_structure_depth_tags_and_rooms():
    units = all_units(T.build_tree(CASCADE))
    seen = [(u["m_dUnitType"], u["m_dDepth"], u["m_dChildNum"], u["m_dChildCount"], u["m_sUserTag"]) for u in units]
    assert seen == [
        (0, 0, 0, 2, ""),        # 실외기
        (2, 1, 0, 2, ""),        # 분기관 1
        (3, 2, 0, 1, "1"),       # 분기관 1의 0번째 자식: 1 + 1 + 0
        (4, 2, 0, 0, ""),        # 방은 실내기와 같은 깊이
        (2, 3, 1, 2, ""),        # 분기관 1의 1번째 자식: 1 + 1 + 1
        (3, 4, 0, 1, "2"),
        (4, 4, 0, 0, ""),
        (3, 5, 1, 1, "3"),
        (4, 5, 0, 0, ""),
    ]
    assert all(u["m_strSubstitute"] == u["m_sUserTag"] for u in units if u["m_dUnitType"] == 3)
    assert [u["m_strUnitID"] for u in units if u["m_dUnitType"] in (2, 3)] == [
        "BRANCH-1", "MIDU_1", "BRANCH-2", "MIDU_2", "MIDU_3"]       # 장비 ID는 겹치지 않는다


@pytest.mark.parametrize("real,elbows,liquid,into_branch,expected", [
    (13.7, 3, 9.52, True, 14.74),     # test_A 분기관 구간 (LATS 값 14.739999771)
    (6.7, 2, 9.52, False, 7.06),      # test_A 실내기 구간 (LATS 값 7.059999942)
    (3.0, 2, 6.35, False, 3.32),
    (3.0, 2, None, False, 3.36),      # 관경 미확정은 0.18 m
    (3.0, 2, 12.7, False, 3.36),      # 9.52 mm보다 큰 액관도 0.18 m
])
def test_equivalent_length(real, elbows, liquid, into_branch, expected):
    assert T.equivalent_length(real, elbows, liquid, into_branch) == pytest.approx(expected)


def _bad(path, value):
    snap = copy.deepcopy(CASCADE)
    node = snap
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value
    return snap


@pytest.mark.parametrize("snap,msg", [
    (_bad(["root", "pipe", "real_m"], -1.0), "음수"),
    (_bad(["root", "pipe", "real_m"], float("nan")), "숫자가 아님"),
    (_bad(["root", "pipe", "elbows"], 1.5), "0 이상 int32 정수"),
    (_bad(["root", "pipe", "elbows"], -1), "0 이상 int32 정수"),
    (_bad(["root", "pipe", "elbows"], True), "0 이상 int32 정수"),
    (_bad(["root", "children", 1, "children"], [CASCADE["root"]["children"][0]] * 3), "자식은 2개"),
    (_bad(["root", "children", 0, "children"], [CASCADE["root"]["children"][0]]), "실내기 아래"),
    (_bad(["root", "children", 0, "type"], "HEADER"), "type은"),
    (_bad(["root", "children", 0], None), "이어져야"),
    (_bad(["root", "children", 0, "model"], " "), "비어 있음"),
    (_bad(["outdoor", "model"], ""), "비어 있음"),
    (_bad(["outdoor"], None), "outdoor는 객체"),
    (_bad(["root", "children", 0, "children"], False), "목록이어야"),
    (_bad(["root", "pipe"], None), "pipe: 객체"),
    (_bad(["root", "pipe", "liquid_mm"], -1), "음수"),
    (_bad(["root", "pipe", "liquid_mm"], 0), "양수"),
    (_bad(["root", "pipe", "gas_mm"], float("nan")), "숫자가 아님"),
    (_bad(["root", "pipe", "real_m"], 1e40), "float32"),
    (_bad(["root", "pipe", "elbows"], 2**31), "int32"),
    (_bad(["root", "type"], []), "type은"),
    (_bad(["root", "children", 0, "type"], "ProjectInfo"), "type은"),
    (_bad(["root", "pipe", "real_m"], 10**400), "너무 큼"),
    (_bad(["root", "pipe", "liquid_mm"], 0.001), "양수"),
], ids=["negative", "nan", "float_elbows", "negative_elbows", "bool_elbows", "three_children", "idu_child",
        "header", "missing_node", "empty_idu_model", "empty_odu_model", "null_outdoor", "children_false",
        "null_pipe", "negative_liquid", "zero_liquid", "nan_gas", "huge_length", "huge_elbows",
        "list_type", "template_key_type", "huge_int_length", "rounds_to_zero_liquid"])
def test_invalid_snapshot_is_rejected(snap, msg):
    with pytest.raises(T.SnapshotError, match=msg):
        T.build_tree(snap)


def _cascade(idus):
    node = {"type": "INDOOR", "model": "RNW0721C2S", "pipe": {"real_m": 1.0, "elbows": 0}}
    for _ in range(idus - 1):
        node = {"type": "BRANCH", "pipe": {"real_m": 1.0, "elbows": 0},
                "children": [{"type": "INDOOR", "model": "RNW0721C2S", "pipe": {"real_m": 1.0, "elbows": 0}}, node]}
    return {"system_name": "Multi V 1", "outdoor": {"model": "RPUW082X9V"}, "root": node}


def test_depth_limit_matches_reread():
    ok = T.build_tree(_cascade(T.MAX_DEPTH - 1))        # 가장 깊은 방이 한도 단에 놓인다
    read_shd(write_shd(ok))
    with pytest.raises(T.SnapshotError, match="너무 깊음"):
        T.build_tree(_cascade(T.MAX_DEPTH))
    # 스냅샷을 거치지 않고 트리를 바로 쓸 때도 같은 한도에서 멈춘다
    deep = T.build_tree(_cascade(T.MAX_DEPTH - 1))
    leaf = deep["000_Multi V 1"]["UnitObject"]
    while leaf.get("Child"):
        leaf = list(leaf["Child"].values())[-1]
    leaf["Child"] = {"0_": copy.deepcopy(leaf)}
    with pytest.raises(ValueError, match="깊이"):
        write_shd(deep)
