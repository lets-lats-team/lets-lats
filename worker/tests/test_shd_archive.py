"""`.shd` 쓰기와 역읽기, `.shdx` 쓰기 (M1 PR 5 완료 조건 1, 2). 합성 스냅샷만 쓴다."""
import copy
import struct

import pytest

from worker.export.shd_archive import ShdFormatError, read_shd, read_shdx, write_shd, write_shdx
from worker.export.shd_tree import build_tree
from worker.export.skeleton import SNAPSHOT


def _idu(model, real, elbows, liquid=6.35):
    return {"type": "INDOOR", "model": model, "pipe": {"real_m": real, "elbows": elbows, "liquid_mm": liquid}}


def _br(real, elbows, a, b):
    return {"type": "BRANCH", "pipe": {"real_m": real, "elbows": elbows, "liquid_mm": 9.52}, "children": [a, b]}


CASCADE = SNAPSHOT  # 실내기 3대: 분기관 → (실내기, 분기관 → (실내기, 실내기)). 골격의 고정 계통과 같다
BALANCED = {  # 실내기 4대: 분기관 → (분기관 → 2대, 분기관 → 2대)
    "project_name": "합성 균형형", "system_name": "Multi V 1", "outdoor": {"model": "RPUW082X9V"},
    "root": _br(10.0, 2, _br(5.0, 1, _idu("RNW0721C2S", 3.0, 1), _idu("RNW0721C2S", 3.0, 1)),
                _br(5.0, 1, _idu("RNW0721C2S", 3.0, 1), _idu("RNW0721C2S", 3.0, 1))),
}


def f32(x):
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def units(tree):
    """(깊이, 종류, 모델, 형제 순번, 실제 길이, 엘보 수, 상당장) 목록. 실수는 float32로 맞춘다."""
    out = []

    def walk(n):
        p = n["Pipe"]
        out.append((n["m_dDepth"], n["m_dUnitType"], n["m_strUnitModelName"], n["m_dChildNum"],
                    f32(p["m_fRealPipeLength"]), p["m_dElbowCount"], f32(p["m_fPipeLength"])))
        for _, c in sorted(n.get("Child", {}).items(), key=lambda kv: int(kv[0].split("_")[0])):
            walk(c)

    for k, s in tree.items():
        if k != "ProjectInfo":
            walk(s["UnitObject"])
    return out


# `.shdx`에는 있지만 `.shd`에 저장하지 않는 키 (부록 A.3 "저장되지 않는 값"과 A.4, A.6에 없는 키)
NOT_STORED = {"sVer", "bIs96k", "m_bIsReheat", "m_nAHUType", "m_bAutopipingFlag", "m_bSystemcheck", "m_bWarning",
              "m_dOperationMode", "m_fPressureDrop", "m_sAutopipingLog", "m_sSystemcheckLog"}


def assert_stored(expected, got, path="tree"):
    """expected(조립한 트리)의 저장 대상 값이 got(역읽기 트리)에 모두 같은 값으로 있는지. 필드 목록과 따로 본다."""
    if isinstance(expected, dict):
        assert isinstance(got, dict), path
        for k, v in expected.items():
            if k in NOT_STORED:
                continue
            if k == "Child":
                exp_children = sorted(v.items(), key=lambda kv: int(kv[0].split("_")[0]))
                assert len(got["Child"]) == len(exp_children), f"{path}.Child"
                for (_, ec), gc in zip(exp_children, got["Child"].values()):
                    assert_stored(ec, gc, f"{path}.Child")
                continue
            assert k in got, f"{path}.{k} 저장 안 됨"
            assert_stored(v, got[k], f"{path}.{k}")
    elif isinstance(expected, list):
        assert len(got) == len(expected), path
        for i, (e, g) in enumerate(zip(expected, got)):
            assert_stored(e, g, f"{path}[{i}]")
    elif isinstance(got, float):
        assert got == f32(expected), path
    elif isinstance(got, int):
        assert got == float(expected), path            # 기대값의 소수부를 버리지 않는다
    else:
        assert got == str(expected), path


@pytest.mark.parametrize("snap,idus", [(CASCADE, 3), (BALANCED, 4)], ids=["cascade", "balanced"])
def test_write_then_read_gives_same_tree(snap, idus):
    tree = build_tree(snap)
    data = write_shd(tree)
    back = read_shd(data)                       # 마지막 바이트까지 소비하지 못하면 여기서 실패한다
    project = tree["ProjectInfo"]
    assert_stored(project, back["ProjectInfo"])
    assert_stored(tree["000_Multi V 1"], back["000_Multi V 1"])
    assert units(back) == units(tree)
    assert sum(1 for u in units(back) if u[1] == 3) == idus
    assert write_shd(back) == data


