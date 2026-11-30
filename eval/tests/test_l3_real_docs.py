"""L3 실제 공고 원본 시험 (worker/roles/l3_spec/tests에서 옮김). 원본이 없으면 건너뛴다.

시연 모듈은 글자층이 있는 PDF만 읽으므로 PDF 원본만 본다. 원본 위치와 경로 패턴은 l3_eval.answers 한 곳(COLLECT, SPECS)에서
가져온다. 원문 발췌는 쓰지 않고 조항 수, 조항 번호, 글자층 없는 쪽 같은 구조만 확인한다.
"""
import re
import sys
from pathlib import Path
from uuid import uuid4

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from l3_eval import answers as A  # noqa: E402
from worker.roles import registry  # noqa: E402
from worker.roles.contract import DocumentRef, RoleLimits  # noqa: E402
from worker.roles.l3_spec.clauses import split_clauses  # noqa: E402
from worker.roles.l3_spec.module import MODULE  # noqa: E402
from worker.roles.l3_spec.reader import read_spec  # noqa: E402
from worker.roles.testing import FakeContext  # noqa: E402

DOC = uuid4()
APP = HERE.parent
CLAUSES = {"S26": 296}       # pypdf 기준 조항 수 (범위 48~57쪽 196개 포함)


def _source(sid: str) -> Path:
    found = sorted(A.COLLECT.glob(A.SPECS[sid]))
    if not found:
        pytest.skip("공고 원본 없음")
    return found[0]


@pytest.mark.parametrize("sid", list(CLAUSES))
def test_real_pdf_spec_clauses(sid):
    f = _source(sid)
    s = read_spec(f, DOC, f.suffix)
    d = split_clauses(s)
    assert len(d.clauses) == CLAUSES[sid] and not d.duplicates
    assert s.image_pages == list(range(23, 48))
    assert "제2장 3. 8)" in d.clauses and re.search(r"\d\s*~\s*\d", d.clauses["제2장 3. 8)"].text)   # 범위 물결 보존


def test_real_pdf_prepare_and_conformance():
    f = _source("S26")
    doc = DocumentRef(id=DOC, role="SPEC", file_name=f.name, extension=f.suffix.lstrip("."), revision_label=None)
    ctx = FakeContext(paths={DOC: f}, role_limits=RoleLimits())
    tasks = MODULE.prepare(ctx, doc)
    assert tasks and all(t.source.kind == "PDF" and "page" in t.source.location for t in tasks)
    assert type(registry.discover()["L3"]) is type(MODULE)
    assert len({t.target_key for t in tasks}) == len(tasks)
    limit = ctx.limits().max_prompt_tokens
    for t in tasks:                                  # 실제 시방서에서도 작업마다 입력이 한도 안
        assert t.role == MODULE.role and t.parts and all(p.text for p in t.parts)
        assert ctx.count_tokens(MODULE.system_prompt) + sum(ctx.count_tokens(p.text) for p in t.parts) <= limit
    assert [t.model_dump() for t in tasks] == [t.model_dump() for t in MODULE.prepare(ctx, doc)]
