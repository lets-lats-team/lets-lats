"""계통 이름표의 실패 원인별로 작은 DXF에서 실제 자동 연결을 확인한다."""

from unittest.mock import patch

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment

from worker import cad_graph
from worker.cad_text import ScheduleRow


@pytest.mark.parametrize("case", [
    "quantity", "adjacent", "control", "center", "reused", "wrong", "missing", "ehp", "weak_followup",
])
def test_automatic_link_drawings(case):
    doc = ezdxf.new(units=4)
    space = doc.modelspace()
    roles = {"U": "UNIT_LABEL", "P": "REFRIGERANT_PIPE", "TEXT": "ANNOTATION", "B": "BRANCH_FITTING"}
    for symbol in ("ODU", "IDU"):
        block = doc.blocks.new(symbol)
        block.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True)
    doc.blocks.new("branch").add_point((0, 0))
    frames, borders = {}, []

    def text(value, x, y, layer="TEXT"):
        entity = space.add_text(value, height=100, dxfattribs={"layer": layer})
        if case == "center":
            entity.set_placement((x, y), align=TextEntityAlignment.MIDDLE_CENTER)
            entity.dxf.insert = (100000, 100000)
        else:
            entity.set_placement((x, y))

    def stack(identifier, kind, capacity, x, y, quantity=1):
        for value, offset in ((identifier, 170), (kind, 0), (capacity, -210)):
            text(value, x, y + offset)
        if quantity > 1:
            text(f"X{quantity}", x + 350, y - 110)

    def ehp(number, power, x, y):
        text("EHP", x, y)
        text(f"{power}HP", x, y + 170)
        text(str(number), x, y + 430)
        space.add_circle((x, y + 430), 100, dxfattribs={"layer": "TEXT"})
        text("2", x + 300, y + 430, "B")
        space.add_circle((x + 300, y + 430), 100, dxfattribs={"layer": "B"})

    def unit(kind, x, y):
        space.add_blockref(kind, (x, y), dxfattribs={"layer": "U"})

    def pipe(start, end):
        space.add_line(start, end, dxfattribs={"layer": "P"})

    for dy in (0, 6000) if case == "reused" else (0,):
        plan = (0, dy, 5000, dy + 5000)
        roof = (6000, dy, 11000, dy + 5000)
        diagram = (12000, dy, 22000 if case == "control" else 17000, dy + 5000)
        frames.update({plan: "1층", roof: "옥상"})
        borders.extend((plan, roof, diagram))
        quantity = 3 if case == "wrong" else 2 if case in ("quantity", "missing", "weak_followup") else 1
        unit("ODU", 8000, 2500 + dy)
        if case == "weak_followup":
            space.add_blockref("branch", (9000, 2500 + dy), dxfattribs={"layer": "B"})
            pipe((8200, 2500 + dy), (9000, 2500 + dy))
            pipe((9000, 2500 + dy), (9500, 2500 + dy))
            pipe((9000, 2500 + dy), (9000, 4000 + dy))
        else:
            pipe((8200, 2500 + dy), (9500, 2500 + dy))
        unit("IDU", 1200, 2500 + dy)
        if case == "weak_followup":
            pipe((1400, 2500 + dy), (4000, 2500 + dy))
            unit("IDU", 1200, 3900 + dy)
            pipe((1400, 3900 + dy), (4000, 3900 + dy))
        elif quantity == 1:
            pipe((1400, 2500 + dy), (4000, 2500 + dy))
        else:
            unit("IDU", 2800, 3900 + dy)
            space.add_blockref("branch", (2800, 2500 + dy), dxfattribs={"layer": "B"})
            pipe((1400, 2500 + dy), (2800, 2500 + dy))
            pipe((2800, 3700 + dy), (2800, 2500 + dy))
            if quantity == 2:
                pipe((2800, 2500 + dy), (4000, 2500 + dy))
            else:
                unit("IDU", 3500, 3900 + dy)
                space.add_blockref("branch", (3500, 2500 + dy), dxfattribs={"layer": "B"})
                pipe((2800, 2500 + dy), (3500, 2500 + dy))
                pipe((3500, 3700 + dy), (3500, 2500 + dy))
                pipe((3500, 2500 + dy), (4000, 2500 + dy))

        if case == "ehp":
            ehp(1, 6, 1200, 1300 + dy)
            ehp(1, 12, 8000, 1300 + dy)
            ehp(1, 6, 14000, 1300 + dy)
            ehp(1, 12, 15500, 1300 + dy)
        else:
            if case == "wrong":
                for x, number in ((1200, "1F-1"), (2800, "1F-1"), (3500, "1F-2")):
                    stack(number, "IAC", "6", x, 1300 + dy)
            else:
                stack("1F-1", "IAC", "6", 1200, 1300 + dy, quantity if case == "quantity" else 1)
                if case == "weak_followup":
                    stack("1F-1", "IAC", "6", 1200, 4600 + dy)
            capacity = "18" if quantity == 3 else "12"
            stack("1F-1", "OAC", capacity, 8000, 1300 + dy)
            stack("1F-1", "IAC", "6", 14000, 1300 + dy, quantity)
            stack("1F-1", "OAC", capacity, 15500, 1300 + dy)
            if case == "wrong":
                text("100%", 15500, 2000 + dy)
        text("배관계통도" if case == "control" else "냉난방 배관 계통도", 13000, 200 + dy)
        if case == "control":
            text("제어계통도", 18000, 200 + dy)
            stack("1F-1", "IAC", "6", 19500, 1300 + dy)
            stack("1F-1", "OAC", "12", 20500, 1300 + dy)
        if case == "adjacent":
            stack("1F-1", "IAC", "6", 19000, 1300 + dy, 5)
        if case == "weak_followup":
            unit("ODU", 10300, 2500 + dy)
            pipe((10100, 2500 + dy), (9550, 2500 + dy))
            unit("IDU", 3300, 700 + dy)
            pipe((3500, 700 + dy), (4400, 700 + dy))
            stack("1F-2", "OAC", "20", 10300, 1300 + dy)
            stack("1F-2", "IAC", "8.3", 3300, 1300 + dy)
            stack("1F-2", "OAC", "20", 15900, 3500 + dy)
            stack("1F-2", "IAC", "8.3", 14300, 3500 + dy)

    original_read = cad_graph._read_text

    def read_text(doc, roles):
        labels, rows = original_read(doc, roles)
        if case == "ehp":
            rows += [ScheduleRow("INDOOR_UNIT", "6HP EHP", None, None, None, 1),
                     ScheduleRow("OUTDOOR_UNIT", "12HP EHP", None, None, None, 1)]
        return labels, rows

    with (patch.object(cad_graph.cad_sheets, "select_plans", lambda *_: (frames, tuple(borders))),
          patch.object(cad_graph, "_read_text", read_text)):
        result = cad_graph.build(doc, roles, {"layerRoles": roles, "unit": "MM", "pipingMode": "NEW_ROUTE", "floorHeightM": 3})
        if case == "weak_followup":
            candidates = [link for row in result["systems"] for link in row["graph"].get("suggestions", [])
                          if link["candidate"].startswith("RISER-")]
            assert len(candidates) == 4
            auto = [link for row in result["systems"] for link in row["graph"].get("automaticLinks", [])]
            assert len(auto) == 1
            first = next(row for row in candidates if row["from"] == [9000, 4000])
            other = next(row for row in candidates if row["from"] != first["from"] and row["to"] != first["to"])
            approved = cad_graph.cad_connections.link_fields(first)
            manual = {k: other[k] for k in ("from", "to", "floors")}
            assert manual["from"] == [9500, 2500] and auto[0]["from"] == [9550, 2500]
            inp = {"layerRoles": roles, "unit": "MM", "pipingMode": "NEW_ROUTE", "floorHeightM": 3,
                   "topologyHints": {"links": [approved, manual]}}
            connected = cad_graph.build(doc, roles, inp)
            assert connected["stats"]["unmatchedLinkHints"] == 0
            assert connected["stats"]["trees"] == 2
            assert [row for s in connected["systems"] for row in s["graph"].get("automaticLinks", [])] == auto
            applied = [row for s in connected["systems"] for row in s["graph"].get("appliedLinks", [])]
            assert len(applied) == 2 and any(row.get("candidate") == approved["candidate"] for row in applied)
            assert not any(row.get("remainingReason") for row in applied)
            inp["topologyHints"]["links"] = [manual]
            direct = cad_graph.build(doc, roles, inp)
            assert direct["stats"]["unmatchedLinkHints"] == 0
            assert [row for s in direct["systems"] for row in s["graph"].get("automaticLinks", [])] == auto
            inp["topologyHints"]["links"] = [cad_graph.cad_connections.link_fields(other), {**manual, "to": first["to"]}]
            conflicting = cad_graph.build(doc, roles, inp)
            assert conflicting["stats"]["unmatchedLinkHints"] == 2
            assert not any(s["graph"].get("appliedLinks") for s in conflicting["systems"])
            assert [row for s in conflicting["systems"] for row in s["graph"].get("automaticLinks", [])] == auto
            inp["topologyHints"]["links"] = [approved, {**manual, "from": [9525, 2500]}]
            ambiguous = cad_graph.build(doc, roles, inp)
            assert ambiguous["stats"]["unmatchedLinkHints"] == 1
            assert len([row for s in ambiguous["systems"] for row in s["graph"].get("appliedLinks", [])]) == 1
            assert not any(s["graph"].get("automaticLinks") for s in ambiguous["systems"])
            return
    expected = 2 if case == "reused" else 1
    assert result["stats"]["trees"] == expected
    assert sum(len(row["graph"].get("automaticLinks", [])) for row in result["systems"]) == expected

    if case != "center":
        return
    auto = next(link for row in result["systems"] for link in row["graph"].get("automaticLinks", []))
    inp = {"layerRoles": roles, "unit": "MM", "pipingMode": "NEW_ROUTE", "floorHeightM": 3,
           "topologyHints": {"excludedAutoLinks": [auto["id"]]}}
    with (patch.object(cad_graph.cad_sheets, "select_plans", lambda *_: (frames, tuple(borders))),
          patch.object(cad_graph, "_read_text", read_text)):
        excluded = cad_graph.build(doc, roles, inp)
        assert excluded["stats"]["trees"] == 0
        recommendation = next(link for row in excluded["systems"] for link in row["graph"].get("suggestions", [])
                              if link["candidate"].startswith("RISER-"))
        assert recommendation["strong"] and recommendation["floors"] == -1 and recommendation["evidence"]
        assert recommendation["evidenceHandles"]
        link = {key: recommendation[key] for key in ("from", "to", "floors", "candidate")}
        inp["topologyHints"]["links"] = [dict(link, floors=0)]
        stale = cad_graph.build(doc, roles, inp)
        assert stale["stats"]["trees"] == 0 and stale["stats"]["unmatchedLinkHints"] == 1
        inp["topologyHints"]["links"] = [dict(link, fromLabel="옥상 실외기 A", toLabel="1층 실내기 1대")]
        approved = cad_graph.build(doc, roles, inp)
        assert approved["stats"]["trees"] == 1 and approved["stats"]["unmatchedLinkHints"] == 0
        applied = next(row["graph"] for row in approved["systems"] if row["graph"].get("appliedLinks"))
        assert not applied.get("automaticLinks")
        assert applied["appliedLinks"][0]["fromLabel"].startswith("옥상 실외기")
        assert applied["appliedLinks"][0]["toLabel"].startswith("1층 실내기")
        # 자동 연결 허용 상태를 되돌려도 명시적으로 고른 추천은 담당자 지정으로 유지한다.
        inp["topologyHints"]["excludedAutoLinks"] = []
        retained = cad_graph.build(doc, roles, inp)
        assert retained["stats"]["trees"] == 1 and retained["stats"]["unmatchedLinkHints"] == 0
        assert not any(row["graph"].get("automaticLinks") for row in retained["systems"])
