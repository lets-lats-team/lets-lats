"""실제 LATS 파일 대조 (M1 PR 5 완료 조건 4, 5). 파일에 작성자 PC 경로가 있어 저장소에 넣지 않는다.

LATS_SAMPLES_DIR 폴더에서 읽고 없으면 건너뛴다. CI에서는 돌지 않는다."""
import os
from pathlib import Path

import pytest

from worker.export.shd_archive import read_shd, read_shdx, write_shd, write_shdx

SAMPLES = Path(os.environ["LATS_SAMPLES_DIR"]) if os.environ.get("LATS_SAMPLES_DIR") else None


def sample(name: str) -> bytes:
    if SAMPLES is None or not (SAMPLES / name).is_file():
        pytest.skip(f"{name} 없음 (LATS_SAMPLES_DIR)")
    return (SAMPLES / name).read_bytes()


def test_test_a_shdx_rewrite_is_byte_identical():
    data = sample("test_A.shdx")
    assert write_shdx(read_shdx(data)) == data


def test_test_a_converts_and_rereads():
    # 기대 .shd가 없어도 실제 LATS .shdx(부속 포함)의 변환과 역읽기 왕복은 확인한다
    data = write_shd(read_shdx(sample("test_A.shdx")))
    assert write_shd(read_shd(data)) == data


def upgraded_sample(legacy, count):
    # 구형 표본에 교환용 클래스명과 부속별 버전만 추가해 나머지 바이트도 대조한다.
    old = b"\x13\x00CAccessaryModelData"
    new = b"\x1d\x00CShareData_AccessaryModelData"
    version = b"\xff\xfe\xff\x07" + "1.0.0.0".encode("utf-16-le")
    panel = bytes.fromhex("01000000 01000000 00000000 fffeff00 fffeff20") + "4Way".encode("utf-16-le")
    assert legacy.count(old) == 1 and legacy.count(panel) == count
    return legacy.replace(old, new).replace(panel, version + panel)


def test_test_a_preserves_accessory_models_and_other_bytes():
    source = read_shdx(sample("test_A.shdx"))
    legacy = sample("test_A_conv.shd")
    outdoor = source["000_Multi V 1"]["UnitObject"]
    branch, = outdoor["Child"].values()
    accessories = [a for unit in branch["Child"].values() for a in unit["Accessories"]]
    assert [(a["m_strModelName"], a["m_strAccType"], a["m_iBasicCount"]) for a in accessories] == [
        ("PFP-WA2CW", "7", 1)] * 2
    assert write_shd(source) == write_shd(read_shd(legacy)) == upgraded_sample(legacy, 2)


@pytest.mark.parametrize("name", ["GEN_test_v2.shd", "GEN_1idu_nobranch.shd", "GEN_3idu.shd",
                                  "GEN_3idu_branchfirst.shd"])
def test_generated_shd_reread_and_rewrite(name):
    data = sample(name)
    count = {"GEN_test_v2.shd": 2, "GEN_1idu_nobranch.shd": 1, "GEN_3idu.shd": 3, "GEN_3idu_branchfirst.shd": 3}[name]
    upgraded = write_shd(read_shd(data))
    assert upgraded == upgraded_sample(data, count)
    assert write_shd(read_shd(upgraded)) == upgraded
