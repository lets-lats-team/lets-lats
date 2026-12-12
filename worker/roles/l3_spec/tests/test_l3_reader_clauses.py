"""L3 1, 2단계 (원문 읽기, 조항 나누기) 단위 시험. 모델, 네트워크 없음. 원문은 모두 합성 문장이다.
실제 공고 원본으로 하는 조항 수 확인은 eval/tests/test_l3_real_docs.py에 있다."""
import sys
from pathlib import Path
from uuid import uuid4

import pytest

APP = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from l3_minipdf import write_pdf  # noqa: E402  (pymupdf 없이 시험용 PDF)

from worker.roles.contract import RoleInputError  # noqa: E402
from worker.roles.l3_spec.clauses import split_clauses  # noqa: E402
from worker.roles.l3_spec.reader import Line, SpecText, clean, read_spec  # noqa: E402

DOC = uuid4()


def spec(text: str, kind="PDF") -> SpecText:
    return SpecText(kind, [Line(t) for t in text.split("\n")])


def nos(doc):
    return list(doc.clauses)


# ---- 1단계 읽기 ----

def test_clean_removes_parser_artifacts():
    assert clean("\x07가. 자동제어기능") == "가. 자동제어기능"          # 제어 문자
    assert clean("￿공사구역은") == "공사구역은"                       # 미할당 문자(체크박스)
    assert clean("a\xa0b\x07c") == "a bc"


def _pdf(tmp_path, pages):
    return write_pdf(tmp_path / "s.pdf", pages)


def test_read_pdf_pages_and_image_pages(tmp_path):
    f = _pdf(tmp_path, [["- 1 -", "1. Scope", "body line"], ["- 2 -"], ["2. Pipe", "- 3 -"]])
    s = read_spec(f, DOC, "pdf")
    assert s.kind == "PDF" and s.pages == 3 and s.image_pages == [2]
    assert [(x.text, x.page) for x in s.lines if x.text] == [("1. Scope", 1), ("body line", 1), ("2. Pipe", 3)]


def test_read_pdf_with_leading_line_feed(tmp_path):
    path = _pdf(tmp_path, [["1. Example"]])
    path.write_bytes(b"\n" + path.read_bytes())
    assert read_spec(path, DOC, "pdf").lines == [Line("1. Example", 1)]


@pytest.mark.parametrize("extension", ["hwp", "hwpx"])
def test_hwp_extensions_reject_pdf_signature(tmp_path, extension):
    with pytest.raises(RoleInputError) as caught:
        read_spec(_pdf(tmp_path, [["1. Example"]]), DOC, extension)
    assert caught.value.code == "PARSE_FAILED"


def test_read_errors(tmp_path):
    with pytest.raises(RoleInputError) as e:
        read_spec(_pdf(tmp_path, [["- 1 -"]]), DOC, "pdf")
    assert e.value.code == "EMPTY" and e.value.document_id == DOC
    with pytest.raises(RoleInputError) as e:
        read_spec(tmp_path / "x.doc", DOC, "doc")
    assert e.value.code == "UNSUPPORTED_FORMAT"
    for ext in ("hwp", "hwpx"):
        path = tmp_path / f"spec.{ext}"
        path.write_bytes(b"unknown file")
        with pytest.raises(RoleInputError) as e:
            read_spec(path, DOC, ext)
        assert e.value.code == "PARSE_FAILED"
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    with pytest.raises(RoleInputError) as e:
        read_spec(bad, DOC, "pdf")
    assert e.value.code == "PARSE_FAILED"


# ---- 2단계 조항 나누기 ----

def test_s24_style_boxes_restart_numbering():
    d = split_clauses(spec("표지\n□ 일반사항\n1. 공사명 : 시험\n2. 일반사항\n 가. 제품은 준수한다.\n"
                           "5. 번호가 이어지지 않는 끊긴 줄\n4. 하나 건너뛴 번호\n"
                           "□ 설치 시방서\n1. 실내기 설치\n 가. 설치 위치\n    ① 흡입구 부근\n"
                           "2. 냉매 배관\n 가. 냉매 배관은\n 나. 1.5～2m 간격으로 지지\n  (1) 유선 리모컨\n   ① 천장 속"))
    assert d.dropped_preamble == 1
    assert nos(d) == ["□1", "□1 1.", "□1 2.", "□1 2. 가.", "□1 4.", "□2", "□2 1.", "□2 1. 가.", "□2 1. 가. ①",
                      "□2 2.", "□2 2. 가.", "□2 2. 나.", "□2 2. 나. (1)", "□2 2. 나. (1) ①"]
    assert "5. 번호가" in d.clauses["□1 2. 가."].text                     # 2. 다음 5.(+3)는 본문
    assert d.clauses["□1 4."].memo.startswith("번호 건너뜀")              # 2. 다음 4.(+2)는 조항 + 메모
    assert d.clauses["□2 1."].parent == "□2" and d.clauses["□2"].children == ["□2 1.", "□2 2."]


