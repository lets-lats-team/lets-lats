"""S2 층 수 후보: 도면 글자 맨 앞의 층 표기에서 지상 층 개수와 근거 문구를 만든다 (PR 11, D-060)."""
import unicodedata

import ezdxf
import pytest

from worker.cad_floor import floor_count_candidate


def doc_with(*texts, mtext=None):
    doc = ezdxf.new()
    msp = doc.modelspace()
    for text in texts:
        msp.add_text(text)
    if mtext is not None:
        msp.add_mtext(mtext)
    return doc


def test_counts_distinct_above_ground_floors_in_order():
    # 번호가 띄엄띄엄이어도 개수다. 같은 층의 1층과 1F는 처음 본 표기 하나
    doc = doc_with("3층 냉.난방배관 평면도", "1층 냉.난방배관 평면도", "1F", "5F", "3F")
    assert floor_count_candidate(doc) == {"value": 3, "evidenceText": "1층, 3층, 5F"}


def test_basement_and_roof_go_to_evidence_only():
    doc = doc_with("지하1층", "2층", "B2F", "1F", "RF", "지붕층", "옥탑1층")
    assert floor_count_candidate(doc) == {"value": 2, "evidenceText": "B2F, 지하1층, 1F, 2층, RF"}


@pytest.mark.parametrize("texts", [
    ("평면도", "RNW1000F", "1000", "220V-1Ph-60Hz"),
    ("B1F", "RF"),
    (),
])
def test_none_without_above_ground_floor(texts):
    assert floor_count_candidate(doc_with(*texts)) is None


@pytest.mark.parametrize("text", [
    "대전광역시 서구 정림로 78-14 4층",
    "제어선은 B1~16층까지 연결",
    "5층 이상 건물에는 층마다 방화구획을 설치하여야 한다",
    "150 F/D", "2 F.C.U", "20F-01", "30F(냉방)", "150 FL+1200",
    "1~4층", "1F~4F", "1F ~ 4F", "-1층", "0층",
])
def test_misreads_are_ignored(text):
    assert floor_count_candidate(doc_with(text)) is None


def test_misread_basement_and_roof_marks_are_ignored():
    doc = doc_with("2층", "RF-1", "PH(예열기)", "B1-1", "B1", "B0F")
    assert floor_count_candidate(doc) == {"value": 1, "evidenceText": "2층"}


def test_spacing_codes_brackets_case_and_long_forms():
    doc = doc_with("1 층 바 닥", "%%U2층", "(3층)", "[4층] 평면도", "5f", "지상 6층", "7FL", "B1FL", "PH1", "옥상층")
    assert floor_count_candidate(doc) == {
        "value": 7, "evidenceText": "B1FL, 1층, 2층, 3층, 4층, 5F, 지상6층, 7FL, PH1"}


def test_leading_zero_is_same_floor():
    assert floor_count_candidate(doc_with("01층")) == {"value": 1, "evidenceText": "01층"}
    assert floor_count_candidate(doc_with("01층", "1F")) == {"value": 1, "evidenceText": "01층"}


def test_underscore_prefix_mtext_format_code_unicode_escape_and_decomposed_hangul():
    doc = doc_with("_2F", "1F" + unicodedata.normalize("NFD", "평면도"), "4\\U+CE35", mtext="%%U3층")
    assert floor_count_candidate(doc) == {"value": 4, "evidenceText": "1F, 2F, 3층, 4층"}


@pytest.mark.parametrize("texts, evidence", [
    (("1F", "옥상층-1", "RF"), "1F, RF"),        # 긴 표기가 실패해도 짧은 `옥상`으로 다시 맞지 않는다
    (("1F", "옥상층 ~ RF"), "1F"),
    (("1F", "−1F"), "1F"),                  # 유니코드 마이너스가 붙은 지하 표기는 지상이 아니다
    (("1F", "■5층 이상 건물의 각 층마다 방화구획을 설치할 것"), "1F"),   # 기호까지 21자
])
def test_no_backtracking_minus_sign_and_length_before_strip(texts, evidence):
    assert floor_count_candidate(doc_with(*texts))["evidenceText"] == evidence


@pytest.mark.parametrize("roof", ["옥상층", "옥탑1층", "R/F", "ROOF"])
def test_long_roof_marks_are_kept_whole(roof):
    assert floor_count_candidate(doc_with("1층", roof))["evidenceText"] == f"1층, {roof}"


def test_mtext_lines_are_read_one_by_one():
    assert floor_count_candidate(doc_with(mtext="1층\\P2층\\P3층")) == {"value": 3, "evidenceText": "1층, 2층, 3층"}


def test_block_attributes_are_read():
    doc = ezdxf.new()
    block = doc.blocks.new("FLOOR_MARK")
    block.add_attdef("FLOOR", (0, 0))
    doc.modelspace().add_blockref("FLOOR_MARK", (0, 0)).add_auto_attribs({"FLOOR": "4F"})
    assert floor_count_candidate(doc) == {"value": 1, "evidenceText": "4F"}


def test_multiline_block_attribute_is_read_whole():
    doc = ezdxf.new()
    doc.blocks.new("FLOOR_MARK").add_attdef("FLOOR", (0, 0))
    attrib = doc.modelspace().add_blockref("FLOOR_MARK", (0, 0)).add_attrib("FLOOR", "")
    mtext = doc.modelspace().add_mtext("1F\\P2F\\P3F")
    attrib.embed_mtext(mtext)
    doc.modelspace().delete_entity(mtext)        # 속성 안의 글자만 남긴다
    assert floor_count_candidate(doc) == {"value": 3, "evidenceText": "1F, 2F, 3F"}
