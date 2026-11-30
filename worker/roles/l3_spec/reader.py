"""시방서, 공고문 원문 읽기 (L3 1단계). 모델을 쓰지 않는다.

- 글자층이 있는 PDF만 읽는다 (pypdf, 개발 계획 v0.9 3.3). 쪽마다 글자를 읽고 쪽 번호 줄("- 3 -")은 뺀다.
  글자층이 없는 쪽은 image_pages에 남긴다 (문서 이미지 표 역할의 몫. L3는 읽지 않고 기록만 한다)
- HWP, HWPX와 그 밖의 형식은 UNSUPPORTED_FORMAT (시연은 텍스트 PDF만, HWP는 시연 뒤)
- 읽지 못하면 RoleInputError: 암호화 ENCRYPTED, 글자 없음 EMPTY, 파서 예외 PARSE_FAILED

결과는 줄 목록이다. 줄마다 쪽 번호를 붙인다. 조항 나누기는 clauses.py가 한다.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import UUID

from ..contract import RoleInputError

PAGE_NO = re.compile(r"^\s*[-–]\s*\d+\s*[-–]\s*$")   # PDF 쪽 번호 줄 "- 3 -"
MIN_PAGE_CHARS = 5                                    # 쪽 번호를 뺀 글자(공백 제외)가 이보다 적으면 글자층 없는 쪽


@dataclass
class Line:
    text: str
    page: int | None = None


@dataclass
class SpecText:
    kind: Literal["PDF"]
    lines: list[Line]
    pages: int | None = None                          # PDF 쪽 수
    image_pages: list[int] = field(default_factory=list)


def clean(s: str) -> str:
    """제어 문자, 미할당 문자(U+FFFF 체크박스 등), 사용자 정의 문자를 지운다. 줄바꿈과 탭은 남긴다. NBSP는 공백으로."""
    s = s.replace("\xa0", " ")
    return "".join(ch for ch in s if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cn", "Co", "Cs"))


def _read_pdf(path: Path, doc_id: UUID) -> SpecText:
    import pypdf
    try:
        r = pypdf.PdfReader(str(path))
        if r.is_encrypted and not r.decrypt(""):
            raise RoleInputError("ENCRYPTED", doc_id, "암호화된 PDF")
        lines, image_pages = [], []
        for i, page in enumerate(r.pages, 1):
            raw = [clean(t) for t in (page.extract_text() or "").splitlines()]
            body = [t for t in raw if not PAGE_NO.match(t)]
            if sum(len("".join(t.split())) for t in body) < MIN_PAGE_CHARS:
                image_pages.append(i)
                continue
            lines += [Line(t, i) for t in body]
        pages = len(r.pages)
    except RoleInputError:
        raise
    except Exception as e:  # noqa: BLE001 (파서 내부 예외는 종류가 다양하다)
        raise RoleInputError("PARSE_FAILED", doc_id, f"{type(e).__name__}: {str(e)[:200]}") from e
    if not lines:
        raise RoleInputError("EMPTY", doc_id, "글자층이 있는 쪽이 없음")
    return SpecText("PDF", lines, pages, image_pages)


def read_spec(path: Path, doc_id: UUID, extension: str) -> SpecText:
    ext = extension.lower().lstrip(".")
    if ext == "pdf":
        return _read_pdf(path, doc_id)
    raise RoleInputError("UNSUPPORTED_FORMAT", doc_id, f"확장자 {ext} (글자층이 있는 PDF만)")
