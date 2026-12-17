"""LG 모델 후보 추천(S9)과 카탈로그 규격 시험."""
import json
import logging

import pytest

from worker import model_match
from worker.cad_text import ScheduleRow
from worker.model_match import CATALOG_PATH, candidates, for_unit


def test_catalog_schema_and_model_counts():
    raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    models = raw["models"]
    outdoors = [m for m in models if m["kind"] == "OUTDOOR_UNIT"]
    indoors = [m for m in models if m["kind"] == "INDOOR_UNIT"]

    assert len(outdoors) == 724
    assert len(indoors) == 231
    assert len(models) == 955
    assert sum(m["suggest"] for m in models) == 330
    assert all(m["suggest"] == (m["shdVerified"] or bool(m.get("shdDraft"))) for m in models)

    required = {"model", "kind", "name", "typeCode", "typeName", "coolingKw", "suggest", "shdVerified"}
    for item in models:
        assert required.issubset(item.keys())
        assert isinstance(item["suggest"], bool) and isinstance(item["shdVerified"], bool)
        assert isinstance(item["model"], str) and item["model"]
        assert isinstance(item["coolingKw"], (int, float)) and item["coolingKw"] > 0
    for item in outdoors:
        assert "hp" in item and isinstance(item["hp"], (int, float)) and item["hp"] > 0


def _small_catalog(monkeypatch):
    """suggest가 거짓인 항목이 섞인 작은 카탈로그를 쓴다. suggest 값이 없는 항목(IDU-N)은 참으로 본다."""
    def odu(model, suggest):
        return {"model": model, "kind": "OUTDOOR_UNIT", "name": "o", "typeCode": 1, "typeName": "t", "coolingKw": 23.3,
                "hp": 8, "series": "SUPER 5", "suggest": suggest}

    def idu(model, code, type_name, **extra):
        return {"model": model, "kind": "INDOOR_UNIT", "name": type_name, "typeCode": code, "typeName": type_name,
                "coolingKw": 7.2, **extra}

    monkeypatch.setattr(model_match, "_catalog", [odu("ODU-S", True), odu("ODU-H", False),
                                                  idu("IDU-S", 3, "벽걸이형", suggest=True),
                                                  idu("IDU-H", 9, "신형 카세트", suggest=False), idu("IDU-N", 5, "스탠드형")])
    monkeypatch.setattr(model_match, "_indoor_index", None)


def test_non_suggest_models_are_found_by_exact_name_only(monkeypatch):
    _small_catalog(monkeypatch)
    assert [c["model"] for c in candidates("OUTDOOR_UNIT", None, 23.3)] == ["ODU-S"]
    assert [c["model"] for c in candidates("OUTDOOR_UNIT", None, None, hp=8)] == ["ODU-S"]
    assert [c["reason"] for c in candidates("OUTDOOR_UNIT", None, 23.3, model="odu-h")] == ["EXACT_MODEL"]
    assert [c["reason"] for c in candidates("INDOOR_UNIT", "x", 7.2, model="IDU-H")] == ["EXACT_MODEL"]
    # 형식 이름을 그대로 적어도, 형식을 못 정해 형식별 후보를 내도 제안에서 빠진다
    assert [c["model"] for c in candidates("INDOOR_UNIT", "신형 카세트", 7.2)] == [c["model"] for c in candidates("INDOOR_UNIT", None, 7.2)]
    assert sorted(c["model"] for c in candidates("INDOOR_UNIT", None, 7.2)) == ["IDU-N", "IDU-S"]
    assert model_match.indoor_types() == ["벽걸이형", "스탠드형"]


def test_draft_models_are_candidates_only_when_specs_match():
    items = candidates("INDOOR_UNIT", "듀얼베인 4Way", 11)
    assert [m["model"] for m in items[:2]] == ["RNW110PA2S", "RNW1101A2S"]
    assert items[1]["reason"] == "SAME_CAPACITY"
    assert candidates("INDOOR_UNIT", "4Way", 11)[0]["model"] == "RNW110QT2S"
    assert candidates("INDOOR_UNIT", "1Way", 3.2)[0]["model"] == "RNW032PC2S"
    models = [c["model"] for c in candidates("OUTDOOR_UNIT", None, None, hp=12, limit=100)]
    assert "RPUW122X9L" in models and models[0] != "RPUW122X9L"


