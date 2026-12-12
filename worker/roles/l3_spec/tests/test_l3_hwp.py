"""합성 문서로 HWP와 HWPX 원문 읽기와 근거 위치를 확인한다."""
import zlib
from io import BytesIO
from struct import pack
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from worker.roles.contract import DocumentRef, RoleInputError
from worker.roles.l3_spec import reader
from worker.roles.l3_spec.clauses import split_clauses
from worker.roles.l3_spec.module import MODULE
from worker.roles.l3_spec.reader import Line, SpecText, read_spec
from worker.roles.testing import FakeContext, run_task

DOC = uuid4()


def _hwpx(path, entries):
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return path


@pytest.mark.parametrize("extension", ["hwpx", "hwp"])
def test_hwpx_reads_paragraphs_and_table_cells_in_order(tmp_path, extension):
    path = _hwpx(tmp_path / f"spec.{extension}", {
        "Contents/section10.xml": '<section xmlns="urn:test:2"><p><run><t>마지막 구역</t></run></p></section>',
        "Contents/section2.xml": '''<s:section xmlns:s="urn:test:1" xmlns:p="urn:test:paragraph">
          <p:p><p:run><p:t>첫 구역</p:t><p:t> 제목</p:t></p:run>
            <p:tbl><p:tr><p:tc><p:p><p:run><p:t>표의 첫 칸</p:t></p:run></p:p>
            <p:p><p:run><p:t>표의 다음 문단</p:t></p:run></p:p></p:tc></p:tr></p:tbl>
          </p:p>
          <p:p><p:run><p:t>   </p:t></p:run></p:p>
          <p:p><p:run><p:t>  표 뒤 문단</p:t></p:run></p:p>
        </s:section>''',
    })

    assert read_spec(path, DOC, extension) == SpecText("HWP", [
        Line("첫 구역 제목"), Line("표의 첫 칸"), Line("표의 다음 문단"), Line("  표 뒤 문단"), Line("마지막 구역"),
    ])


def test_hwpx_keeps_text_after_inline_element(tmp_path):
    path = _hwpx(tmp_path / "spec.hwpx", {
        "Contents/section0.xml": '<section><p><t>배관 <lineBreak/>재사용</t></p></section>',
    })
    assert read_spec(path, DOC, "hwpx").lines == [Line("배관 "), Line("재사용")]


def test_hwpx_tab_and_line_break_preserve_clauses(tmp_path):
    path = _hwpx(tmp_path / "spec.hwpx", {
        "Contents/section0.xml": (
            '<section xmlns:hp="urn:test:paragraph"><hp:p><hp:run>'
            '<hp:t>1.2 냉매배관<hp:tab/>동관 사용<hp:lineBreak/>2.1 실외기</hp:t>'
            '</hp:run></hp:p></section>'
        ),
    })

    spec = read_spec(path, DOC, "hwpx")
    assert spec.lines == [Line("1.2 냉매배관\t동관 사용"), Line("2.1 실외기")]
    assert list(split_clauses(spec).clauses) == ["1.2", "2.1"]


@pytest.mark.parametrize(("text", "expected"), [
    ("배관<nbSpace/>설치", "배관 설치"),
    ("배관<fwSpace/>설치", "배관 설치"),
    ("배관<hyphen/>시험", "배관-시험"),
])
def test_hwpx_preserves_inline_text_controls(tmp_path, text, expected):
    path = _hwpx(tmp_path / "spec.hwpx", {
        "Contents/section0.xml": f"<section><p><t>{text}</t></p></section>",
    })
    assert read_spec(path, DOC, "hwpx").lines == [Line(expected)]


def test_hwpx_keeps_text_in_and_around_unknown_inline_elements(tmp_path):
    path = _hwpx(tmp_path / "spec.hwpx", {
        "Contents/section0.xml": (
            "<section><p><t>배관<markpenBegin>은</markpenBegin>시험<markpenEnd/>한다</t></p></section>"
        ),
    })
    assert read_spec(path, DOC, "hwpx").lines == [Line("배관은시험한다")]