@pytest.fixture(scope="module")
def good():
    return write_shd(build_tree(CASCADE))


def _swap(data: bytes, old: bytes, new: bytes) -> bytes:
    assert data.count(old) >= 1
    return data.replace(old, new, 1)


UNIT_CLASS = b"\xff\xff\x01\x00\x1b\x00CShareData_UnitObjectMultiV"
CORRUPT = {
    "magic": (lambda b: b"\xff\xfe\xff\x08" + b[4:], "첫 4바이트"),
    "version": (lambda b: _swap(b, "1.0.0.9".encode("utf-16-le"), "1.0.0.8".encode("utf-16-le")), "객체 버전"),
    "unknown_tag": (lambda b: _swap(b, UNIT_CLASS, b"\x34\x12" + UNIT_CLASS[2:]), "알 수 없음"),
    "wrong_class": (lambda b: _swap(b, UNIT_CLASS, UNIT_CLASS[:-1] + b"X"), "새 클래스"),
    "truncated": (lambda b: b[:-1], "잘림"),
    "trailing": (lambda b: b + b"\x00", "남음"),
    "json": (lambda b: write_shdx(build_tree(CASCADE)), "JSON"),
}


@pytest.mark.parametrize("case", list(CORRUPT))
def test_corrupt_file_fails_reread(good, case):
    mutate, msg = CORRUPT[case]
    with pytest.raises(ShdFormatError, match=msg):
        read_shd(mutate(good))


MAGIC = bytes.fromhex("fffeff07")
LONE_SURROGATE = bytes.fromhex("00dc")


def _tree_with(mutate):
    tree = build_tree(CASCADE)
    mutate(tree)
    return write_shd(tree)


def _branch(tree):
    return next(iter(tree["000_Multi V 1"]["UnitObject"]["Child"].values()))


@pytest.mark.parametrize("make,msg", [
    (lambda: _tree_with(lambda t: _branch(t).update(m_dChildCount=0)), "실제 자식 수"),
    (lambda: _tree_with(lambda t: _branch(t)["Pipe"].update(_i16=5)), "상수 칸"),
    (lambda: _swap(write_shd(build_tree(CASCADE)),
                   "1.0.0.0".encode("utf-16-le") + struct.pack("<i", 0) + MAGIC,
                   "1.0.0.0".encode("utf-16-le") + struct.pack("<i", 1) + MAGIC), "Multi V"),
    (lambda: _swap(write_shd(build_tree(CASCADE)), "C:".encode("utf-16-le"), LONE_SURROGATE + ":".encode("utf-16-le")),
     "UTF-16"),
], ids=["child_count", "pipe_const", "system_type", "lone_surrogate"])
def test_inconsistent_file_fails_reread(make, msg):
    with pytest.raises(ShdFormatError, match=msg):
        read_shd(make())


def test_writer_rejects_mfc_extended_lengths():
    with pytest.raises(ValueError, match="문자열이 너무 김"):
        _tree_with(lambda t: t["ProjectInfo"].update(m_strPJTName="x" * 0xFFFE))
    with pytest.raises(ValueError, match="부속이 너무 많음"):
        _tree_with(lambda t: t["000_Multi V 1"]["UnitObject"].update(Accessories=[{}] * 0xFFFF))


def test_writer_rejects_non_multi_v_system_type():
    with pytest.raises(ValueError, match="Multi V"):
        _tree_with(lambda t: t["000_Multi V 1"].update(SystemType=0.5))


def test_shdx_replaces_lone_surrogate_like_jsoncpp():
    assert write_shdx({"a": "x" + chr(0xDC00)}) == b'{\r\n\t"a" : "x\\ufffd"\r\n}\r\n'


def test_systems_follow_number_prefix_order():
    tree = build_tree(CASCADE)
    system = tree.pop("000_Multi V 1")
    for key, name in (("10_B", "B"), ("9_A", "A")):
        s = copy.deepcopy(system)
        s["m_sSystemName"] = name
        tree[key] = s
    back = read_shd(write_shd(tree))
    assert [k for k in back if k != "ProjectInfo"] == ["000_A", "001_B"]