def test_schedule_keeps_supply_from_other_matching_rows():
    base = ScheduleRow("INDOOR_UNIT", None, "RNW1101A2S", "4Way", 11, 1)
    detail = ScheduleRow(base.kind, None, base.model, None, None, 1, 12.4, "3/4/380/60", "R32")
    for rows in ([base, detail], [detail, base]):
        fit = for_unit(base.kind, base.model, rows, plan_row=base)
        row = fit["row"]
        assert (row.power_supply, row.refrigerant, row.heating_kw) == ("3/4/380/60", "R32", 12.4)
        assert fit["candidates"][0]["reason"] == "EXACT_MODEL"


def test_anchor_candidates_and_4way_precedence():
    out = candidates("OUTDOOR_UNIT", None, 23.3)
    assert out and out[0]["model"] == "RPUW082X9V"
    assert out[0]["reason"] == "SAME_CAPACITY"
    assert out[0]["coolingKw"] == 23.3

    floor_standing = candidates("INDOOR_UNIT", "바닥상치", 7.2)
    assert floor_standing and floor_standing[0]["model"] == "RNW0720H2S"
    assert floor_standing[0]["reason"] == "SAME_CAPACITY"

    four_way = candidates("INDOOR_UNIT", "4WAY", 7.2)
    assert four_way and four_way[0]["model"] == "RNW072QT2S"
    assert four_way[0]["reason"] == "SAME_CAPACITY"

    # 그냥 4Way면 일반 4Way가 미니보다 앞이고 Mini를 명시하면 미니가 앞이다
    four_way_4kw = candidates("INDOOR_UNIT", "천장형 4-WAY", 4.0)
    assert four_way_4kw[0]["model"] == "RNW040QT2S"
    mini_4kw = candidates("INDOOR_UNIT", "4Way-Mini", 4.0)
    assert mini_4kw[0]["model"] == "RNW040PM2S"


def test_exact_model_returns_single_exact_match():
    exact = candidates("INDOOR_UNIT", "무풍 4WAY", 7.2, model="rnw-072 qt2s")
    assert len(exact) == 1
    assert exact[0]["model"] == "RNW072QT2S"
    assert exact[0]["reason"] == "EXACT_MODEL"

    exact_via_type = candidates("OUTDOOR_UNIT", "RPUW082X9V", None)
    assert len(exact_via_type) == 1
    assert exact_via_type[0]["model"] == "RPUW082X9V"
    assert exact_via_type[0]["reason"] == "EXACT_MODEL"


def test_excluded_indoor_types_never_returned():
    raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    excluded_models = {
        m["model"]
        for m in raw["models"]
        if m["kind"] == "INDOOR_UNIT" and m["typeName"] in ("EEV KIT", "시스템 보일러")
    }
    assert excluded_models

    for q_type in ("EEV KIT", "시스템 보일러", None, "미지형식"):
        for kw in (4.0, 7.2, 10.0, 14.5, 29.0):
            res = candidates("INDOOR_UNIT", q_type, kw, limit=20)
            assert not ({c["model"] for c in res} & excluded_models)

    for mcode in excluded_models:
        assert candidates("INDOOR_UNIT", None, 7.2, model=mcode) == []


def test_capacity_next_larger_and_125_percent_cutoff():
    # 같은 용량의 지열 모델은 열원 근거가 없으면 제외한다.
    out = candidates("OUTDOOR_UNIT", None, 28.0, limit=10)
    assert out[0]["model"] == "RPUW102X9V"
    assert out[0]["reason"] == "NEXT_LARGER"
    assert all(28.0 <= c["coolingKw"] <= 28.0 * 1.25 for c in out)

    # 16.0 kW 실내기는 1.25배(20.0 kW) 안에 들어오는 모델이 없어 빈 목록이다
    assert candidates("INDOOR_UNIT", "4WAY", 16.0) == []
    assert candidates("INDOOR_UNIT", "미지형식", 16.0) == []