@pytest.mark.parametrize(("entries", "code"), [
    ({"META-INF/manifest.xml": '<manifest xmlns="urn:test"><entry><encryption-data/></entry></manifest>',
      "Contents/section0.xml": "암호화된 본문"}, "ENCRYPTED"),
    ({"Contents/section0.xml": "<section>"}, "PARSE_FAILED"),
    ({"Contents/section0.xml": "<section><p><t> </t></p></section>"}, "EMPTY"),
])
def test_hwpx_read_errors(tmp_path, entries, code):
    path = _hwpx(tmp_path / "spec.hwpx", entries)
    with pytest.raises(RoleInputError) as caught:
        read_spec(path, DOC, "hwpx")
    assert (caught.value.code, caught.value.document_id) == (code, DOC)


def test_hwpx_ignores_large_bindata(tmp_path):
    path = _hwpx(tmp_path / "spec.hwpx", {
        "Contents/section0.xml": "<section><p><t>시험 본문</t></p></section>",
    })
    with ZipFile(path, "a", compression=ZIP_DEFLATED) as archive, archive.open("BinData/image.bin", "w") as image:
        chunk = bytes(1024 * 1024)
        for _ in range(51):
            image.write(chunk)

    assert read_spec(path, DOC, "hwpx").lines == [Line("시험 본문")]


def test_hwpx_checks_first_of_duplicate_manifests_for_encryption(tmp_path):
    manifest = "META-INF/manifest.xml"
    path = _hwpx(tmp_path / "spec.hwpx", {
        manifest: "<manifest><encryption-data/></manifest>",
        "Contents/section0.xml": "<section><p><t>시험 본문</t></p></section>",
    })
    with ZipFile(path, "a") as archive, pytest.warns(UserWarning, match="Duplicate name"):
        archive.writestr(manifest, "<manifest/>")

    with pytest.raises(RoleInputError) as caught:
        read_spec(path, DOC, "hwpx")
    assert caught.value.code == "ENCRYPTED"


@pytest.mark.parametrize(("section_count", "section_size", "manifest_size"), [(1, 21, 1), (2, 17, 17)])
def test_hwpx_checks_xml_size_limits_before_opening_entries(
    tmp_path, monkeypatch, section_count, section_size, manifest_size,
):
    manifest = "META-INF/manifest.xml"
    xml = "<section><p><t>시험 본문</t></p></section>"
    path = _hwpx(tmp_path / "spec.hwpx", {
        manifest: "<manifest/>", **{f"Contents/section{i}.xml": xml for i in range(section_count)},
    })
    list_entries = ZipFile.infolist

    def list_large_entries(self):
        entries = list_entries(self)
        for entry in entries:
            size = manifest_size if entry.filename == manifest else section_size
            entry.file_size = size * 1024 * 1024
        return entries

    def unexpected_open(*args, **kwargs):
        pytest.fail("크기 검사 전에 항목을 열었음")

    monkeypatch.setattr(ZipFile, "infolist", list_large_entries)
    monkeypatch.setattr(ZipFile, "open", unexpected_open)
    with pytest.raises(RoleInputError, match="크기 상한") as caught:
        read_spec(path, DOC, "hwpx")
    assert caught.value.code == "PARSE_FAILED"


@pytest.mark.parametrize(("extension", "code"), [
    ("pdf", "PARSE_FAILED"), ("hwp", "PARSE_FAILED"), ("hwpx", "PARSE_FAILED"), ("doc", "UNSUPPORTED_FORMAT"),
])
def test_format_rejects_unknown_signature_or_extension(tmp_path, extension, code):
    path = tmp_path / f"spec.{extension}"
    path.write_bytes(b"unknown file")
    with pytest.raises(RoleInputError) as caught:
        read_spec(path, DOC, extension)
    assert caught.value.code == code


