"""DXF CP949 대리 문자 복구 시험. 합성 DXF 파일로 레이어, 블록, 개체 글자 정합성을 확인한다."""
import json
import re
from pathlib import Path

import ezdxf

from worker.cad import _recover_text, layer_summary, read_dxf

_SURROGATE = re.compile(r"[\ud800-\udfff]")


def _to_cp949_surrogates(text: str) -> str:
    """UTF-8 판독기가 CP949 바이트를 읽을 때 생기는 대리 문자 문자열을 만든다."""
    return text.encode("cp949").decode("utf-8", "surrogateescape")


def _write_dxf_with_cp949_tokens(path: Path, doc, replacements: dict[str, str]) -> None:
    """정상 DXF를 저장한 뒤 자리표시자 토큰을 원시 CP949 바이트로 바꿔 오염된 파일을 만든다."""
    doc.saveas(path)
    raw = path.read_bytes()
    for placeholder, korean in replacements.items():
        raw = raw.replace(placeholder.encode("ascii"), korean.encode("cp949"))
    path.write_bytes(raw)


def _assert_no_surrogates(doc) -> None:
    for layer in doc.layers:
        assert not _SURROGATE.search(layer.dxf.name)
    for block in doc.blocks:
        assert not _SURROGATE.search(block.name)
    for entity in doc.entitydb.values():
        if entity.dxf.hasattr("layer"):
            assert not _SURROGATE.search(entity.dxf.layer)
        kind = entity.dxftype()
        if kind == "INSERT":
            assert not _SURROGATE.search(entity.dxf.name)
        elif kind in ("TEXT", "ATTRIB", "ATTDEF"):
            assert not _SURROGATE.search(entity.dxf.get("text", ""))
            if kind in ("ATTRIB", "ATTDEF") and entity.has_embedded_mtext_entity:
                assert not _SURROGATE.search(entity.virtual_mtext_entity().text)
        elif kind == "MTEXT":
            assert not _SURROGATE.search(entity.text)


def test_recover_cp949_surrogates_including_accidental_utf8():
    # '실내기'의 CP949 바이트 일부가 우연히 2바이트 UTF-8(\u01f3)로 읽힌 경우
    s1 = _to_cp949_surrogates("GHP 실내기")
    assert "\u01f3" in s1 and _SURROGATE.search(s1)
    assert _recover_text(s1) == "GHP 실내기"

    # '제어선'의 CP949 바이트 일부가 우연히 3바이트 UTF-8(\uef31)로 읽힌 경우
    s2 = _to_cp949_surrogates("DVM_제어선")
    assert "\uef31" in s2 and _SURROGATE.search(s2)
    assert _recover_text(s2) == "DVM_제어선"


