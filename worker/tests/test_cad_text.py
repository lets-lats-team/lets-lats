"""도면 글자 추출, 분류, 장비일람표 판독 시험. 합성 DXF만으로 검증한다."""
import math

import ezdxf
import pytest
from ezdxf.entities.acad_table import AcadTableBlockContent
from ezdxf.enums import TextEntityAlignment

from worker.cad_text import Label, ScheduleRow, equipment_schedule, labels
from worker.model_match import for_unit


def test_schedule_prefers_repeated_hp_and_ehp_mark_over_left_short_text():
    from worker.cad_text import _col_bounds, _infer_columns

    centers = [0, 100, 200, 300, 400, 500, 600]
    def cell(text, column, y):
        return Label(text, "", "TEXT", "LEGEND_TABLE", centers[column], y, 10, text, "OTHER")
    headers = [cell("수량(대)", 5, 300), cell("냉방용량(kW)", 6, 300)]
    body = []
    for i, hp in enumerate(("2.0HP", "3.2HP", "6.0HP")):
        y = 200-i*40
        row = {j: [cell(word, j, y)] for j, word in enumerate(("DRAWN", "DESIGNED", "CHECKED", "TITLE"))}
        row[4] = [cell(hp, 4, y), cell("EHP", 4, y-10)]
        row[5] = [cell("2", 5, y)]
        row[6] = [cell("9.0", 6, y)]
        body.append(row)
    result = _infer_columns(headers, body, centers, _col_bounds(centers), 10)
    assert result["mark_col"] == 4


def _add_row(msp, xs: list[float], y: float, values: list[str], height: float = 20.0, layer: str = "0"):
    for x, val in zip(xs, values):
        if val:
            msp.add_text(val, dxfattribs={"height": height, "layer": layer}).set_placement(
                (x, y), align=TextEntityAlignment.MIDDLE_CENTER
            )


