"""L2 실제 공고 내역서 시험 (worker/roles/l2_boq/tests에서 옮김). 정답 엑셀이나 원본이 없으면 건너뛴다.

원본 경로는 l2_eval.answers(정답 엑셀) 한 곳에서 가져온다. 시트 이름 목록을 코드에 적지 않고 정답의 '수량 시트 N'과 맞댄다.
"""
import sys
from pathlib import Path
from uuid import uuid4

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from l2_eval import answers as A  # noqa: E402
from worker.roles import conformance as C  # noqa: E402
from worker.roles.contract import DocumentRef, RoleLimits  # noqa: E402
from worker.roles.l2_boq.module import MODULE  # noqa: E402
from worker.roles.testing import FakeContext  # noqa: E402

DOC = uuid4()


@pytest.fixture(scope="module")
def ans():
    if not A.DEFAULT_ANSWERS.exists():
        pytest.skip("정답 엑셀 없음")
    try:
        return A.load()
    except FileNotFoundError:
        pytest.skip("내역서 원본 없음")


@pytest.mark.parametrize("sid", ["S24", "S25", "S26"])
def test_real_boq_non_qty_sheets_match_answers(ans, sid):
    if sid not in ans:
        pytest.skip("세트 원본 없음")
    sa = ans[sid]
    ctx = FakeContext(paths={DOC: sa.path}, role_limits=RoleLimits())
    doc = DocumentRef(id=DOC, role="BOQ", file_name=sa.path.name, extension="xlsx", revision_label=None)
    tasks = MODULE.prepare(ctx, doc)
    sent = {t.private["sheet"] for t in tasks}
    skipped = set(sa.sheets) - sent
    answer_n = {name for name, v in sa.sheets.items() if v["yn"] == "N"}
    answer_y = {name for name, v in sa.sheets.items() if v["yn"] == "Y"}
    assert skipped == answer_n and sent == answer_y                             # prepare 제외 시트 = 정답 '수량 시트 N'
    assert C.check_tasks(tasks, ctx, MODULE) == []
