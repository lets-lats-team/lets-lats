"""시방서, 공고문 원문 읽기 (L3 1단계). 모델을 쓰지 않는다.

- PDF는 쪽마다 글자를 읽고 쪽 번호 줄("- 3 -")은 뺀다.
  글자층이 없는 쪽은 image_pages에 남긴다 (문서 이미지 표 역할의 몫. L3는 읽지 않고 기록만 한다)
  layout이면 글자를 쪽 안의 위치 순서로 읽는다 (번호가 제목 뒤로 밀려 읽히는 PDF용. clauses.read_clauses가 고른다)
- HWP 5.0과 HWPX는 문단을 읽는다. 쪽 번호는 PDF에만 붙인다.
- 읽지 못하면 RoleInputError: 암호화 ENCRYPTED, 글자 없음 EMPTY, 파서 예외 PARSE_FAILED

결과는 줄 목록이다. 조항 나누기는 clauses.py가 한다.
"""
from __future__ import annotations

import re
import struct
import unicodedata
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import UUID
from xml.etree import ElementTree
from zipfile import ZipFile

from ..contract import RoleInputError

PAGE_NO = re.compile(r"^\s*[-–]\s*\d+\s*[-–]\s*$")   # PDF 쪽 번호 줄 "- 3 -"
MIN_PAGE_CHARS = 5                                    # 쪽 번호를 뺀 글자(공백 제외)가 이보다 적으면 글자층 없는 쪽
MAX_PART_BYTES = 50 * 1024 * 1024
MAX_DOCUMENT_BYTES = 200 * 1024 * 1024
MAX_HWPX_SECTION_BYTES = 20 * 1024 * 1024
MAX_HWPX_XML_BYTES = 50 * 1024 * 1024
OLE_SIGNATURE = bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1")
HWP_SECTION = re.compile(r"Section([0-9]+)")
HWPTAG_PARA_TEXT = 67
HWP_TEXT_CONTROLS = {9: "\t", 10: "\n", 13: "\n", 24: "-", 30: " ", 31: " "}
HWPX_SECTION = re.compile(r"Contents/section([0-9]+)\.xml")
HWPX_TEXT_CONTROLS = {"tab": "\t", "lineBreak": "\n", "nbSpace": " ", "fwSpace": " ", "hyphen": "-"}
EXTENSIONS = ("pdf", "hwp", "hwpx")


@dataclass
class Line:
    text: str
    page: int | None = None


@dataclass
class SpecText:
    kind: Literal["PDF", "HWP"]
    lines: list[Line]
    pages: int | None = None                          # PDF 쪽 수
    image_pages: list[int] = field(default_factory=list)