def test_labels_extracts_text_mtext_attrib_nested_blocks_ocs_and_table():
    doc = ezdxf.new("R2018")
    doc.layers.add("EQ_LAYER")
    msp = doc.modelspace()

    # 1. 모델 공간 TEXT
    msp.add_text("AM072BN4DBH1", dxfattribs={"height": 10, "layer": "EQ_LAYER"}).set_placement(
        (100, 200), align=TextEntityAlignment.MIDDLE_CENTER
    )

    # 2. 서식 코드가 들어간 MTEXT
    msp.add_mtext(
        r"{\fGulim;\H1.2x;7.2kW}",
        dxfattribs={"char_height": 10, "insert": (300, 200), "attachment_point": 5, "layer": "EQ_LAYER"},
    )

    # 3. OCS extrusion(0, 0, -1)이 뒤집힌 TEXT (OCS x=+50 -> WCS x=-50)
    msp.add_text(
        "OCS_TEXT",
        dxfattribs={"height": 10, "extrusion": (0, 0, -1), "layer": "EQ_LAYER"},
    ).set_placement((50, 20), align=TextEntityAlignment.MIDDLE_CENTER)

    # 4. 중첩 블록(2단계) + 90도 회전 + 0번 레이어 상속 + 바깥 INSERT 핸들 group
    inner = doc.blocks.new("INNER_BLK")
    inner.add_text("NESTED_TXT", dxfattribs={"height": 10, "layer": "0"}).set_placement(
        (10, 0), align=TextEntityAlignment.MIDDLE_CENTER
    )
    outer = doc.blocks.new("OUTER_BLK")
    outer.add_blockref("INNER_BLK", (20, 0), dxfattribs={"layer": "0"})
    outer_ins = msp.add_blockref("OUTER_BLK", (1000, 500), dxfattribs={"rotation": 90, "layer": "EQ_LAYER"})

    # 5. ATTRIB(보이는 속성 + 내장 MTEXT + 숨김 속성)
    tag_blk = doc.blocks.new("TAG_BLK")
    tag_blk.add_attdef("M1", (0, 0))
    tag_blk.add_attdef("M2", (0, 0))
    tag_blk.add_attdef("HID", (0, 0))
    tag_ins = msp.add_blockref("TAG_BLK", (400, 400), dxfattribs={"layer": "EQ_LAYER"})
    tag_ins.add_attrib("M1", "R/L : Ø9.52", (400, 400), dxfattribs={"height": 10, "layer": "0"})
    att_emb = tag_ins.add_attrib("M2", "", (400, 430), dxfattribs={"height": 10, "layer": "0"})
    emb = msp.add_mtext("6,200 kcal/h", dxfattribs={"char_height": 10, "insert": (400, 430)})
    att_emb.embed_mtext(emb)
    msp.delete_entity(emb)
    hid = tag_ins.add_attrib("HID", "SECRET_CODE", (400, 460), dxfattribs={"height": 10, "layer": "0"})
    hid.is_invisible = True

    # 6. ACAD_TABLE 익명 블록
    tbl_blk = doc.blocks.new("*T1")
    tbl_blk.add_text("TABLE_CELL", dxfattribs={"height": 10, "layer": "EQ_LAYER"}).set_placement(
        (15, 25), align=TextEntityAlignment.MIDDLE_CENTER
    )
    tbl = AcadTableBlockContent.new(
        handle=None,
        dxfattribs={"layer": "EQ_LAYER", "geometry": "*T1", "insert": (2000, 3000, 0)},
        doc=doc,
    )
    doc.entitydb.add(tbl)
    msp.entity_space.add(tbl)

    found = labels(doc, {"EQ_LAYER": "UNIT_LABEL"})
    by_text = {lb.text: lb for lb in found}

    assert "SECRET_CODE" not in by_text

    # 모델 공간 TEXT
    lb_model = by_text["AM072BN4DBH1"]
    assert lb_model.kind == "MODEL"
    assert lb_model.model == "AM072BN4DBH1"
    assert lb_model.group == ""
    assert lb_model.role == "UNIT_LABEL"
    assert math.isclose(lb_model.x, 100.0, abs_tol=1e-3)
    assert math.isclose(lb_model.y, 200.0, abs_tol=1e-3)

    # 서식 제거된 MTEXT
    lb_cap = by_text["7.2kW"]
    assert lb_cap.kind == "CAPACITY"
    assert lb_cap.capacity_kw == 7.2

    # OCS 변환 확인
    lb_ocs = by_text["OCS_TEXT"]
    assert math.isclose(lb_ocs.x, -50.0, abs_tol=1e-3)
    assert math.isclose(lb_ocs.y, 20.0, abs_tol=1e-3)

    # 중첩 블록 변환 확인: (10+20, 0)를 90도 회전 -> (0, 30), (1000, 500) 이동 -> (1000, 530)
    lb_nest = by_text["NESTED_TXT"]
    assert lb_nest.group == outer_ins.dxf.handle
    assert lb_nest.layer == "EQ_LAYER"
    assert lb_nest.role == "UNIT_LABEL"
    assert math.isclose(lb_nest.x, 1000.0, abs_tol=1e-3)
    assert math.isclose(lb_nest.y, 530.0, abs_tol=1e-3)

    # ATTRIB + 내장 MTEXT 확인
    lb_dia = by_text["R/L : Ø9.52"]
    assert lb_dia.kind == "DIAMETER"
    assert lb_dia.liquid_mm == 9.52
    assert lb_dia.gas_mm is None
    assert lb_dia.layer == "EQ_LAYER"

    lb_kcal = by_text["6,200 kcal/h"]
    assert lb_kcal.kind == "CAPACITY"
    assert lb_kcal.capacity_kw == 7.21

    # ACAD_TABLE 좌표 확인: (2000+15, 3000+25)
    lb_tbl = by_text["TABLE_CELL"]
    assert lb_tbl.group == tbl.dxf.handle
    assert math.isclose(lb_tbl.x, 2015.0, abs_tol=1e-3)
    assert math.isclose(lb_tbl.y, 3025.0, abs_tol=1e-3)


def test_labels_excludes_demolition_and_skips_pure_arch_background_blocks():
    doc = ezdxf.new("R2018")
    for lay in ("DEMO", "ARCH", "EQ"):
        doc.layers.add(lay)
    msp = doc.modelspace()

    # 철거 레이어 글자와 철거 레이어 블록
    msp.add_text("DEMO_TEXT", dxfattribs={"layer": "DEMO", "height": 10})
    demo_blk = doc.blocks.new("DEMO_BLK")
    demo_blk.add_text("INSIDE_DEMO", dxfattribs={"layer": "EQ", "height": 10})
    msp.add_blockref("DEMO_BLK", (0, 0), dxfattribs={"layer": "DEMO"})

    # 순수 건축 배경 블록(건너뜀)
    arch_only = doc.blocks.new("ARCH_ONLY")
    arch_only.add_text("WALL_NOTE", dxfattribs={"layer": "0", "height": 10})
    arch_only.add_text("DOOR_NOTE", dxfattribs={"layer": "ARCH", "height": 10})
    msp.add_blockref("ARCH_ONLY", (0, 0), dxfattribs={"layer": "ARCH"})

    # 건축 레이어에 놓였으나 내부에 설비 레이어 글자가 있는 층 블록(읽음)
    mixed = doc.blocks.new("MIXED_FLOOR")
    mixed.add_text("ROOM_BG", dxfattribs={"layer": "ARCH", "height": 10})
    mixed.add_text("UP4411H", dxfattribs={"layer": "EQ", "height": 10})
    msp.add_blockref("MIXED_FLOOR", (100, 100), dxfattribs={"layer": "ARCH"})

    roles = {"DEMO": "DEMOLITION", "ARCH": "ARCH_BACKGROUND", "EQ": "UNIT_LABEL"}
    found = labels(doc, roles)
    texts = {lb.text for lb in found}

    assert "DEMO_TEXT" not in texts
    assert "INSIDE_DEMO" not in texts
    assert "WALL_NOTE" not in texts
    assert "DOOR_NOTE" not in texts
    assert "UP4411H" in texts


