"""신설 평면도의 장비 기호와 일람표 및 카탈로그 대조."""
import math

import pytest

from worker import cad_graph, jobs, model_match
from worker.cad_text import ScheduleRow
from worker.tests.test_plan_links import ROLES, linked


def symbol(m, x, y, hp, number="3"):
    def polygon(cx, size, count):
        points = [(cx + size * math.cos(i * math.tau / count), y + size * math.sin(i * math.tau / count))
                  for i in range(count)]
        m.add_lwpolyline(points, close=True, dxfattribs={"layer": "U"})

    polygon(x, 200, 8)
    polygon(x - 480, 120, 6)
    for text, a, b in [(hp, x, y+100), ("EHP", x, y-100), (number, x-480, y)]:
        m.add_text(text, height=75, dxfattribs={"layer": "U"}).set_placement((a, b))


def plan(monkeypatch, case=""):
    r = linked().r
    m = r.doc.modelspace()
    symbol(m, -2400, 0, "14HP" if case == "wrong_roof" else "12HP")
    symbol(m, 3000, 25000, "1.25HP" if case == "mismatch" else "2.0HP", "4" if case == "wrong_id" else "3")
    if case == "duplicate":
        symbol(m, 3000, 23000, "2HP")
    if case == "outside":
        next(e for e in m.query("TEXT") if e.dxf.text == "2.0HP").set_placement((3190, 25190))
    rows = [ScheduleRow("OUTDOOR_UNIT", "12HP EHP", None, None, 33.5, 1),
            ScheduleRow("INDOOR_UNIT", "1.2HP EHP" if case == "mismatch" else "2HP EHP",
                        None, "4WAY 카세트", 5.6, 2 if case == "qty" else 1)]
    if case == "rows":
        rows.append(rows[1])
    monkeypatch.setattr(cad_graph.cad_sheets, "select_plans", lambda *a: (r.frames, r.borders))
    monkeypatch.setattr(cad_graph, "_read_text", lambda *a: ([], rows))
    if case == "replaced":
        original = cad_graph._link_hints

        def replace(g, *args):
            g.auto_risers.clear()
            return original(g, *args)

        monkeypatch.setattr(cad_graph, "_link_hints", replace)
    result = cad_graph.build(r.doc, ROLES, {"layerRoles": ROLES, "pipingMode": "NEW_ROUTE",
                                           "unit": "MM", "floorHeightM": 4}, collect_units=True)
    jobs.fit_models({}, result, None)
    items = [i for s in result["systems"] for i in s["items"] if i["original"]["valueType"] == "EQUIPMENT"]
    assert len(items) == 2
    assert all(i["holdCode"] == "CAD_UNREADABLE" and not i["original"]["model"] for i in items)
    return [i["original"] for i in items], result


def test_schedule_capacity_is_shared_with_comparison(monkeypatch):
    (outdoor, indoor), graph = plan(monkeypatch)
    assert outdoor["capacityKw"] == 33.5 and indoor["capacityKw"] == 5.6
    assert indoor["typeText"] == "4WAY 카세트"
    assert sorted(u["capacityKw"] for u in graph["comparisonUnits"]) == [5.6, 33.5]
    assert outdoor["modelCandidates"] and indoor["modelCandidates"]


@pytest.mark.parametrize("case", ["mismatch", "wrong_id", "wrong_roof", "duplicate", "qty", "rows", "replaced", "outside"])
def test_unverified_equipment_is_not_filled(monkeypatch, case):
    (outdoor, indoor), _ = plan(monkeypatch, case)
    assert indoor["capacityKw"] is None and not indoor["modelCandidates"]
    if case in ("wrong_roof", "replaced"):
        assert outdoor["capacityKw"] is None


def test_foreign_model_does_not_trigger_substitution():
    row = ScheduleRow("INDOOR_UNIT", "I-1", "AM072BN4DBH1", "4WAY", 7.2, 1)
    assert model_match.for_unit(row.kind, row.model, [row])["candidates"] == []


def test_disagreeing_plan_and_schedule_preserve_name_but_hold_candidates():
    row = ScheduleRow("INDOOR_UNIT", "2HP EHP", "RNW060QT2S", "4WAY", 6, 1)
    other = ScheduleRow("INDOOR_UNIT", "3HP EHP", row.model, "4WAY", 8.3, 1)
    for model, rows in [("RNW072QT2S", [row]), (None, [row, other])]:
        fit = model_match.for_unit(row.kind, model, rows, plan_row=row)
        assert not fit["candidates"] and fit["capacityKw"] is None
    item = {"original": {"valueType": "EQUIPMENT", "elementKind": row.kind, "model": "RNW072QT2S"},
            "evidence": {"handle": "7"}}
    jobs.fit_models({}, {"systems": [{"items": [item]}], "planEquipment": {"7": row}, "schedule": [row]}, None)
    assert item["original"]["model"] == "RNW072QT2S"
    assert item["original"]["requirements"] == {"ambiguous": True}
    direct = ScheduleRow(row.kind, None, "RNW072QT2S", "4WAY", 7.2, 1, heating_kw=8.1)
    fit = model_match.for_unit(row.kind, direct.model, [row, direct], plan_row=row)
    assert fit["row"] == direct and fit["capacityKw"] == 7.2
    assert fit["candidates"][0]["reason"] == "EXACT_MODEL"


@pytest.mark.parametrize("direct_kw, plan_kw", [(None, 5.6), (7.2, 5.6), (7.2, 7.2)])
def test_named_unit_ignores_anonymous_plan_row(direct_kw, plan_kw):
    model = "RNW072QT2S"
    plan = ScheduleRow("INDOOR_UNIT", "2HP EHP", None, "4WAY", plan_kw, 1)
    rows = [plan]
    if direct_kw:
        rows.append(ScheduleRow(plan.kind, None, model, "4WAY", direct_kw, 1, heating_kw=8.1))
    fit = model_match.for_unit(plan.kind, model, rows, plan_row=plan)
    assert fit["capacityKw"] == direct_kw
    assert fit["row"] == (rows[1] if direct_kw else None)
    assert fit["candidates"][0]["reason"] == "EXACT_MODEL"


def test_pairing_requires_unique_complete_assignment():
    from worker.cad_equipment import _pair
    assert _pair({0: {0}, 1: {0, 1}}) == {0: 0, 1: 1}
    assert not _pair({0: {0, 1}, 1: {0, 1}})
    assert not _pair({0: {0}, 1: {0}})


@pytest.mark.parametrize("kw", [33.5, 56, 107, 135])
def test_outdoor_heating_and_source(kw):
    options = model_match.candidates("OUTDOOR_UNIT", "EHP 냉난방", kw)
    assert options
    assert all("GEO" not in m["name"] and "냉방 전용" not in m["name"] for m in options)


def test_power_heating_and_refrigerant_are_required():
    m = next(x for x in model_match._load_catalog() if x["model"] == "RPUW122X9V")
    assert (m["powerSupply"], m["heatingKw"], m["maxIndoor"]) == ("3/4/380/60", 39.2, 20)
    for supply, heat, coolant in [("1/2/220/60", 37.5, "R410A"), ("3/4/380/60", 48, "R410A"),
                                  ("3/4/380/60", 37.5, "R32")]:
        row = ScheduleRow("OUTDOOR_UNIT", "12HP EHP", None, None, 33.5, 1, heat, supply, coolant)
        assert not model_match.candidates(row.kind, None, row.cooling_kw, requirements=row)