@pytest.fixture
def hwp(tmp_path, monkeypatch):
    import olefile

    def make(sections, *, flags=0, view_text=False, signature=b"HWP Document File", major=5):
        path = tmp_path / "spec.hwp"
        path.write_bytes(bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1"))
        streams = {("FileHeader",): signature.ljust(32, b"\0") + bytes((0, 0, 0, major)) + pack("<I", flags)}
        streams.update({("BodyText", f"Section{i}"): section for i, section in sections.items()})

        class FakeOle:
            def __init__(self, filename, *, raise_defects=olefile.DEFECT_FATAL):
                assert filename == path

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def listdir(self):
                return [list(name) for name in streams]

            def exists(self, name):
                return name == "ViewText" and view_text

            def get_size(self, name):
                return len(streams[self._parts(name)])

            def openstream(self, name):
                return BytesIO(streams[self._parts(name)])

            @staticmethod
            def _parts(name):
                return tuple(name.split("/") if isinstance(name, str) else name)

        monkeypatch.setattr(olefile, "OleFileIO", FakeOle)
        return path

    return make


def _record(text, *, tag=67):
    body = text.encode("utf-16le")
    size = len(body)
    header = pack("<I", min(size, 0xFFF) << 20 | tag)
    return header + (pack("<I", size) if size >= 0xFFF else b"") + body


def _deflate(data):
    compressor = zlib.compressobj(wbits=-15)
    return compressor.compress(data) + compressor.flush()


@pytest.mark.parametrize("compressed", [False, True])
def test_hwp_reads_records_controls_and_sections_in_order(hwp, compressed):
    long_text = "가" * 2050
    path = hwp({i: _deflate(data) if compressed else data for i, data in {
        10: _record(long_text),
        1: _record("표의 문단\r"),
        0: _record("무시할 레코드", tag=68) + _record(
            "처음\x09ABCDEF\x09탭\x0bGHIJKL\x0b뒤\x04MNOPQR\x04\n\n다음\xa0줄😀\x00\x18\x1f\r"
        ),
    }.items()}, flags=int(compressed))

    assert read_spec(path, DOC, "hwp") == SpecText("HWP", [
        Line("처음\t탭뒤"), Line("다음 줄😀- "), Line("표의 문단"), Line(long_text),
    ])


@pytest.mark.parametrize(("text", "lines"), [
    ("AB\x18CD", [Line("AB-CD")]),
    ("25\x1ekW", [Line("25 kW")]),
    ("25\x1fkW", [Line("25 kW")]),
    ("본문\r뒤", [Line("본문"), Line("뒤")]),
])
def test_hwp_preserves_text_controls(hwp, text, lines):
    assert read_spec(hwp({0: _record(text)}), DOC, "hwp").lines == lines


@pytest.mark.parametrize(("header", "code"), [
    ({"flags": 2}, "ENCRYPTED"),
    ({"flags": 4}, "ENCRYPTED"),
    ({"view_text": True}, "ENCRYPTED"),
    ({"signature": b"Not an HWP"}, "PARSE_FAILED"),
    ({"major": 6}, "PARSE_FAILED"),
    ({}, "EMPTY"),
])
def test_hwp_header_errors(hwp, header, code):
    with pytest.raises(RoleInputError) as caught:
        read_spec(hwp({}, **header), DOC, "hwp")
    assert (caught.value.code, caught.value.document_id) == (code, DOC)


@pytest.mark.parametrize("section", [
    b"\x00", pack("<I", 0xFFF << 20 | 67) + b"\x00\x10", _record("잘린 레코드")[:-1], _record("잘린 제어\x09"),
], ids=["short-header", "short-extended-length", "short-body", "short-control"])
def test_hwp_rejects_truncated_records(hwp, section):
    with pytest.raises(RoleInputError, match="레코드|제어") as caught:
        read_spec(hwp({0: section}), DOC, "hwp")
    assert caught.value.code == "PARSE_FAILED"


def test_hwp_rejects_compressed_section_without_end_marker(hwp):
    section = _deflate(_record("시험 본문"))[:-1]
    with pytest.raises(RoleInputError, match="잘린 압축 구역") as caught:
        read_spec(hwp({0: section}, flags=1), DOC, "hwp")
    assert caught.value.code == "PARSE_FAILED"


def test_hwp_rejects_truncated_ole_section(tmp_path):
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    header = pack("<8s16s5H6x9I", reader.OLE_SIGNATURE, bytes(16),
                  0x3E, 3, 0xFFFE, 9, 6, 0, 1, 1, 0, 4096, 2, 1, end, 0)
    difat = pack("<109I", 0, *([free] * 108))
    fat = pack("<128I", 0xFFFFFFFD, end, end, end, *([free] * 124))

    def entry(name, kind, *, left=free, child=free, start=end, size=0):
        name = (name + "\0").encode("utf-16le")
        return pack("<64sHBBIII16sIQQIQ", name, len(name), kind, 1, left, free, child, bytes(16), 0, 0, 0, start, size)

    directory = b"".join((
        entry("Root Entry", 5, child=1, start=3, size=128),
        entry("FileHeader", 2, left=2, start=0, size=40),
        entry("BodyText", 1, child=3),
        entry("Section0", 2, start=1, size=128),
    ))
    minifat = pack("<128I", end, end, *([free] * 126))
    file_header = b"HWP Document File".ljust(32, b"\0") + pack("<II", 5 << 24, 0)
    # 구역 크기는 작은 구획 두 개를 가리키지만 실제 사슬은 하나만 담는다.
    ministream = (file_header.ljust(64, b"\0") + _record("가" * 30)).ljust(512, b"\0")
    path = tmp_path / "spec.hwp"
    path.write_bytes(header + difat + fat + directory + minifat + ministream)

    with pytest.raises(RoleInputError, match="incomplete OLE stream") as caught:
        read_spec(path, DOC, "hwp")
    assert caught.value.code == "PARSE_FAILED"


@pytest.mark.parametrize("compressed", [False, True])
def test_hwp_checks_section_size_before_opening_stream(hwp, monkeypatch, compressed):
    import olefile

    data = _record("시험 본문")
    section = _deflate(data) if compressed else data
    path = hwp({0: section}, flags=int(compressed))
    monkeypatch.setattr(reader, "MAX_PART_BYTES", len(section) - 1)
    opened = []
    open_stream = olefile.OleFileIO.openstream

    def track_open(self, name):
        opened.append(name)
        return open_stream(self, name)

    monkeypatch.setattr(olefile.OleFileIO, "openstream", track_open)
    with pytest.raises(RoleInputError, match="크기 상한") as caught:
        read_spec(path, DOC, "hwp")
    assert caught.value.code == "PARSE_FAILED"
    assert opened == ["FileHeader"]


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize(("part_limit", "document_limit"), [(30, 200), (60, 70)])
def test_hwp_applies_part_and_document_limits(hwp, monkeypatch, compressed, part_limit, document_limit):
    data = _record("가" * 20)
    section = _deflate(data) if compressed else data
    monkeypatch.setattr(reader, "MAX_PART_BYTES", part_limit)
    monkeypatch.setattr(reader, "MAX_DOCUMENT_BYTES", document_limit)
    with pytest.raises(RoleInputError, match="크기 상한") as caught:
        read_spec(hwp({0: section, 1: section}, flags=int(compressed)), DOC, "hwp")
    assert caught.value.code == "PARSE_FAILED"


def test_l3_hwp_evidence_has_clause_without_page(hwp):
    quote = "실외기 용량은 25 kW 이상으로 한다"
    path = hwp({0: _record(f"1. {quote}")})
    doc = DocumentRef(id=DOC, role="SPEC", file_name=path.name, extension="hwp")
    task, = MODULE.prepare(FakeContext(paths={DOC: path}), doc)
    location = {"clause_no": "1.", "chunk": 0}
    assert (task.source.kind, task.source.location) == ("HWP", location)
    assert quote in task.parts[0].text

    reply = {"task": "SPEC_RULES", "rules": [{
        "clause_no": "1.", "item": "outdoor_unit", "attribute": "capacity_kw", "operator": ">=",
        "value": "25", "unit": "kW", "quote": quote,
    }]}
    result, = run_task(MODULE, task, lambda *_: reply, "primary")
    assert result.status == "PENDING"
    evidence, = result.candidates["primary"].evidence
    assert (evidence.kind, evidence.location, evidence.quote) == ("HWP", location, quote)