def test_labels_ignores_damaged_entities_and_missing_blocks():
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    bad = msp.add_text("BAD_HEIGHT", dxfattribs={"height": 10.0})
    bad.dxf.unprotected_set("height", float("nan"))
    msp.add_text("VALID_TEXT", dxfattribs={"height": 10.0})
    msp.add_blockref("NON_EXISTENT_BLOCK", (0, 0))

    found = labels(doc, {})
    assert [lb.text for lb in found] == ["VALID_TEXT"]


@pytest.mark.parametrize(
    "text, expected_liq, expected_gas",
    [
        ("Ø19.1X1.0T", None, None),
        ("R/L : Ø9.52", 9.52, None),
        ("R/G 44.5", None, 44.5),
        ("ø15.88/ø9.52", 9.52, 15.88),
        ("%%c12.7", None, None),
        ("액관 Ø12.7 / 가스관 Ø25.4", 12.7, 25.4),
        ("L:ø9.52X0.8T G:ø19.05X1.0T", 9.52, 19.05),
    ],
)
def test_diameter_classification_and_wall_thickness_filtering(text, expected_liq, expected_gas):
    doc = ezdxf.new("R2018")
    doc.modelspace().add_text(text, dxfattribs={"height": 10})
    found = labels(doc, {})
    assert len(found) == 1
    lb = found[0]
    assert lb.kind == "DIAMETER"
    assert lb.liquid_mm == expected_liq
    assert lb.gas_mm == expected_gas


@pytest.mark.parametrize(
    "text, expected_kw",
    [
        ("7.2kW", 7.2),
        ("냉방: 14.5 kW", 14.5),
        ("7.2/8.1 kW", 7.2),
        ("6,200 kcal/h", 7.21),
        ("12,470 kcal/hr", 14.5),
    ],
)
def test_capacity_classification(text, expected_kw):
    doc = ezdxf.new("R2018")
    doc.modelspace().add_text(text, dxfattribs={"height": 10})
    found = labels(doc, {})
    assert len(found) == 1
    assert found[0].kind == "CAPACITY"
    assert found[0].capacity_kw == expected_kw


@pytest.mark.parametrize("text", ["UP4411H", "AM072BN4DBH1", "RPUW082X9V", "XQ7200K"])
def test_model_classification_general_shape(text):
    doc = ezdxf.new("R2018")
    doc.modelspace().add_text(text, dxfattribs={"height": 10})
    found = labels(doc, {})
    assert found[0].kind == "MODEL"
    assert found[0].model == text


@pytest.mark.parametrize(
    "text",
    [
        "M-101",
        "A-01",
        "840x204x840",
        "201A",
        "B101",
        "X1",
        "A2",
        "R410A",
        "R-32",
        "VP25",
        "220V",
        "380V 3Ph 60Hz",
        "소비전력 2.4kW",
    ],
)
def test_non_model_and_non_diameter_noise_classified_as_other(text):
    doc = ezdxf.new("R2018")
    doc.modelspace().add_text(text, dxfattribs={"height": 10})
    found = labels(doc, {})
    assert found[0].kind == "OTHER"


def test_short_unusual_model_confirmed_by_schedule():
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    xs = [0, 300, 600, 900]
    _add_row(msp, xs, 300, ["기호", "모델명", "냉방능력(kW)", "수량"])
    _add_row(msp, xs, 240, ["U-1", "Z-900", "7.2", "2"])
    _add_row(msp, xs, 180, ["U-2", "Z-950", "10.0", "1"])
    # 평면도 위의 같은 짧은 모델명
    msp.add_text("Z-900", dxfattribs={"height": 20}).set_placement((3000, 3000))

    found = labels(doc, {})
    plan_label = next(lb for lb in found if lb.x > 2500)
    assert plan_label.kind == "MODEL"
    assert plan_label.model == "Z-900"