def test_outdoor_series_scope_and_order():
    def series(text, kw=None, hp=None, model=None):
        by_model = {m["model"]: m["series"] for m in model_match._load_catalog() if m["kind"] == "OUTDOOR_UNIT"}
        return [by_model[c["model"]] for c in candidates("OUTDOOR_UNIT", text, kw, limit=99, model=model, hp=hp)]

    # 글자가 없으면 MULTI V i, SUPER 5, MULTI V S만 보고 같은 용량 안에서 시리즈 순서로 나온다
    plain = series(None, 23.3)
    assert plain[0] == "MULTI V i (프리미엄)" and set(plain) <= {"MULTI V i (프리미엄)", "SUPER 5", "MULTI V S"}
    assert plain.index("SUPER 5") > plain.index("MULTI V i (프리미엄)")
    # GHP나 가스는 GHP와 GHP HYBRID, GEO나 지열은 두 GEO 시리즈, 둘 다 있으면 합친다
    # 56 kW에는 네 시리즈 모두 모델이 있어 빈 목록으로 통과하지 못한다
    ghp, geo = {"GHP", "GHP HYBRID"}, {"SUPER IV GEO", "SUPER II GEO"}
    assert set(series("GHP 실외기", 56)) == ghp
    assert set(series("가스 히트펌프", 56)) == ghp
    assert set(series("geo 지열", 56)) == geo
    assert set(series("GHP GEO", 56)) == ghp | geo
    # 정확한 모델명은 시리즈와 상관없이 그 모델이다
    assert series("GHP", None, model="RP-W26FX9V") == ["SUPER 5"]
    # 마력만 있는 경우도 같은 규칙이다
    assert series(None, None, hp=8)[0] == "MULTI V i (프리미엄)"
    # 20마력은 두 시리즈 묶음 모두 실제 후보가 있어 빈 목록으로 통과하지 않는다. 같은 마력이 먼저다
    ghp_hp = series("GHP", None, hp=20)
    assert set(ghp_hp) == {"GHP", "GHP HYBRID"} and ghp_hp[0] == "GHP"
    geo_hp = series("지열", None, hp=20)
    assert set(geo_hp) == {"SUPER IV GEO", "SUPER II GEO"} and geo_hp[0] == "SUPER IV GEO"


def test_outdoor_hp_fallback_when_kw_missing():
    by_kwarg = candidates("OUTDOOR_UNIT", None, None, hp=10)
    assert by_kwarg and by_kwarg[0]["model"] == "RPUW102X9V"
    assert by_kwarg[0]["reason"] == "SAME_CAPACITY"

    by_text = candidates("OUTDOOR_UNIT", "멀티 실외기 8HP", None)
    assert by_text and by_text[0]["model"] == "RPUW082X9V"
    assert by_text[0]["reason"] == "SAME_CAPACITY"


@pytest.mark.parametrize("type_text", ["신규 알파 유닛", "4방향 천장카세트형", "카세트", None])
def test_unknown_or_ambiguous_indoor_type_returns_type_unknown_without_limit(type_text):
    # 형식을 하나로 못 정하면 limit을 적용하지 않고 카탈로그 실내기 형식마다 하나씩 낸다
    res = candidates("INDOOR_UNIT", type_text, 7.2, limit=2)
    assert len(res) > 2
    assert all(c["reason"] == "TYPE_UNKNOWN" for c in res)

    raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    by_model = {m["model"]: m for m in raw["models"]}
    type_codes = [by_model[c["model"]]["typeCode"] for c in res]
    assert len(type_codes) == len(set(type_codes))
    assert all(by_model[c["model"]]["typeName"] not in ("EEV KIT", "시스템 보일러") for c in res)