def test_s25_style_toc_decimal_nested_skip_and_missing_dot():
    d = split_clauses(spec(
        "시 방 서\n목       차\n제 1 장 일반사항\n      1.1 일반사항\n제 3 장 설치\n"
        "제1장  일반사항\n1.1 일반사항\n1.1.8. 지급자재\n  1) 인도 장소\n1.1.14 기타사항\n  3) 사진 기록\n"
        "  4) 휴일 작업\n      1) 사전 신고\n      2) 승인 후 실시\n  5) 바깥 목록\n"
        "제3장 설치공사\n3.2 냉난방기 설치시방서\n1. 실내기 설치\n2. 자동제어공사\n 1) 자동제어기능\n"
        "3 냉매 배관\n8) 냉매 배관은\n1.5 m 간격으로 지지\n 8) 접합 작업\n 10) 사후 관리"))
    assert d.dropped_toc == 4 and d.dropped_preamble == 1                 # 목차 4줄, 표지 1줄
    assert "1.1.8 1)" in d.clauses and "1.1.14 4) 1)" in d.clauses and "1.1.14 4) 2)" in d.clauses
    assert d.clauses["1.1.14 5)"].parent == "1.1.14"                     # 중첩 목록 뒤 바깥 번호
    assert d.clauses["3.2 3."].memo.startswith("마침표 없는 번호")
    assert "1.5 m 간격으로 지지" in d.clauses["3.2 3. 8)"].text          # 줄 첫머리 1.5는 조항 아님
    assert "3.2 3. 10)" in d.clauses and d.clauses["3.2 3. 10)"].memo.startswith("번호 건너뜀")
    assert not d.duplicates


def test_s26_style_chapters_attachments_and_wrapped_lines():
    d = split_clauses(spec(
        "공통시방서\n□ 일반사항\n ○ 계약자는\n첨부1\n1. 현장 안전 수칙\n2. 출입 관리\n첨부2\n1. 화재 예방\n"
        "목 차\n제 1 장  일 반 사 항\n1. 적용 범위\n제 1 장  일 반 사 항\n1. 적용 범위\n이 시방서는\n"
        "제 3 장  시험형\n2. 장비 설치\n1) 실외기\n(4) 배관 길이는 도면을 따른다\n, 분기 시에도 같다\n(5) 상부 여유 1,000 ㎜"))
    assert nos(d)[:6] == ["□1", "첨부1", "첨부1 1.", "첨부1 2.", "첨부2", "첨부2 1."]
    assert "제1장 1." in d.clauses and d.dropped_toc == 3                 # 목 차, 제1장, 1. 적용 범위
    assert "제3장 2. 1) (5)" in d.clauses and ", 분기 시에도 같다" in d.clauses["제3장 2. 1) (4)"].text


def test_duplicate_numbers_get_suffix_and_subtree_text():
    d = split_clauses(spec("1. 가\n1. 나\n 가. 하위 문장\n  ① 더 아래"))
    assert nos(d) == ["1.", "1.#2", "1.#2 가.", "1.#2 가. ①"] and d.duplicates == ["1."]
    assert d.subtree_text("1.#2") == "1. 나\n 가. 하위 문장\n  ① 더 아래"


def test_table_lines_are_body():
    d = split_clauses(spec("1.2.8 보온공사\n| 1. 장비류 철거 2. 구멍뚫기 |\n| 결로방지용 | 25T |"))
    assert nos(d) == ["1.2.8"] and "25T" in d.clauses["1.2.8"].text


def test_package_imports_follow_contract():
    from worker.roles import rules
    assert [v for v in rules.scan(Path(__file__).resolve().parents[2]) if v.startswith("l3_spec/")] == []



# ---- 목차 빼기 (2026-11-30 R2R3 1단계 선행 수정 1-7) ----

def test_toc_with_dot_leaders_and_page_numbers_dropped():
    d = split_clauses(spec("목 차\n제1장 일반사항 ...... 1\n1. 적용 범위 ··· 1\n제2장 설치 - 3 -\n"
                           "제1장 일반사항\n1. 적용 범위\n이 시방서는 시험 공사에 적용한다.\n제2장 설치\n1. 실외기"))
    assert d.dropped_toc == 4 and not d.duplicates                         # 목 차 + 목차 항목 3줄
    assert nos(d) == ["제1장", "제1장 1.", "제2장", "제2장 1."]


def test_toc_key_strips_page_numbers():
    from worker.roles.l3_spec.clauses import _toc_key
    for t in ("제1장 일반사항 ...... 1", "제 1 장 일반사항 - 3 -", "제1장 일반사항 12", "제1장 일반사항 ··· 7"):
        assert _toc_key(t) == "제1장일반사항", t
    assert _toc_key("1.1 일반사항") == "1.1일반사항"


def test_toc_does_not_drop_body_when_title_repeats_far_below():
    """목차 첫 항목과 같은 글이 본문 한참 뒤에만 나오면(반복 머리글) 그 사이 본문을 지우지 않는다."""
    body = [f"{k}. 시험 조항 {k}" for k in range(1, 6)]
    long_line = ("이 조항은 목차 형식이 아닌 긴 본문 문장으로, 쪽 번호도 점선도 없이 길게 이어지는 설명을 담고 있어 "
                 "목차 항목으로 볼 수 없으며 시공자는 이 문장을 읽고 현장 조건을 감독자와 미리 협의하여야 한다")
    text = "\n".join(["목차", "시험 공사 시방서"] + body + [long_line] + ["6. 시험 조항 6", "시험 공사 시방서"])
    d = split_clauses(spec(text))
    assert d.dropped_toc == 1                                              # '목차' 줄만 뺌
    assert nos(d)[:6] == ["1.", "2.", "3.", "4.", "5.", "6."]


def test_toc_search_has_upper_bound():
    short = [f"항목 {k}" for k in range(130)]                              # 짧은 줄이 상한(120줄)보다 많음
    text = "\n".join(["목차", "제1장 일반사항"] + short + ["제1장 일반사항", "1. 적용 범위"])
    d = split_clauses(spec(text))
    assert d.dropped_toc == 1 and "제1장" in d.clauses                     # 상한 안에서 못 찾으면 '목차' 줄만 뺌