def test_heating_excludes_low_temperature_capacity_and_consumption():
    doc = ezdxf.new()
    msp = doc.modelspace()
    xs = list(range(0, 3000, 300))
    msp.add_text("실외기 장비일람표", height=30).set_placement((0, 700))
    _add_row(msp, xs, 600, ["기호", "형식", "수량", "냉방능력", "난방능력", "한랭지 능력", "소비 전력", "전원", "냉매"])
    _add_row(msp, xs, 555, ["", "", "(대)", "(kW)", "(kW)", "난방", "난방", "", ""])
    _add_row(msp, xs, 515, ["", "", "", "", "", "(kW)", "(kW)", "", ""])
    _add_row(msp, xs, 450, ["OC-1", "EHP", "1", "33.5", "37.5", "28.0", "7.8", "3, 4, 380, 60", "R410A"])
    row, = equipment_schedule(labels(doc, {}))
    assert (row.cooling_kw, row.heating_kw, row.power_supply, row.refrigerant) == (33.5, 37.5, "3/4/380/60", "R410A")
    assert not row.ambiguous


def test_schedule_multiline_headers_separate_units_and_cool_heat_cells():
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    xs = [0, 300, 700, 1050, 1350]

    # 실내기 표: 두 줄 머리글, 단위 줄 분리, 냉방/난방 슬래시 셀, 빠진 칸, 합계 줄
    msp.add_text("■ 실내기 장비일람표", dxfattribs={"height": 30}).set_placement((0, 700))
    _add_row(msp, xs, 600, ["기호", "형식", "모델", "냉방/난방", "수량"])
    _add_row(msp, xs, 555, ["", "", "", "(kW)", "(대)"])
    _add_row(msp, xs, 490, ["IC-1", "천장형 4Way", "XQ0720A", "7.2/8.1", "4"])
    _add_row(msp, xs, 430, ["IC-2", "벽걸이형", "", "3.2/3.6", "2"])
    _add_row(msp, xs, 370, ["합계", "", "", "", "6"])

    # 실외기 표: kcal/h 단위 환산 및 난방/냉방 순서 처리
    msp.add_text("■ 실외기 장비일람표", dxfattribs={"height": 30}).set_placement((0, 180))
    _add_row(msp, xs, 90, ["기호", "형식", "모델", "난방/냉방", "수량"])
    _add_row(msp, xs, 45, ["", "", "", "(kcal/h)", "(EA)"])
    _add_row(msp, xs, -20, ["OC-1", "히트펌프", "XQ2330P", "22,360/20,038", "1"])

    rows = equipment_schedule(labels(doc, {}))
    assert rows == [
        ScheduleRow("INDOOR_UNIT", "IC-1", "XQ0720A", "천장형 4Way", 7.2, 4),
        ScheduleRow("INDOOR_UNIT", "IC-2", None, "벽걸이형", 3.2, 2),
        ScheduleRow("OUTDOOR_UNIT", "OC-1", "XQ2330P", "히트펌프", 23.3, 1),
    ]


def test_schedule_and_model_match_with_completely_invented_names():
    # 개발 도면에 없는 머리글, 형식 이름, 모델명으로 만든 합성 도면
    doc1 = ezdxf.new("R2018")
    msp1 = doc1.modelspace()
    xs = [0, 320, 720, 1020, 1280]
    _add_row(msp1, xs, 300, ["부호", "종별", "품번", "개수", "성능(kW)"])
    _add_row(msp1, xs, 230, ["Z-01", "신규 천장유닛 알파", "XQ7200K", "3", "7.2"])
    _add_row(msp1, xs, 170, ["Z-02", "신규 공조기 베타", "XQ1000M", "5", "10.0"])

    # 머리글에 단위가 없고 셀 안에 단위가 적힌 변형
    doc2 = ezdxf.new("R2018")
    msp2 = doc2.modelspace()
    _add_row(msp2, xs, 300, ["항목A", "항목B", "항목C", "항목D", "정격용량"])
    _add_row(msp2, xs, 230, ["Z-01", "신규 천장유닛 알파", "XQ7200K", "3대", "7.2kW"])
    _add_row(msp2, xs, 170, ["Z-02", "신규 공조기 베타", "XQ1000M", "5대", "10.0kW"])

    rows1 = equipment_schedule(labels(doc1, {}))
    rows2 = equipment_schedule(labels(doc2, {}))

    expected = [
        ScheduleRow(None, "Z-01", "XQ7200K", "신규 천장유닛 알파", 7.2, 3),
        ScheduleRow(None, "Z-02", "XQ1000M", "신규 공조기 베타", 10.0, 5),
    ]
    assert rows1 == expected
    assert rows2 == expected

    # 지어낸 형식 이름이어도 용량 기준으로 형식별 TYPE_UNKNOWN 후보를 제시한다
    matched = for_unit("INDOOR_UNIT", "XQ7200K", rows1)
    assert matched["capacityKw"] == 7.2
    assert matched["typeText"] == "신규 천장유닛 알파"
    assert matched["candidates"] == []
    matched = for_unit("INDOOR_UNIT", None, [], plan_row=ScheduleRow("INDOOR_UNIT", None, None, "신규 천장유닛 알파", 7.2, 3))
    assert len(matched["candidates"]) >= 5
    assert all(c["reason"] == "TYPE_UNKNOWN" for c in matched["candidates"])
    assert all(7.2 * 0.99 <= c["coolingKw"] <= 7.2 * 1.25 for c in matched["candidates"])


