"""build_catalog.py 규칙 시험: 제외, ID 선택, 국내 모델 추가, 멈추는 경우(작은 입력으로 확인한다)."""
import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "build_catalog", Path(__file__).resolve().parents[1] / "scripts" / "build_catalog.py")
bc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bc)

INDOOR = {"model": "RNW072PA2S", "kind": "INDOOR_UNIT", "name": "실내기", "typeCode": 0, "typeName": "벽걸이형", "coolingKw": 7.2}
ODU = {"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT", "name": "실외기", "typeCode": 147, "typeName": "형식",
       "coolingKw": 23.3, "hp": 8, "combination": "RPUW082X9V"}
ODU2 = {**ODU, "model": "RP-W26FX9V", "typeCode": 150, "hp": 26, "combination": "A,B"}
ROWS = [{"model": "RPUW082X9V", "type": {"code": 147}, "specs": {"ID": "MODU_1391"}},
        {"model": "RPUW082X9V", "type": {"code": 99}, "specs": {"ID": "DODU_1"}},
        {"model": "RP-W26FX9V", "type": {"code": 150}, "specs": {"ID": "MODU_2154"}}]


def _dir(tmp_path, *files):
    for i, (series, models) in enumerate(files):
        (tmp_path / f"lats-1.9.14.0-models-{i}.json").write_text(
            json.dumps({"latsVersion": "1.9.14.0", "series": series, "models": models}, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_multiv_tables_supply_both_units_without_overwriting_on_bad_data(tmp_path):
    _dir(tmp_path, ("SUPER 5", [INDOOR, {**ODU, "coolingKw": 81.2}]))
    raw = tmp_path / "LATS_MultiV.json"
    out = tmp_path / "models.json"
    shared = dict(VISIBLE="1", HZ="1", REFRIGERANT="2", TYPE_RUNNING="1", DESCRIPTION="일반")
    tables = {
        "LATS_MULTIV_CODE": {"rows": [
            dict(ID_NAME="cODUType", CODE="147", REGION="9", CODE_NAME="60Hz/R410A/냉난방/SUPER 5"),
            dict(ID_NAME="cIDUModelType", CODE="37", CODE_NAME="4WAY", CODE_NAME_KOR="카세트")]},
        "LATS_MULTIV_ODU": {"rows": [
            dict(shared, MODEL=ODU["model"], TYPE_ODU="147", ID="MODU_1 ", NOMINAL_CAPACITY="81.19999999999999",
                 COMBINATION=ODU["model"], POWER_SUPPLY="3/4/380/60")]},
        "LATS_MULTIV_IDU": {"rows": [
            dict(shared, MODEL="RNW1101A2S", TYPE_IDU="37", ID="MIDU_1979", LOCATION="/1/",
                 NOMINAL_CAPACITY="11", POWER_SUPPLY="1/2/220/60", HEATING_CAPACITY="nan",
                 RATED_POWER="0.076", FLA="1.83", AIRFLOW_RATED_HIGH="30")]},
    }
    def write():
        raw.write_text(json.dumps({"tables": tables}), encoding="utf-8")

    args = [str(tmp_path), str(tmp_path), str(out), "--verified-type-codes", "147"]
    write()
    assert bc.main(args) == 0
    before = out.read_bytes()
    data = {m["model"]: m for m in json.loads(before)["models"]}
    assert data[ODU["model"]]["shdSpecs"]["powerSupply"] == "3/4/380/60"
    item = data["RNW1101A2S"]
    assert item["shdDraft"] and item["suggest"] and not item["shdVerified"] and "heatingKw" not in item
    assert item["shdSpecs"] == dict(hzType=1, powerSupply="1/2/220/60", airflow=30, ratedPowerKw=0.076, fla=1.83)
    assert bc.main([*args, "--domestic", str(raw)]) == 1
    series = next(tmp_path.glob("lats-*.json"))
    original = series.read_bytes()
    assert bc.main([*args[:2], str(series), *args[3:]]) == 1
    assert series.read_bytes() == original
    products = tmp_path / "products.json"
    products.write_text(json.dumps({"products": ROWS}), encoding="utf-8")
    mixed = tmp_path / "mixed.json"
    mixed.write_text(json.dumps({"products": ROWS, "tables": tables}), encoding="utf-8")
    assert bc.main([str(tmp_path), str(products), str(out), "--domestic", str(mixed)]) == 1
    assert out.read_bytes() == before
    row = tables["LATS_MULTIV_IDU"]["rows"][0]
    for key, bad in [("LOCATION", "/1x/"), ("FLA", "inf"), ("TYPE_IDU", "99"), ("HZ", True)]:
        old = row[key]
        row[key] = bad
        write()
        assert bc.main(args) == 1 and out.read_bytes() == before
        row[key] = old
    tables["LATS_MULTIV_CODE"]["rows"].append(tables["LATS_MULTIV_CODE"]["rows"][0])
    write()
    assert bc.main(args) == 1 and out.read_bytes() == before


def _build(tmp_path, *files, rows=ROWS, verified=(), domestic=None, report=None):
    folder = tmp_path / f"in{len(list(tmp_path.iterdir()))}"       # 한 시험에서 여러 번 부르면 폴더를 새로 쓴다
    folder.mkdir()
    return bc.build(_dir(folder, *files), {"products": rows}, set(verified),
                    None if domestic is None else {"products": domestic}, report)


def test_build_excludes_flexible_and_dash_and_picks_id_by_type_code(tmp_path):
    dash = {**INDOOR, "model": "-"}
    flex = {**ODU, "kind": "OUTDOOR_UNIT_FLEXIBLE_COMBINATION", "model": "RPUW08FLEX"}
    out = _build(tmp_path, ("SUPER 5", [INDOOR, dash, ODU2]), ("MULTI V i (프리미엄)", [INDOOR, dash, ODU]),
                 ("MULTI V i (프리미엄)", [flex]), verified=(150,))
    assert [m["model"] for m in out["models"]] == ["RNW072PA2S", "RPUW082X9V", "RP-W26FX9V"]
    assert "series" not in out["models"][0]
    odu, odu2 = out["models"][1:]
    assert (odu["shdUnitId"], odu["shdVerified"], odu["series"]) == ("MODU_1391", False, "MULTI V i (프리미엄)")
    assert (odu2["shdUnitId"], odu2["shdVerified"], odu2["combination"]) == ("MODU_2154", True, "A,B")


@pytest.mark.parametrize("rows", [
    ROWS[1:],
    ROWS + [{**ROWS[0], "specs": {"ID": "MODU_9"}}],
    [{**ROWS[0], "specs": {}}] + ROWS[1:],
    [ROWS[0], {**ROWS[0], "specs": {}}] + ROWS[1:],
], ids=["no_row", "two_ids", "row_without_id", "two_rows_one_without_id"])
def test_build_stops_unless_exactly_one_db_row_with_id(tmp_path, rows):
    with pytest.raises(bc.CatalogError, match="ID"):
        _build(tmp_path, ("MULTI V i (프리미엄)", [INDOOR, ODU]), rows=rows)


@pytest.mark.parametrize("bad,message", [
    ({**ODU, "name": ""}, "name이나 typeName"),
    ({**ODU, "typeName": None}, "name이나 typeName"),
    ({**ODU, "coolingKw": 0}, "coolingKw"),
    ({**ODU, "coolingKw": True}, "coolingKw"),
    ({**ODU, "hp": 0}, "hp"),
    ({**ODU, "hp": True}, "hp"),
], ids=["no_name", "no_type_name", "zero_kw", "bool_kw", "zero_hp", "bool_hp"])
def test_build_stops_on_bad_required_field(tmp_path, bad, message):
    with pytest.raises(bc.CatalogError, match=message):
        _build(tmp_path, ("MULTI V i (프리미엄)", [INDOOR, bad]))


@pytest.mark.parametrize("model", ["RPUW-082 X9V", "RPUW082\tX9V", "rpuw082x9v"], ids=["hyphen_space", "tab", "case"])
def test_build_stops_when_names_collide_after_model_match_normalization(tmp_path, model):
    rows = ROWS + [{"model": model, "type": {"code": 147}, "specs": {"ID": "MODU_5"}}]
    with pytest.raises(bc.CatalogError, match="겹침"):
        _build(tmp_path, ("MULTI V i (프리미엄)", [INDOOR, ODU, {**ODU, "model": model, "combination": "x"}]), rows=rows)


def test_build_stops_without_standard_outdoor_or_indoor(tmp_path):
    with pytest.raises(bc.CatalogError, match="하나도 없음"):
        _build(tmp_path, ("SUPER 5", [INDOOR]))
    with pytest.raises(bc.CatalogError, match="하나도 없음"):
        _build(tmp_path, ("SUPER 5", [ODU]))


def test_build_drops_series_key_from_indoor(tmp_path):
    out = _build(tmp_path, ("SUPER 5", [{**INDOOR, "series": "SUPER 5"}, ODU]))
    assert "series" not in out["models"][0]


def test_build_stops_when_indoor_lists_differ_or_verified_type_code_is_unknown(tmp_path):
    with pytest.raises(bc.CatalogError, match="실내기"):
        _build(tmp_path, ("SUPER 5", [INDOOR, ODU2]), ("MULTI V i (프리미엄)", [{**INDOOR, "coolingKw": 3.2}, ODU]))
    with pytest.raises(bc.CatalogError, match="verified"):
        _build(tmp_path, ("SUPER 5", [INDOOR, ODU2]), verified=(148,))


@pytest.mark.parametrize("entry, message", [({"kind": "INDOOR_UNIT"}, "model이 없는"),
                                            ({**INDOOR, "kind": "PANEL"}, "kind를 알 수 없음")])
def test_build_stops_on_entry_without_model_or_with_unknown_kind(tmp_path, entry, message):
    with pytest.raises(bc.CatalogError, match=message):
        _build(tmp_path, ("SUPER 5", [INDOOR, ODU2, entry]))


# ---------- 국내 모델 추가(--domestic) ----------

TYPE_NAME = "60Hz/R410A/냉난방겸용/SUPER 5/고효율한랭지"
SERIES_FILES = [("SUPER 5", [INDOOR, ODU2]), ("MULTI V i (프리미엄)", [INDOOR, ODU])]


def _ddu(model="RPUW081X9H", code=132, type_name=TYPE_NAME, uid="MODU_5001", **over):
    """국내 범위 실외기 한 행."""
    row = {"model": model, "product_name": "고효율 한랭지", "category": "outdoor_unit", "visible": 1,
           "type": {"code": code, "name": type_name}, "parts": {"modules": [model]}, "location_codes": None,
           "specs": {"ID": uid, "HZ": 1, "REFRIGERANT": 2, "NOMINAL_CAPACITY": 23.3, "MODEL_HP": 8,
                     "MIN_COMBI_POWERRATE": 0.5, "MAX_COMBI_POWERRATE": 1.3}}
    for k, v in over.items():
        if k in ("type", "parts", "category", "visible", "location_codes", "product_name"):
            row[k] = v
        else:
            row["specs"][k] = v
    return row


def _didu(model="RNW090XX2S", code=3, **over):
    """국내 범위 실내기 한 행."""
    row = {"model": model, "product_name": "신형 실내기", "category": "indoor_unit", "visible": 1,
           "type": {"code": code, "name": "WALL MOUNTED", "name_kor": "벽걸이형"}, "location_codes": [1],
           "specs": {"ID": "MIDU_1", "HZ": 1, "REFRIGERANT": 2, "NOMINAL_CAPACITY": 9.0}}
    for k, v in over.items():
        if k in ("category", "visible", "location_codes", "product_name", "type"):
            row[k] = v
        else:
            row["specs"][k] = v
    return row


def test_shd_ratings_require_one_matching_region_and_nominal_capacity():
    model = dict(INDOOR, shdVerified=True)
    row = {"category": "indoor_unit", "type": {"code": 0}, "location_codes": [9], "model": model["model"],
           "specs": {"HZ": 1, "NOMINAL_CAPACITY": 7.2, "POWER_SUPPLY": "1/2/220/60",
                     "RATED_POWER": 0.047, "FLA": 1.83, "AIRFLOW_RATED_HIGH": 25}}
    other = dict(row, location_codes=[1], specs=dict(row["specs"], FLA=7))
    for rows in [[other], [row, row]] + [[dict(row, specs={**row["specs"], key: value})] for key, value in (
        ("NOMINAL_CAPACITY", 7200), ("AIRFLOW_RATED_HIGH", None), ("POWER_SUPPLY", "-"),
        ("POWER_SUPPLY", "INVALID"), ("FLA", 1e-50))]:
        bad = model.copy()
        report = []
        bc._add_specs([bad], rows, report)
        assert "shdSpecs" not in bad and model["model"] in report[0]
    bc._add_specs([model], [row, other], [])
    assert model["shdSpecs"]["fla"] == 1.83
    assert model["shdSpecs"]["ratedPowerKw"] == 0.047


def test_outdoor_ratings_require_region_id_capacity_and_power():
    model = dict(ODU, shdUnitId="MODU_1391", shdVerified=True)
    row = {"category": "outdoor_unit", "type": {"code": 147, "region": 9}, "model": model["model"],
           "specs": {"ID": "MODU_1391", "HZ": 1, "NOMINAL_CAPACITY": 23.3, "POWER_SUPPLY": "3/4/380/60"}}
    missing = model.copy()
    del missing["coolingKw"]
    for entry, source in [(model.copy(), dict(row, type={"code": 147, "region": 1})),
                          (model.copy(), dict(row, specs=dict(row["specs"], POWER_SUPPLY="-"))),
                          (dict(model, shdUnitId="MODU_2"), row), (missing, row)]:
        report = []
        bc._add_specs([entry], [source], report)
        assert "shdSpecs" not in entry and report
    bc._add_specs([model], [row], [])
    assert model["shdSpecs"]["powerSupply"] == model["powerSupply"] == "3/4/380/60"


def test_build_without_domestic_marks_existing_models_suggest_and_indoor_verified(tmp_path):
    out = _build(tmp_path, *SERIES_FILES, verified=(150,))
    indoor, *outdoors = out["models"]
    assert (indoor["shdVerified"], indoor["suggest"]) == (True, True)
    assert all(m["suggest"] is True for m in outdoors)
    assert [m["shdVerified"] for m in outdoors] == [False, True]


def test_build_with_domestic_adds_new_models_with_fixed_key_order(tmp_path):
    odu = _ddu(parts={"modules": ["A", "B"]})
    out = _build(tmp_path, *SERIES_FILES, verified=(132, 150), domestic=[odu, _didu(), _ddu("DISCARD1", visible=0)])
    new_odu = next(m for m in out["models"] if m["model"] == "RPUW081X9H")
    assert list(new_odu) == ["model", "kind", "name", "typeCode", "typeName", "coolingKw", "hp", "combination",
                             "minRatio", "maxRatio", "series", "shdUnitId", "shdVerified", "suggest", "refrigerant"]
    assert new_odu == {"model": "RPUW081X9H", "kind": "OUTDOOR_UNIT", "name": "고효율 한랭지", "typeCode": 132,
                       "typeName": TYPE_NAME, "coolingKw": 23.3, "hp": 8, "combination": "A,B", "minRatio": 0.5,
                       "maxRatio": 1.3, "series": "SUPER 5", "shdUnitId": "MODU_5001", "shdVerified": True, "suggest": False,
                       "refrigerant": "R410A"}
    new_idu = next(m for m in out["models"] if m["model"] == "RNW090XX2S")
    assert list(new_idu) == ["model", "kind", "name", "typeCode", "typeName", "coolingKw", "shdVerified", "suggest", "refrigerant"]
    assert new_idu == {"model": "RNW090XX2S", "kind": "INDOOR_UNIT", "name": "신형 실내기", "typeCode": 3,
                       "typeName": "벽걸이형", "coolingKw": 9.0, "shdVerified": False, "suggest": False, "refrigerant": "R410A"}
    assert "DISCARD1" not in {m["model"] for m in out["models"]}
    assert len(out["models"]) == 3 + 2


def test_domestic_outdoor_unverified_type_code_and_dodu_id(tmp_path):
    out = _build(tmp_path, *SERIES_FILES, domestic=[_ddu(uid="DODU_77")])
    new = next(m for m in out["models"] if m["model"] == "RPUW081X9H")
    assert (new["shdUnitId"], new["shdVerified"]) == ("DODU_77", False)
    with pytest.raises(bc.CatalogError, match="DODU_.*132"):
        _build(tmp_path, *SERIES_FILES, verified=(132,), domestic=[_ddu(uid="DODU_77")])


def test_domestic_verified_type_code_must_exist_after_merging_new_outdoors(tmp_path):
    with pytest.raises(bc.CatalogError, match="verified"):
        _build(tmp_path, *SERIES_FILES, verified=(132,), domestic=[_didu()])


def test_domestic_skips_names_already_in_catalog_keeping_old_values(tmp_path):
    dup = _ddu("rpuw-082 x9v", code=132)     # 하이픈, 공백, 대소문자를 빼고 같은 이름
    idu = _didu("RNW-072PA2S")
    out = _build(tmp_path, *SERIES_FILES, domestic=[dup, idu, _didu("RNW090XX2S")])
    assert len(out["models"]) == 4
    assert next(m for m in out["models"] if m["model"] == "RPUW082X9V")["typeCode"] == 147


def test_domestic_scope_filters(tmp_path):
    rows = [_ddu("O1", visible=0), _ddu("O2", HZ=2), _ddu("O3", REFRIGERANT=1),
            _ddu("O4", type={"code": 5, "name": "60Hz/R410A/Heating/SUPER 5/export"}),
            _ddu("O6", category="outdoor_unit_special_combination"),
            _didu("I1", visible=0), _didu("I2", HZ=2), _didu("I3", REFRIGERANT=1), _didu("I4", location_codes=[9]),
            _didu("I5", location_codes=None), _didu("I6", category="accessory")]
    out = _build(tmp_path, *SERIES_FILES, domestic=rows + [_didu("IGOOD")])
    assert len(out["models"]) == 4


def test_domestic_excludes_and_reports_ambiguous_names(tmp_path):
    report: list[str] = []
    rows = [_ddu("TWOTYPES", code=170, uid="MODU_1"), _ddu("TWOTYPES", code=171, uid="MODU_2"),
            _ddu("TWOROWS", uid="MODU_3"), _ddu("TWOROWS", uid="MODU_4"),
            _didu("IDUTWO"), _didu("IDUTWO", ID="MIDU_9"), _ddu("GOOD", uid="MODU_5")]
    out = _build(tmp_path, *SERIES_FILES, domestic=rows, report=report)
    assert {m["model"] for m in out["models"]} == {"RNW072PA2S", "RPUW082X9V", "RP-W26FX9V", "GOOD"}
    text = "\n".join(report)
    assert all(name in text for name in ("TWOTYPES", "TWOROWS", "IDUTWO")) and "GOOD" not in text


@pytest.mark.parametrize("bad,message", [
    (_ddu(uid="XODU_1"), "ID"),
    (_ddu(uid=None), "ID"),
    (_ddu(type={"code": 132, "name": "60Hz/R410A/냉난방겸용"}), "종류 이름"),
    (_ddu(parts={"modules": []}), "모듈"),
    (_ddu(parts={"modules": ["A", ""]}), "모듈"),
    (_ddu(MIN_COMBI_POWERRATE=0), "비율"),
    (_ddu(MAX_COMBI_POWERRATE=None), "비율"),
    (_ddu(MIN_COMBI_POWERRATE=1.3), "비율"),
    (_ddu(NOMINAL_CAPACITY=0), "coolingKw"),
    (_ddu(MODEL_HP=None), "hp"),
    (_ddu(product_name=""), "name"),
    (_didu(NOMINAL_CAPACITY=None), "coolingKw"),
    (_ddu(type={"code": 132, "name": "60Hz/R410A/국내//추가"}), "series"),
    (_ddu(type={"code": 132, "name": "60Hz/R410A/국내/ /추가"}), "series"),
    # 같은 이름 행이 여럿이라 제외할 행이어도 필수 값 검사는 한다
    ([_ddu("DUP", uid="MODU_1"), _ddu("DUP", uid="MODU_2", MODEL_HP=None)], "hp"),
    ([_ddu("DUP", uid="MODU_1"), _ddu("DUP", uid="XODU_2")], "ID"),
    ([_didu("DUP"), _didu("DUP", NOMINAL_CAPACITY=None)], "coolingKw"),
    ([_ddu("TWO", code=170, uid="MODU_1"), _ddu("TWO", code=171, uid="MODU_2", MAX_COMBI_POWERRATE=0.5)], "비율"),
], ids=["bad_id", "no_id", "short_type_name", "no_modules", "blank_module", "zero_min", "no_max", "min_ge_max",
        "zero_kw", "no_hp", "no_name", "indoor_no_kw", "empty_series", "blank_series", "dup_row_no_hp",
        "dup_row_bad_id", "dup_indoor_no_kw", "two_types_bad_ratio"])
def test_domestic_stops_on_bad_in_scope_row(tmp_path, bad, message):
    with pytest.raises(bc.CatalogError, match=message):
        _build(tmp_path, *SERIES_FILES, domestic=bad if isinstance(bad, list) else [bad])


def test_domestic_stops_when_verified_type_code_has_excluded_dodu_row(tmp_path):
    rows = [_ddu("DUP", uid="DODU_3"), _ddu("DUP", uid="MODU_4"), _ddu("OTHER", uid="MODU_5")]
    with pytest.raises(bc.CatalogError, match="DODU_"):
        _build(tmp_path, *SERIES_FILES, verified=(132,), domestic=rows)
    assert _build(tmp_path, *SERIES_FILES, domestic=rows)      # 확인하지 않은 종류면 제외만 한다


def test_domestic_dodu_check_includes_rows_whose_name_is_already_in_catalog(tmp_path):
    # 기존 카탈로그와 이름이 겹쳐 건너뛰는 행이어도 확인한 종류 코드에 DODU_가 있으면 멈춘다
    rows = [_ddu("RPUW082X9V", code=132, uid="DODU_9"), _ddu("GOOD", code=132, uid="MODU_5")]
    with pytest.raises(bc.CatalogError, match="DODU_"):
        _build(tmp_path, *SERIES_FILES, verified=(132,), domestic=rows)
    assert _build(tmp_path, *SERIES_FILES, domestic=rows)                       # 확인하지 않은 종류면 통과
    out_of_scope = [_ddu("RPUW082X9V", code=132, uid="DODU_9", visible=0), _ddu("GOOD", code=132, uid="MODU_5")]
    assert _build(tmp_path, *SERIES_FILES, verified=(132,), domestic=out_of_scope)


@pytest.mark.parametrize("with_domestic", [False, True])
def test_build_stops_when_verified_existing_outdoor_has_dodu_id(tmp_path, with_domestic):
    # 정리본 경로(별도 실외기 원본의 ID)여도 확인한 종류의 DODU_ ID는 워커 로더가 거부하므로 빌드가 먼저 멈춘다
    rows = [{**ROWS[0], "specs": {"ID": "DODU_77"}}] + ROWS[1:]
    domestic = [_didu()] if with_domestic else None
    with pytest.raises(bc.CatalogError, match="DODU_"):
        _build(tmp_path, *SERIES_FILES, rows=rows, verified=(147,), domestic=domestic)
    assert _build(tmp_path, *SERIES_FILES, rows=rows, verified=(150,), domestic=domestic)


@pytest.mark.parametrize("code", ["132", None, 132.0, True, [1]], ids=["str", "none", "float", "bool", "list"])
def test_domestic_stops_on_outdoor_row_with_non_int_type_code(tmp_path, code):
    # 같은 이름의 다른 행이 정상이어도 조용히 버리지 않는다
    bad = _ddu("AMB", uid="DODU_3", type={"code": code, "name": TYPE_NAME})
    with pytest.raises(bc.CatalogError, match="typeCode|종류 코드"):
        _build(tmp_path, *SERIES_FILES, verified=(132,), domestic=[_ddu("AMB", uid="MODU_1"), bad])


@pytest.mark.parametrize("type_value", [None, "x", {"code": 132}, {"code": 132, "name": None}, {"code": 132, "name": ["a"]}],
                         ids=["none", "str", "no_name", "null_name", "list_name"])
def test_domestic_stops_on_outdoor_row_with_malformed_type(tmp_path, type_value):
    with pytest.raises(bc.CatalogError, match="type"):
        _build(tmp_path, *SERIES_FILES, domestic=[_ddu("AMB", type=type_value), _didu()])


@pytest.mark.parametrize("uid", [123, ["MODU_1"], {"a": 1}], ids=["int", "list", "dict"])
def test_build_stops_with_model_name_when_existing_outdoor_id_is_not_a_string(tmp_path, uid):
    rows = [{**ROWS[0], "specs": {"ID": uid}}] + ROWS[1:]
    with pytest.raises(bc.CatalogError, match="RPUW082X9V.*shdUnitId"):
        _build(tmp_path, *SERIES_FILES, rows=rows)


@pytest.mark.parametrize("type_value,message", [
    (None, "type"), ("x", "type"), ([], "type"),
    ({"code": "3", "name_kor": "벽걸이형"}, "종류 코드"), ({"name_kor": "벽걸이형"}, "종류 코드"),
    ({"code": True, "name_kor": "벽걸이형"}, "종류 코드"), ({"code": 3.0, "name_kor": "벽걸이형"}, "종류 코드"),
], ids=["none", "str", "list", "str_code", "no_code", "bool_code", "float_code"])
def test_domestic_stops_on_in_scope_indoor_row_with_malformed_type(tmp_path, type_value, message):
    with pytest.raises(bc.CatalogError, match=message):
        _build(tmp_path, *SERIES_FILES, domestic=[_didu("NEWIDU", type=type_value), _ddu("OK1", uid="MODU_9")])


def test_domestic_ignores_malformed_type_of_out_of_scope_indoor_row(tmp_path):
    rows = [_didu("I1", type=None, location_codes=[9]), _didu("I2", type=None, visible=0), _ddu("OK1", uid="MODU_9")]
    assert _build(tmp_path, *SERIES_FILES, domestic=rows)


@pytest.mark.parametrize("code", [5, "5", None, True, 5.0], ids=["int", "str", "none", "bool", "float"])
def test_domestic_skips_non_hangul_outdoor_type_whatever_its_code(tmp_path, code):
    english = {"code": code, "name": "60Hz/R410A/Heating/SUPER 5/export"}
    out = _build(tmp_path, *SERIES_FILES, domestic=[_ddu("EN", type=english), _didu()])
    assert "EN" not in {m["model"] for m in out["models"]}


@pytest.mark.parametrize("uid,verified,ok", [
    ("MODU_1391x", (), False), ("MODU_", (), False), ("XODU_5", (), False), ("DODU_", (), False), ("modu_5", (), False),
    ("DODU_5", (), True), ("MODU_5", (147,), True), ("MODU_5x", (147,), False), ("DODU_5", (147,), False),
], ids=["tail_letter", "no_digits", "bad_prefix", "dodu_no_digits", "lower", "dodu_unverified", "modu_verified",
        "verified_tail_letter", "dodu_verified"])
def test_build_final_check_requires_loader_unit_id_format_for_existing_outdoors(tmp_path, uid, verified, ok):
    rows = [{**ROWS[0], "specs": {"ID": uid}}] + ROWS[1:]
    if ok:
        assert _build(tmp_path, *SERIES_FILES, rows=rows, verified=verified)
    else:
        with pytest.raises(bc.CatalogError, match="shdUnitId|DODU_"):
            _build(tmp_path, *SERIES_FILES, rows=rows, verified=verified)


@pytest.mark.parametrize("bad,message", [
    (_didu(product_name=" "), "name"),
    (_didu(product_name=["a"]), "name"),
    (_didu(type={"code": 3, "name_kor": " "}), "typeName"),
    (_didu(type={"code": 3, "name_kor": ["wall"]}), "typeName"),
    (_ddu(product_name=["a"]), "name"),
    (_didu(NOMINAL_CAPACITY=10**309), "coolingKw"),
    (_ddu(NOMINAL_CAPACITY=10**309), "coolingKw"),
    (_ddu(MODEL_HP=10**309), "hp"),
    (_ddu(MAX_COMBI_POWERRATE=10**309), "비율"),
], ids=["indoor_blank_name", "indoor_list_name", "indoor_blank_type_name", "indoor_list_type_name", "outdoor_list_name",
        "indoor_huge_int_kw", "outdoor_huge_int_kw", "huge_int_hp", "huge_int_ratio"])
def test_domestic_stops_on_bad_name_type_name_or_huge_int(tmp_path, bad, message):
    with pytest.raises(bc.CatalogError, match=message):
        _build(tmp_path, *SERIES_FILES, domestic=[bad, _ddu("OK1", uid="MODU_9")])


def test_main_stops_when_domestic_file_is_json_null(tmp_path):
    (tmp_path / "s").mkdir()
    series = _dir(tmp_path / "s", *SERIES_FILES)
    (tmp_path / "out.json").write_text(json.dumps({"products": ROWS}), encoding="utf-8")
    (tmp_path / "dom.json").write_text("null", encoding="utf-8")
    out = tmp_path / "result.json"
    assert bc.main([str(series), str(tmp_path / "out.json"), str(out), "--domestic", str(tmp_path / "dom.json")]) == 1
    assert not out.exists()


@pytest.mark.parametrize("bad,message", [
    (_ddu(" PAD "), "모델명"),
    (_didu(" PAD "), "모델명"),
    (_ddu(parts={"modules": ["A,,B"]}), "모듈"),
    (_ddu(parts={"modules": ["A,B"]}), "모듈"),
    (_ddu(code=2**31), "typeCode"),
    (_ddu(code=-2**31 - 1), "typeCode"),
    (_ddu(NOMINAL_CAPACITY=float("inf")), "coolingKw"),
    (_ddu(MODEL_HP=float("inf")), "hp"),
    (_ddu(MAX_COMBI_POWERRATE=float("inf")), "비율"),
    (_didu(NOMINAL_CAPACITY=float("inf")), "coolingKw"),
], ids=["outdoor_padded_name", "indoor_padded_name", "module_double_comma", "module_comma", "code_too_big",
        "code_too_small", "inf_kw", "inf_hp", "inf_ratio", "indoor_inf_kw"])
def test_domestic_applies_worker_loader_rules_to_new_items(tmp_path, bad, message):
    with pytest.raises(bc.CatalogError, match=message):
        _build(tmp_path, *SERIES_FILES, domestic=[bad])


def test_domestic_nothing_new_message_lists_excluded_names(tmp_path):
    rows = [_ddu("DUPTEST", uid="MODU_1"), _ddu("DUPTEST", uid="MODU_2")]
    with pytest.raises(bc.CatalogError, match="DUPTEST"):
        _build(tmp_path, *SERIES_FILES, domestic=rows)


@pytest.mark.parametrize("domestic", [[], "x", {}, {"products": None}, {"products": {}}, {"products": ["x"]}],
                         ids=["list", "str", "no_products", "null_products", "dict_products", "bad_row"])
def test_domestic_stops_on_malformed_file(tmp_path, domestic):
    folder = _dir(tmp_path, *SERIES_FILES)
    with pytest.raises(bc.CatalogError, match="국내"):
        bc.build(folder, {"products": ROWS}, set(), domestic)


@pytest.mark.parametrize("rows", [[], [_ddu("RPUW082X9V")], [_ddu("OUT1", visible=0)]], ids=["empty", "all_existing", "all_out_of_scope"])
def test_domestic_stops_when_nothing_new_is_added(tmp_path, rows):
    with pytest.raises(bc.CatalogError, match="하나도"):
        _build(tmp_path, *SERIES_FILES, domestic=rows)


@pytest.mark.parametrize("rows", [
    [_ddu("AB-1", uid="MODU_1"), _ddu("AB1", uid="MODU_2")],
    [_ddu("AB1", uid="MODU_1"), _didu("AB-1")],
    [_ddu("AB-1", uid="MODU_1"), _ddu("AB-1", uid="MODU_2"), _ddu("AB1", uid="MODU_3")],      # 중복으로 제외할 이름도 대조한다
    [_ddu("AB-1", code=170, uid="MODU_1"), _ddu("AB-1", code=171, uid="MODU_2"), _didu("AB1")],
    [_ddu("AB1", uid="MODU_1"), _didu("AB1")],
], ids=["outdoor_outdoor", "outdoor_indoor", "dup_rows_vs_other_name", "two_types_vs_indoor", "same_name_both_kinds"])
def test_domestic_stops_when_new_names_collide(tmp_path, rows):
    with pytest.raises(bc.CatalogError, match="겹침"):
        _build(tmp_path, *SERIES_FILES, domestic=rows)


def test_domestic_sorts_by_kind_then_known_series_then_series_name_then_model(tmp_path):
    names = {"A": "60Hz/R410A/냉난방겸용/ZED/x", "B": "60Hz/R410A/냉난방겸용/MULTI V i/x", "C": "60Hz/R410A/냉난방겸용/MULTI V S/x"}
    rows = [_ddu("Z2", code=300, type_name=names["A"], uid="MODU_1"), _ddu("Z1", code=300, type_name=names["A"], uid="MODU_2"),
            _ddu("Y1", code=301, type_name=names["B"], uid="MODU_3"), _ddu("S1", code=302, type_name=names["C"], uid="MODU_4")]
    out = _build(tmp_path, *SERIES_FILES, domestic=rows)
    assert [m["model"] for m in out["models"]] == ["RNW072PA2S", "RPUW082X9V", "RP-W26FX9V", "S1", "Y1", "Z1", "Z2"]
    assert [m.get("series") for m in out["models"]][3:] == ["MULTI V S", "MULTI V i", "ZED", "ZED"]