def clean(s: str) -> str:
    """제어 문자, 미할당 문자(U+FFFF 체크박스 등), 사용자 정의 문자를 지운다. 줄바꿈과 탭은 남긴다. NBSP는 공백으로."""
    s = s.replace("\xa0", " ")
    return "".join(ch for ch in s if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cn", "Co", "Cs"))


def _read_pdf(path: Path, doc_id: UUID, layout: bool = False) -> SpecText:
    import pypdf
    try:
        r = pypdf.PdfReader(str(path))
        if r.is_encrypted and not r.decrypt(""):
            raise RoleInputError("ENCRYPTED", doc_id, "암호화된 PDF")
        lines, image_pages = [], []
        for i, page in enumerate(r.pages, 1):
            text = (page.extract_text(extraction_mode="layout", layout_mode_strip_rotated=False) if layout
                    else page.extract_text())
            raw = [clean(t) for t in (text or "").splitlines()]
            if layout:      # 위치를 맞추려고 넣은 줄 안의 긴 공백은 하나로. 들여쓰기는 조항 단계 판정에 쓴다
                raw = [re.sub(r"(?<=\S)\s+", " ", t).rstrip() for t in raw if t.strip()]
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


def _hwp_paragraph(data: memoryview) -> str:
    if len(data) % 2:
        raise ValueError("문단 레코드 크기가 홀수임")
    parts = []
    start = offset = 0
    while offset < len(data):
        code = data[offset]
        if data[offset + 1] or code >= 32:
            offset += 2
            continue
        if start < offset:
            parts.append(str(data[start:offset], "utf-16le"))
        if replacement := HWP_TEXT_CONTROLS.get(code):
            parts.append(replacement)
        # 제어 문자에 든 부가 정보까지 글자 단위로 건너뛴다.
        offset += 2 if code in (0, 10, 13) or code >= 24 else 16
        if offset > len(data):
            raise ValueError("잘린 문단 제어 문자")
        start = offset
    parts.append(str(data[start:], "utf-16le"))
    return "".join(parts)


def _hwp_lines(data: bytes) -> Iterator[str]:
    section = memoryview(data)
    offset = 0
    while offset < len(section):
        try:
            header = struct.unpack_from("<I", section, offset)[0]
            size = (header >> 20) & 0xFFF
            offset += 4
            if size == 0xFFF:
                size = struct.unpack_from("<I", section, offset)[0]
                offset += 4
        except struct.error as error:
            raise ValueError("잘린 레코드 머리말") from error
        end = offset + size
        if end > len(section):
            raise ValueError("잘린 레코드 본문")
        if (header & 0x3FF) == HWPTAG_PARA_TEXT:
            yield from _hwp_paragraph(section[offset:end]).split("\n")
        offset = end


def _read_hwp(path: Path, doc_id: UUID) -> Iterator[str]:
    import olefile

    with olefile.OleFileIO(path, raise_defects=olefile.DEFECT_INCORRECT) as ole:
        with ole.openstream("FileHeader") as stream:
            header = stream.read(40)
        if header[:32].rstrip(b"\0") != b"HWP Document File":
            raise ValueError("잘못된 HWP 문서 서명")
        if len(header) < 36 or header[35] != 5:
            raise ValueError("지원하지 않는 HWP 문서 버전")
        flags = struct.unpack_from("<I", header, 36)[0]
        if flags & 0b110 or ole.exists("ViewText"):
            raise RoleInputError("ENCRYPTED", doc_id, "암호 또는 배포용 HWP")

        sections = []
        for parts in ole.listdir():
            if len(parts) == 2 and parts[0] == "BodyText" and (match := HWP_SECTION.fullmatch(parts[1])):
                sections.append((int(match[1]), parts))
        remaining = MAX_DOCUMENT_BYTES
        for _, parts in sorted(sections, key=lambda section: section[0]):
            limit = min(MAX_PART_BYTES, remaining)
            if ole.get_size(parts) > limit:
                raise ValueError("구역 또는 문서 크기 상한 초과")
            with ole.openstream(parts) as stream:
                data = stream.read()
            if flags & 1:
                decoder = zlib.decompressobj(wbits=-15)
                data = decoder.decompress(data, max_length=limit + 1)
                if len(data) <= limit and not decoder.eof:
                    raise ValueError("잘린 압축 구역")
            if len(data) > limit:
                raise ValueError("구역 또는 문서 크기 상한 초과")
            remaining -= len(data)
            yield from _hwp_lines(data)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _hwpx_paragraphs(root: ElementTree.Element) -> Iterator[str]:
    paragraphs = []
    stack = [(root, None)]
    while stack:
        element, paragraph = stack.pop()
        tag = _local_name(element.tag)
        if tag == "p":
            paragraph = []
            paragraphs.append(paragraph)
        elif tag == "t" and paragraph is not None:
            if element.text:
                paragraph.append(element.text)
            for child in element:
                if replacement := HWPX_TEXT_CONTROLS.get(_local_name(child.tag)):
                    paragraph.append(replacement)
                else:
                    paragraph.extend(child.itertext())
                if child.tail:
                    paragraph.append(child.tail)
            continue
        stack.extend((child, paragraph) for child in reversed(element))
    for paragraph in paragraphs:
        yield from "".join(paragraph).split("\n")


def _read_hwpx(path: Path, doc_id: UUID) -> Iterator[str]:
    with ZipFile(path) as archive:
        manifests = []
        sections = []
        xml_size = 0
        for entry in archive.infolist():
            if entry.filename == "META-INF/manifest.xml":
                manifests.append(entry)
            elif match := HWPX_SECTION.fullmatch(entry.filename):
                if entry.file_size > MAX_HWPX_SECTION_BYTES:
                    raise ValueError("구역 크기 상한 초과")
                sections.append((int(match[1]), entry))
            else:
                continue
            xml_size += entry.file_size
        if xml_size > MAX_HWPX_XML_BYTES:
            raise ValueError("문서 크기 상한 초과")

        for entry in manifests:
            with archive.open(entry) as stream:
                root = ElementTree.parse(stream).getroot()
            if any(_local_name(element.tag) == "encryption-data" for element in root.iter()):
                raise RoleInputError("ENCRYPTED", doc_id, "암호화된 HWPX")

        for _, entry in sorted(sections, key=lambda section: section[0]):
            with archive.open(entry) as stream:
                root = ElementTree.parse(stream).getroot()
            yield from _hwpx_paragraphs(root)


def read_spec(path: Path, doc_id: UUID, extension: str, layout: bool = False) -> SpecText:
    ext = extension.lower().lstrip(".")
    if ext == "pdf":
        return _read_pdf(path, doc_id, layout)
    if ext not in EXTENSIONS:
        raise RoleInputError("UNSUPPORTED_FORMAT", doc_id, f"지원하지 않는 확장자 {ext}")
    try:
        with path.open("rb") as stream:
            signature = stream.read(8)
        if signature == OLE_SIGNATURE:
            text = _read_hwp(path, doc_id)
        elif signature.startswith(b"PK\x03\x04"):
            text = _read_hwpx(path, doc_id)
        else:
            raise RoleInputError("PARSE_FAILED", doc_id, "알 수 없는 파일 서명")
        lines = [Line(line) for raw in text if (line := clean(raw)).strip()]
    except RoleInputError:
        raise
    except Exception as e:  # noqa: BLE001 (파서 내부 예외는 종류가 다양하다)
        raise RoleInputError("PARSE_FAILED", doc_id, f"{type(e).__name__}: {str(e)[:200]}") from e
    if not lines:
        raise RoleInputError("EMPTY", doc_id, "문서에 읽을 글자가 없음")
    return SpecText("HWP", lines)