def test_equipment_schedule_accepts_direct_label_objects():
    # Label 목록을 직접 만들어 넣어도 일람표를 읽는다
    xs = [0.0, 260.0, 560.0, 820.0]
    direct = [
        Label("1", "", "0", None, xs[0], 100.0, 20.0, "부호", "OTHER"),
        Label("2", "", "0", None, xs[1], 100.0, 20.0, "품번", "OTHER"),
        Label("3", "", "0", None, xs[2], 100.0, 20.0, "성능(kW)", "OTHER"),
        Label("4", "", "0", None, xs[3], 100.0, 20.0, "개수", "OTHER"),
        Label("5", "", "0", None, xs[0], 40.0, 20.0, "U-1", "OTHER"),
        Label("6", "", "0", None, xs[1], 40.0, 20.0, "XQ0830R", "MODEL", model="XQ0830R"),
        Label("7", "", "0", None, xs[2], 40.0, 20.0, "8.3", "OTHER"),
        Label("8", "", "0", None, xs[3], 40.0, 20.0, "2", "OTHER"),
    ]
    rows = equipment_schedule(direct)
    assert rows == [ScheduleRow(None, "U-1", "XQ0830R", None, 8.3, 2)]


def test_capacity_and_quantity_never_share_cell_and_super_header_does_not_leak():
    # 통합 상위 머리글 왼쪽에 수량 열이 있고 첫 열이 숫자 코드여도 용량과 수량이 섞이지 않는다
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    xs = [0, 200, 400, 600]
    _add_row(msp, [xs[3]], 360, ["냉방"])
    _add_row(msp, [xs[0], xs[1], xs[2], xs[3]], 310, ["장비번호", "종별", "수량", "정격"])
    _add_row(msp, [xs[2], xs[3]], 265, ["(대)", "(W)"])
    _add_row(msp, [xs[0], xs[2], xs[3]], 200, ["56", "1", "56,000"])
    _add_row(msp, [xs[0], xs[2], xs[3]], 120, ["71", "3", "71,000"])
    # 두 행 가운데에 놓인 병합 종별
    _add_row(msp, [xs[1]], 160, ["신규 복합유닛"])

    rows = equipment_schedule(labels(doc, {}))
    assert rows == [
        ScheduleRow(None, "56", None, "신규 복합유닛", 56.0, 1),
        ScheduleRow(None, "71", None, "신규 복합유닛", 71.0, 3),
    ]

    # 수량 열이 아예 없고 용량 열만 정수 kW일 때 같은 숫자를 수량으로 재사용하지 않는다
    doc_no_qty = ezdxf.new("R2018")
    msp2 = doc_no_qty.modelspace()
    xs2 = [0, 220, 460, 700]
    _add_row(msp2, xs2, 300, ["부호", "종별", "품번", "성능(kW)"])
    _add_row(msp2, xs2, 230, ["A-1", "신규 유닛", "XQ5600A", "56"])
    _add_row(msp2, xs2, 170, ["A-2", "신규 유닛", "XQ7100A", "71"])
    rows_no_qty = equipment_schedule(labels(doc_no_qty, {}))
    assert rows_no_qty == [
        ScheduleRow(None, "A-1", "XQ5600A", "신규 유닛", 56.0, None),
        ScheduleRow(None, "A-2", "XQ7100A", "신규 유닛", 71.0, None),
    ]