def test_for_unit_normalizes_model_and_detects_conflicts():
    schedule = [
        ScheduleRow("INDOOR_UNIT", "IC-1", "AM072-BN4DBH1", "무풍 4Way 카세트", 7.2, 4),
        ScheduleRow("OUTDOOR_UNIT", "OC-1", "AM080AXVHHH1", "표준형", 23.3, 1),
    ]

    # 띄어쓰기와 하이픈, 대소문자 차이를 무시하고 찾는다
    ok = for_unit("INDOOR_UNIT", "am 072bn4dbh1", schedule)
    assert ok["capacityKw"] == 7.2
    assert ok["typeText"] == "무풍 4Way 카세트"
    assert ok["candidates"] == []

    # 같은 모델의 일람표 행 값이 엇갈리면 용량과 후보를 모두 비운다
    conflict_cap = [
        ScheduleRow("INDOOR_UNIT", "IC-1", "AM072BN4DBH1", "4Way 카세트", 7.2, 2),
        ScheduleRow("INDOOR_UNIT", "IC-2", "AM072BN4DBH1", "4Way 카세트", 8.3, 1),
    ]
    assert for_unit("INDOOR_UNIT", "AM072BN4DBH1", conflict_cap) == {
        "capacityKw": None,
        "typeText": None,
        "candidates": [],
    }

    conflict_type = [
        ScheduleRow("INDOOR_UNIT", "IC-1", "AM072BN4DBH1", "4Way 카세트", 7.2, 2),
        ScheduleRow("INDOOR_UNIT", "IC-2", "AM072BN4DBH1", "바닥상치", 7.2, 1),
    ]
    assert for_unit("INDOOR_UNIT", "AM072BN4DBH1", conflict_type) == {
        "capacityKw": None,
        "typeText": None,
        "candidates": [],
    }

    # 요청한 kind와 일람표 kind가 다르면 비운다
    assert for_unit("OUTDOOR_UNIT", "AM072-BN4DBH1", schedule) == {
        "capacityKw": None,
        "typeText": None,
        "candidates": [],
    }

    # 일람표 용량과 전달된 capacity_kw가 엇갈리면 비운다
    assert for_unit("INDOOR_UNIT", "AM072BN4DBH1", schedule, capacity_kw=10.0) == {
        "capacityKw": None,
        "typeText": None,
        "candidates": [],
    }

    # 지정 모델이 있으면 대체품을 제안하지 않는다.
    fallback = for_unit("OUTDOOR_UNIT", "UNKNOWN99X", schedule, capacity_kw=23.3)
    assert fallback["capacityKw"] == 23.3
    assert fallback["typeText"] is None
    assert fallback["candidates"] == []
    assert for_unit("OUTDOOR_UNIT", None, schedule, 23.3)["candidates"][0]["model"] == "RPUW082X9V"


def test_missing_catalog_logs_warning_once_and_returns_empty(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(model_match, "CATALOG_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(model_match, "_catalog", None)
    monkeypatch.setattr(model_match, "_catalog_warned", False)
    monkeypatch.setattr(model_match, "_indoor_index", None)

    with caplog.at_level(logging.WARNING, logger="worker.model_match"):
        first = candidates("OUTDOOR_UNIT", None, 23.3)
        second = candidates("INDOOR_UNIT", "4WAY", 7.2)

    assert first == []
    assert second == []
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


@pytest.mark.parametrize("name", model_match.indoor_types())
def test_every_catalog_type_name_finds_only_its_own_models(name):
    own = {m["model"] for m in model_match._load_catalog() if m.get("typeName") == name}
    for kw in (2.2, 3.6, 5.6, 7.2, 10.0, 14.5):
        assert {c["model"] for c in candidates("INDOOR_UNIT", name, kw, limit=99)} <= own


def test_exact_model_with_different_schedule_capacity_is_held():
    def fit(kw):
        return for_unit("INDOOR_UNIT", "RNW072QT2S", [ScheduleRow("INDOOR_UNIT", None, "RNW072QT2S", None, kw, 1)])
    held = fit(14.0)
    assert held["capacityKw"] == 14 and held["row"].cooling_kw == 14
    assert not held["candidates"]
    assert fit(7.1)["candidates"][0]["reason"] == "EXACT_MODEL"