def test_read_dxf_recovers_layers_blocks_entities_and_embedded_mtext(tmp_path):
    doc = ezdxf.new("R2018")
    doc.layers.add("LAY_INDOOR")
    blk = doc.blocks.new("BLK_UNIT")
    blk.add_text("TXT_MODEL", dxfattribs={"layer": "LAY_INDOOR", "height": 10}).set_placement((0, 0))
    blk.add_attdef("TAG_NM", (0, 0))
    blk.add_attdef("TAG_EMB", (0, 0))

    msp = doc.modelspace()
    msp.add_text("TXT_TITLE", dxfattribs={"layer": "LAY_INDOOR", "height": 20}).set_placement((10, 20))
    msp.add_mtext("MTXT_NOTE", dxfattribs={"layer": "LAY_INDOOR", "char_height": 15})
    ins = msp.add_blockref("BLK_UNIT", (50, 60), dxfattribs={"layer": "LAY_INDOOR"})
    ins.add_attrib("TAG_NM", "ATT_VAL", (50, 60), dxfattribs={"layer": "LAY_INDOOR"})
    att_emb = ins.add_attrib("TAG_EMB", "", (50, 80), dxfattribs={"layer": "LAY_INDOOR"})
    emb = msp.add_mtext("EMB_VAL")
    att_emb.embed_mtext(emb)
    msp.delete_entity(emb)

    dxf_path = tmp_path / "broken_cp949.dxf"
    _write_dxf_with_cp949_tokens(
        dxf_path,
        doc,
        {
            "LAY_INDOOR": "냉난방 실내기",
            "BLK_UNIT": "실내기블록",
            "TXT_MODEL": "천장형 카세트",
            "TXT_TITLE": "장비일람표",
            "MTXT_NOTE": "DVM_제어선 배관",
            "TAG_NM": "장비명",
            "TAG_EMB": "배관메모",
            "ATT_VAL": "실외기",
            "EMB_VAL": "냉매배관",
        },
    )

    loaded = read_dxf(dxf_path)
    _assert_no_surrogates(loaded)

    layer_names = {layer.dxf.name for layer in loaded.layers}
    assert "냉난방 실내기" in layer_names

    # 모델 공간과 블록 개체의 레이어 이름이 레이어 표와 정확히 맞는다
    for e in loaded.modelspace():
        assert e.dxf.layer == "냉난방 실내기"
    inserts = list(loaded.modelspace().query("INSERT"))
    assert len(inserts) == 1
    assert inserts[0].dxf.name == "실내기블록"
    blk_loaded = loaded.blocks.get("실내기블록")
    assert blk_loaded is not None
    blk_texts = [e.dxf.text for e in blk_loaded if e.dxftype() == "TEXT"]
    assert blk_texts == ["천장형 카세트"]

    # 일반 속성과 내장 MTEXT 속성까지 복구된다
    att_by_tag = {a.dxf.tag: a for a in inserts[0].attribs}
    assert att_by_tag["장비명"].dxf.text == "실외기"
    assert att_by_tag["배관메모"].virtual_mtext_entity().plain_text() == "냉매배관"

    # layer_summary 반환 모양 유지 및 UTF-8 JSON 직렬화 성공
    summary = layer_summary(loaded)
    encoded = json.dumps(summary, ensure_ascii=False)
    assert "냉난방 실내기" in encoded
    item = next(row for row in summary if row["name"] == "냉난방 실내기")
    assert set(item.keys()) == {"name", "entityCounts", "textSamples"}
    assert "장비일람표" in item["textSamples"]
    assert "DVM_제어선 배관" in item["textSamples"]


def test_duplicate_layers_merge_cleanly_after_recovery(tmp_path):
    doc = ezdxf.new("R2018")
    doc.layers.add("냉매배관")
    doc.layers.add("DUP_PIPE")
    msp = doc.modelspace()
    msp.add_text("A", dxfattribs={"layer": "냉매배관"})
    msp.add_text("B", dxfattribs={"layer": "DUP_PIPE"})

    dxf_path = tmp_path / "dup_layer.dxf"
    _write_dxf_with_cp949_tokens(dxf_path, doc, {"DUP_PIPE": "냉매배관"})

    loaded = read_dxf(dxf_path)
    _assert_no_surrogates(loaded)
    matching = [ly.dxf.name for ly in loaded.layers if ly.dxf.name == "냉매배관"]
    assert len(matching) == 1
    entity_layers = [e.dxf.layer for e in loaded.modelspace()]
    assert entity_layers == ["냉매배관", "냉매배관"]