def test_vertical_merged_type_column_requires_centered_evidence():
    # 1. 5행 전체 세로 중앙에 놓인 병합 종별(위 2행과 아래 2행이 대칭으로 비어 있음)
    doc_odd = ezdxf.new("R2018")
    msp = doc_odd.modelspace()
    xs = [0, 200, 400, 600]
    _add_row(msp, xs, 500, ["부호", "종별", "개수", "성능(kW)"])
    ys = [420, 340, 260, 180, 100]
    for idx, y in enumerate(ys):
        _add_row(msp, [xs[0], xs[2], xs[3]], y, [f"Z-{idx + 1}", str(idx + 1), f"{5.0 + idx:.1f}"])
    _add_row(msp, [xs[1]], 275, ["신규 천장유닛"])
    rows_odd = equipment_schedule(labels(doc_odd, {}))
    assert [r.type_text for r in rows_odd] == ["신규 천장유닛"] * 5

    # 2. 2행 표에서 첫 행 기준선에 놓인 값은 아래 빈 행으로 내려 채우지 않는다
    doc_top = ezdxf.new("R2018")
    msp2 = doc_top.modelspace()
    _add_row(msp2, xs, 400, ["부호", "종별", "개수", "성능(kW)"])
    _add_row(msp2, xs, 320, ["Z-1", "신규 알파", "1", "5.2"])
    _add_row(msp2, [xs[0], xs[2], xs[3]], 240, ["Z-2", "2", "6.0"])
    rows_top = equipment_schedule(labels(doc_top, {}))
    assert [r.type_text for r in rows_top] == ["신규 알파", None]

    # 3. 4행 표에서 기준선에 맞춘 값 사이의 빈 행은 근거가 없으므로 None으로 둔다
    doc_sparse = ezdxf.new("R2018")
    msp3 = doc_sparse.modelspace()
    _add_row(msp3, xs, 500, ["부호", "종별", "개수", "성능(kW)"])
    _add_row(msp3, xs, 420, ["Z-1", "신규 알파", "1", "5.2"])
    _add_row(msp3, [xs[0], xs[2], xs[3]], 340, ["Z-2", "2", "6.0"])
    _add_row(msp3, xs, 260, ["Z-3", "신규 베타", "3", "7.2"])
    _add_row(msp3, [xs[0], xs[2], xs[3]], 180, ["Z-4", "4", "8.3"])
    rows_sparse = equipment_schedule(labels(doc_sparse, {}))
    assert [r.type_text for r in rows_sparse] == ["신규 알파", None, "신규 베타", None]

    # 4. 혼합 표에서 첫 행은 단독이고 2~3행은 두 행 사이에 정확히 놓인 병합 칸인 경우
    doc_mix = ezdxf.new("R2018")
    msp4 = doc_mix.modelspace()
    _add_row(msp4, xs, 500, ["부호", "종별", "개수", "성능(kW)"])
    _add_row(msp4, xs, 420, ["Z-1", "신규 알파", "1", "5.2"])
    _add_row(msp4, [xs[0], xs[2], xs[3]], 340, ["Z-2", "2", "6.0"])
    _add_row(msp4, [xs[0], xs[2], xs[3]], 260, ["Z-3", "3", "7.2"])
    _add_row(msp4, [xs[1]], 300, ["신규 베타"])
    rows_mix = equipment_schedule(labels(doc_mix, {}))
    assert [r.type_text for r in rows_mix] == ["신규 알파", "신규 베타", "신규 베타"]


def test_right_remarks_notes_two_line_left_mark_and_split_summary_row():
    # 오른쪽 비고 칸의 별표 메모, 왼쪽 2줄 부호, 가로로 갈라진 합계 줄이 있어도 본문을 정확히 읽는다
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    xs = [0, 180, 340, 480, 620, 1300, 1460, 1620, 1950]
    _add_row(msp, [xs[0], xs[1], xs[2], xs[3], xs[4], xs[8]], 500, ["부호", "종별", "개수", "성능", "기타", "메모"])
    _add_row(msp, [xs[2], xs[3]], 460, ["(EA)", "(kW)"])
    # 첫 행 위쪽 오른쪽 메모 칸의 별표 주석
    _add_row(msp, [xs[8]], 435, ["* 참고 사양 A"])

    # 1행 (부호는 2줄 셀로 행 중심 위아래에 배치)
    _add_row(msp, [xs[0]], 402, ["U-1"])
    _add_row(msp, [xs[0]], 370, ["A"])
    _add_row(msp, [xs[1], xs[2], xs[3], xs[4], xs[5], xs[6], xs[7]], 386, ["신규 유닛", "2", "7.2", "220V", "10.0", "20.0", "30.0"])
    # 1행과 2행 사이 오른쪽 메모 칸의 별표 주석
    _add_row(msp, [xs[8]], 345, ["* 참고 사양 B"])

    # 2행
    _add_row(msp, [xs[0]], 322, ["U-2"])
    _add_row(msp, [xs[0]], 290, ["B"])
    _add_row(msp, [xs[1], xs[2], xs[3], xs[4], xs[5], xs[6], xs[7]], 306, ["신규 유닛", "4", "10.0", "220V", "12.0", "24.0", "36.0"])

    # 가로 빈틈으로 둘로 갈라진 합계 줄(오른쪽 숫자 3개가 따로 떨어짐)
    _add_row(msp, [xs[0], xs[2], xs[5], xs[6], xs[7]], 226, ["합 계", "6", "22.0", "44.0", "66.0"])

    rows = equipment_schedule(labels(doc, {}))
    assert rows == [
        ScheduleRow(None, "U-1 A", None, "신규 유닛", 7.2, 2),
        ScheduleRow(None, "U-2 B", None, "신규 유닛", 10.0, 4),
    ]


