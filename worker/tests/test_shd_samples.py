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


def test_test_a_converts_to_existing_shd():
    shdx, shd = sample("test_A.shdx"), sample("test_A_conv.shd")
    assert write_shd(read_shdx(shdx)) == shd


@pytest.mark.parametrize("name", ["GEN_test_v2.shd", "GEN_1idu_nobranch.shd", "GEN_3idu.shd",
                                  "GEN_3idu_branchfirst.shd"])
def test_generated_shd_reread_and_rewrite(name):
    data = sample(name)
    assert write_shd(read_shd(data)) == data