def test_empty_ghost_block_and_nonempty_block_collision(tmp_path):
    doc = ezdxf.new("R2018")
    # 빈 유령 블록과 내용 있는 오염 블록이 같은 이름으로 충돌하는 경우
    doc.blocks.new("실내기심볼")
    real_blk = doc.blocks.new("GHOST_TARGET")
    real_blk.add_text("UNIT_A", dxfattribs={"height": 10})

    # 내용이 있는 정상 블록과 내용 있는 오염 블록이 충돌하는 경우
    keep_blk = doc.blocks.new("실외기심볼")
    keep_blk.add_text("KEEP_1", dxfattribs={"height": 10})
    other_blk = doc.blocks.new("COLLIDE_TARGET")
    other_blk.add_text("KEEP_2", dxfattribs={"height": 10})

    msp = doc.modelspace()
    msp.add_blockref("GHOST_TARGET", (0, 0))
    msp.add_blockref("실외기심볼", (100, 0))
    msp.add_blockref("COLLIDE_TARGET", (200, 0))

    dxf_path = tmp_path / "block_collision.dxf"
    _write_dxf_with_cp949_tokens(
        dxf_path,
        doc,
        {"GHOST_TARGET": "실내기심볼", "COLLIDE_TARGET": "실외기심볼"},
    )

    loaded = read_dxf(dxf_path)
    _assert_no_surrogates(loaded)

    # 빈 유령 블록은 지워지고 내용 있는 블록이 제 이름을 차지한다
    b_in = loaded.blocks.get("실내기심볼")
    assert b_in is not None
    assert [e.dxf.text for e in b_in if e.dxftype() == "TEXT"] == ["UNIT_A"]

    # 둘 다 내용이 있으면 뒤쪽 블록에 번호가 붙고 참조가 끊어지지 않는다
    ins_list = list(loaded.modelspace().query("INSERT"))
    names = [ins.dxf.name for ins in ins_list]
    assert names[0] == "실내기심볼"
    assert names[1] == "실외기심볼"
    assert names[2] == "실외기심볼_2"
    for name in names:
        blk = loaded.blocks.get(name)
        assert blk is not None and len(blk) == 1


def test_normal_utf8_drawing_is_untouched(tmp_path):
    doc = ezdxf.new("R2018")
    doc.layers.add("기계_실내기")
    blk = doc.blocks.new("정상블록")
    blk.add_text("천장형 4Way", dxfattribs={"layer": "기계_실내기"})
    msp = doc.modelspace()
    msp.add_text("정상 한글 라벨 7.2kW", dxfattribs={"layer": "기계_실내기"})
    msp.add_mtext("여러 줄\\P정상 MTEXT", dxfattribs={"layer": "기계_실내기"})
    msp.add_blockref("정상블록", (10, 20), dxfattribs={"layer": "기계_실내기"})

    dxf_path = tmp_path / "normal.dxf"
    doc.saveas(dxf_path)

    loaded = read_dxf(dxf_path)
    assert loaded.layers.has_entry("기계_실내기")
    assert loaded.blocks.get("정상블록") is not None
    texts = [e.dxf.text for e in loaded.modelspace().query("TEXT")]
    assert texts == ["정상 한글 라벨 7.2kW"]
    mtexts = [e.plain_text() for e in loaded.modelspace().query("MTEXT")]
    assert mtexts == ["여러 줄\n정상 MTEXT"]


def test_undecodable_bytes_leave_zero_surrogates(tmp_path):
    # CP949로도 풀리지 않는 바이트나 비정상 대리 문자가 있어도 대리 문자를 남기지 않는다
    broken_cases = [
        "\udcff\udcfe",
        "한글\udc80테스트",
        "\ud800깨진글자",
    ]
    for raw in broken_cases:
        fixed = _recover_text(raw)
        assert not _SURROGATE.search(fixed)
        json.dumps({"v": fixed}, ensure_ascii=False)

    doc = ezdxf.new("R2018")
    doc.modelspace().add_text("RAW_BAD_TEXT")
    dxf_path = tmp_path / "bad_bytes.dxf"
    doc.saveas(dxf_path)
    raw = dxf_path.read_bytes().replace(b"RAW_BAD_TEXT", b"\xff\xfe\x80BAD")
    dxf_path.write_bytes(raw)

    loaded = read_dxf(dxf_path)
    _assert_no_surrogates(loaded)
    json.dumps(layer_summary(loaded), ensure_ascii=False)


def test_valid_hangul_next_to_cp949_bytes_is_kept():
    assert _recover_text("기기" + _to_cp949_surrogates("가")) == "기기가"
    assert _recover_text("실외기 " + _to_cp949_surrogates("배관")) == "실외기 배관"