@pytest.mark.parametrize("head, cell, expected", [
    ("POWER INPUT (kW)", "2.2", None),           # 소비전력이다
    ("정체 모를 값(kW)", "2.2", None),            # 단위만으로는 냉방 용량인지 모른다
    ("냉방능력(RT)", "3", None),
    ("냉방능력[USRT]", "3", None),
    ("냉방능력(MYUNIT)", "3", None),             # 처음 보는 단위
    ("냉방능력", "7.2", 7.2),                    # 단위를 생략하면 kW로 본다
    ("COOLING CAPACITY[kW]", "7.2", 7.2),
    ("난방/냉방(kW)", "8.0/7.2", 7.2),
    ("난방/냉방(kW)", "8.0/7.2 kW", 7.2),
    ("난방/냉방", "6,880/6,192 kcal/h", 7.2),
    ("HEATING/COOLING(kW)", "8.0/7.2 kW", 7.2),
    ("냉방/난방(kW)", "7.2/8.0 kW", 7.2),
    ("HEAT PUMP COOLING/HEATING (kW)", "7.2/8.1", 7.2),
    ("난방능력(kW)", "8.0", None),
    ("CAPACITY RATIO (%)", "75", None),
    ("용량비(%)", "75", None),
    ("냉방 용량비", "75", None),
    ("성능계수", "3.2", None),
    ("냉방 COP", "3.2", None),
    ("냉방면적(㎡)", "56", None),
    ("전기용량(kW)", "2.2", None),
    ("냉방 소비전력(kW)", "2.2", None),
    ("전기히트펌프 냉방능력(kW)", "7.2", 7.2),
    ("FAN COIL UNIT COOLING CAPACITY (kW)", "7.2", 7.2),
    ("COOLING FAN (kW)", "0.75", None),
    ("냉방 전기용량(kW)", "2.2", None),
    ("REFRIGERATION CAPACITY (kW)", "7.2", 7.2),
    ("냉방능력(kW) (실외온도 35℃)", "7.2", 7.2),
    ("냉방능력(㎾)", "7.2", 7.2),
    ("냉방능력", "7.2㎾", 7.2),
])
def test_capacity_needs_cooling_header_and_known_unit(head, cell, expected):
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1120, 1600]
    doc.modelspace().add_text("실내기 장비일람표", dxfattribs={"height": 30}).set_placement((500, 400), align=TextEntityAlignment.MIDDLE_CENTER)
    _add_row(doc.modelspace(), xs, 300, ["부호", "종별", "품번", "수량", head])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "신규 유닛", "XQ7200K", "3", cell])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "신규 유닛", "XQ7200M", "5", cell])
    # 용량을 읽지 않아도 모델과 수량은 남긴다
    assert [(r.model, r.cooling_kw, r.quantity) for r in equipment_schedule(labels(doc, {}))] == [("XQ7200K", expected, 3), ("XQ7200M", expected, 5)]


@pytest.mark.parametrize("qty", ["[EA]", "(EA)", "EA", "[대]"])
def test_table_with_unknown_capacity_unit_keeps_models_without_title(qty):
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1120]
    _add_row(doc.modelspace(), xs, 300, ["부호", "품번", qty, "냉방능력(RT)"])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "XQ7200K", "3", "3"])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "XQ1000M", "5", "4"])
    assert [(r.model, r.cooling_kw, r.quantity) for r in equipment_schedule(labels(doc, {}))] == [("XQ7200K", None, 3), ("XQ1000M", None, 5)]


def test_heating_column_under_shared_title_is_not_cooling():
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    xs = [0, 300, 600, 800]
    _add_row(msp, [700], 360, ["냉난방능력(kW)"])
    _add_row(msp, xs, 300, ["부호", "품번", "난방", "냉방"])
    _add_row(msp, xs, 230, ["Z-01", "XQ7200K", "8.0", "7.2"])
    _add_row(msp, xs, 170, ["Z-02", "XQ1000M", "11.2", "10.0"])
    assert [r.cooling_kw for r in equipment_schedule(labels(doc, {}))] == [7.2, 10.0]