def test_unknown_reference_tag_fails(good):
    # 처음 나온 배관 클래스 뒤의 첫 참조 태그(0x8003)를 없는 번호로 바꾼다
    pipe_ref = struct.pack("<H", 0x8003) + b"\xff\xfe\xff\x07"
    with pytest.raises(ShdFormatError, match="클래스 태그"):
        read_shd(_swap(good, pipe_ref, struct.pack("<H", 0x8063) + pipe_ref[2:]))


def test_shdx_styled_writer_format():
    tree = {"b": [1, 2], "a": {"x": 0.1, "y": 33.0, "z": -2147483648.0}, "c": [{"k": True}],
            "d": "4Way \ud310\ub12c \"q\"\n", "e": {}, "f": []}
    expected = (
        '{\r\n\t"a" : \r\n\t{\r\n\t\t"x" : 0.10000000000000001,\r\n\t\t"y" : 33.0,\r\n'
        '\t\t"z" : -2147483648.0\r\n\t},\r\n\t"b" : [ 1, 2 ],\r\n\t"c" : \r\n\t[\r\n\t\t{\r\n'
        '\t\t\t"k" : true\r\n\t\t}\r\n\t],\r\n\t"d" : "4Way \\ud310\\ub12c \\"q\\"\\n",\r\n'
        '\t"e" : {},\r\n\t"f" : []\r\n}\r\n'
    )
    assert write_shdx(tree).decode("ascii") == expected
    assert read_shdx(write_shdx(tree)) == tree


def test_shdx_long_scalar_array_goes_multiline():
    out = write_shdx({"a": list(range(30))}).decode("ascii")
    assert '"a" : \r\n\t[\r\n\t\t0,\r\n\t\t1,' in out


@pytest.mark.parametrize("snap", [CASCADE, BALANCED], ids=["cascade", "balanced"])
def test_shdx_rewrite_is_byte_identical(snap):
    data = write_shdx(build_tree(snap))
    assert write_shdx(read_shdx(data)) == data


def test_accessories_round_trip():
    # 실외기와 실내기가 같은 부속 클래스 태그를 참조한다.
    acc = {"m_bSelect": 1, "m_iBasicCount": 2, "m_strDescription": "4Way 판넬", "m_strModelName": "PT-UQC"}
    tree = build_tree(CASCADE)
    odu = tree["000_Multi V 1"]["UnitObject"]
    odu["Accessories"] = [dict(acc), dict(acc, m_iBasicCount=1)]
    idu = next(u for u in _branch(tree)["Child"].values() if u["m_dUnitType"] == 3)
    idu["Accessories"] = [dict(acc, m_strModelName="PQRCVCL0QW", m_strAccType="7")]
    data = write_shd(tree)
    back = read_shd(data)
    assert_stored(tree["000_Multi V 1"], back["000_Multi V 1"])
    tag = b"CShareData_AccessaryModelData"
    version = b"\xff\xfe\xff\x07" + "1.0.0.0".encode("utf-16-le")
    assert data.count(tag) == 1
    assert tag + version + struct.pack("<iii", 1, 2, 0) in data
    assert data.count(version + struct.pack("<iii", 1, 1, 0)) == 1
    assert write_shd(back) == data
    with pytest.raises(ShdFormatError, match="버전"):
        read_shd(data.replace(tag + version, tag + version[:-2] + b"9\x00"))

    for invalid in (-1, 2**31, 1.5, True):
        idu["Accessories"][0]["m_iBasicCount"] = invalid
        with pytest.raises(ValueError, match="부속 수량"):
            write_shd(tree)


def test_legacy_accessory_without_version():
    tree = build_tree(CASCADE)
    outdoor = tree["000_Multi V 1"]["UnitObject"]
    outdoor["Accessories"] = [{"m_strAccType": "PFP-WA2CW", "m_iBasicCount": 2}, {"m_strAccType": "7"}]
    data = write_shd(tree)
    tag = b"\x1d\x00CShareData_AccessaryModelData"
    version = b"\xff\xfe\xff\x07" + "1.0.0.0".encode("utf-16-le")
    start = data.index(tag)
    legacy = data[:start] + data[start:].replace(tag, b"\x13\x00CAccessaryModelData").replace(version, b"", 2)
    first, second = read_shd(legacy)["000_Multi V 1"]["UnitObject"]["Accessories"]
    assert (first["m_strModelName"], first["m_strAccType"], first["m_iBasicCount"]) == ("PFP-WA2CW", "", 2)
    assert (second["m_strModelName"], second["m_strAccType"]) == ("", "7")
