"""build_catalog.py 규칙 시험: 제외, ID 선택, 멈추는 경우(작은 입력으로 확인한다)."""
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


def _build(tmp_path, *files, rows=ROWS, verified=()):
    folder = tmp_path / f"in{len(list(tmp_path.iterdir()))}"       # 한 시험에서 여러 번 부르면 폴더를 새로 쓴다
    folder.mkdir()
    return bc.build(_dir(folder, *files), {"products": rows}, set(verified))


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