def test_floor_column_is_not_quantity():
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1120]
    _add_row(doc.modelspace(), xs, 300, ["부호", "품번", "성능(kW)", "층"])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "XQ7200K", "7.2", "3"])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "XQ1000M", "10.0", "4"])
    assert [(r.cooling_kw, r.quantity) for r in equipment_schedule(labels(doc, {}))] == [(7.2, None), (10.0, None)]


def test_type_on_the_middle_row_stays_on_that_row():
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    xs = [0, 200, 400, 600, 900]
    _add_row(msp, xs, 500, ["부호", "종별", "개수", "성능(kW)", "품번"])
    for y, name in ((420, ""), (340, "4WAY 카세트"), (260, "")):
        _add_row(msp, xs, y, [f"Z-{y}", name, "1", "5.2", f"XQ{y}K"])
    assert [r.type_text for r in equipment_schedule(labels(doc, {}))] == [None, "4WAY 카세트", None]


@pytest.mark.parametrize("unit", ["[W]", "(W)"])
def test_unit_on_its_own_header_line(unit):
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1120]
    _add_row(doc.modelspace(), xs, 300, ["부호", "품번", "수량", "냉방능력"])
    _add_row(doc.modelspace(), [1120], 260, [unit])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "XQ7200K", "3", "500"])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "XQ1000M", "5", "7200"])
    assert [r.cooling_kw for r in equipment_schedule(labels(doc, {}))] == [0.5, 7.2]


def test_cooling_fan_column_is_not_capacity():
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1300, 1900]
    _add_row(doc.modelspace(), xs, 300, ["부호", "품번", "수량", "COOLING FAN (kW)", "COOLING CAPACITY (kW)"])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "XQ7200K", "3", "0.75", "7.2"])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "XQ1000M", "5", "1.1", "10.0"])
    assert [r.cooling_kw for r in equipment_schedule(labels(doc, {}))] == [7.2, 10.0]


def test_accessory_table_is_not_equipment():
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720]
    _add_row(doc.modelspace(), [360], 400, ["실내기 유선리모컨 일람표"])
    _add_row(doc.modelspace(), xs, 300, ["부호", "모델명", "수량"])
    _add_row(doc.modelspace(), xs, 230, ["R-1", "RC1000A", "3"])
    _add_row(doc.modelspace(), xs, 170, ["R-2", "RC2000A", "5"])
    assert equipment_schedule(labels(doc, {})) == []


def test_empty_cooling_cell_does_not_take_heating_value():
    # 통합 제목이 난방 열 바로 위에 있어도 난방 열이다
    doc = ezdxf.new("R2018")
    xs = [0, 300, 600, 800, 1000]
    _add_row(doc.modelspace(), [800], 360, ["냉난방능력"])
    _add_row(doc.modelspace(), xs, 320, ["품번", "수량", "냉방", "난방", "한랭지난방"])
    _add_row(doc.modelspace(), xs[2:], 280, ["(kW)"] * 3)
    _add_row(doc.modelspace(), xs, 210, ["XQ7200K", "1", "7.2", "8.0", "7.5"])
    _add_row(doc.modelspace(), xs, 150, ["XQ1000M", "1", "", "11.2", "10.5"])
    assert [(r.model, r.cooling_kw) for r in equipment_schedule(labels(doc, {}))] == [("XQ7200K", 7.2), ("XQ1000M", None)]


def test_repeated_cooling_heating_header_keeps_cooling_first():
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1120]
    _add_row(doc.modelspace(), [1120], 340, ["냉방/난방능력"])
    _add_row(doc.modelspace(), xs, 300, ["부호", "품번", "수량", "냉방/난방(kW)"])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "XQ7200K", "3", "7.2/8.1"])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "XQ1000M", "5", "10.0/11.2"])
    assert [r.cooling_kw for r in equipment_schedule(labels(doc, {}))] == [7.2, 10.0]


@pytest.mark.parametrize("sensible_first", [False, True])
def test_total_heat_column_is_capacity_and_sensible_heat_is_not(sensible_first):
    doc = ezdxf.new("R2018")
    xs = [0, 320, 720, 1120, 1280]
    pairs = [("전열", "현열"), ("7.2", "5.5"), ("10.0", "7.9")]
    head, a, b = [p[::-1] if sensible_first else p for p in pairs]
    _add_row(doc.modelspace(), [1200], 360, ["냉방능력(kW)"])
    _add_row(doc.modelspace(), xs, 300, ["부호", "품번", "수량", *head])
    _add_row(doc.modelspace(), xs, 230, ["Z-01", "XQ7200K", "3", *a])
    _add_row(doc.modelspace(), xs, 170, ["Z-02", "XQ1000M", "5", *b])
    assert [r.cooling_kw for r in equipment_schedule(labels(doc, {}))] == [7.2, 10.0]
