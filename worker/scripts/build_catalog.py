"""정리본 시리즈 파일과 LATS DB 실외기 목록으로 catalog/lats-1.9.14.0-models.json을 만든다.

사용: python worker/scripts/build_catalog.py <시리즈 폴더> <LATS_outdoor_units.json> <출력 경로>
        --verified-type-codes 147,150 [--domestic <LATS_products_MultiV.json>]
실외기 목록 대신 LATS_MultiV.json이나 해당 폴더를 주면 실내기와 실외기를 함께 읽는다.
원본 자료는 저장소에 넣지 않는다. 입력이 규칙에 어긋나면 파일을 쓰지 않고 한국어 메시지와 함께 1로 끝난다.

규칙
- 실내기는 시리즈 파일마다 같아야 하며 한 번만 넣는다(series 키 없음). 모델명이 "-"인 줄은 뺀다.
- kind가 OUTDOOR_UNIT_FLEXIBLE_COMBINATION인 항목(비표준 조합)은 넣지 않는다.
- 실외기에는 series, shdUnitId(LATS DB에서 모델명과 typeCode가 같은 행의 specs.ID), shdVerified를 더한다.
- 정리본과 초안 출력 조건을 통과한 모델만 추천 후보로 쓴다.
  실내기에는 shdVerified도 쓴다. 정리본 실내기는 true, 더한 실내기는 false다.
- --domestic을 주면 LATS DB 전체 추출본의 국내 민수 모델을 더한다. 범위는 visible 1, 60Hz(HZ 1), R410A(REFRIGERANT 2)다.
  실외기는 종류 이름에 한글이 있는 종류, 실내기는 location_codes에 1이 있는 행이다. 카탈로그에 이미 있는 이름은 건너뛴다.
  종류 코드를 정할 수 없는 새 실외기 이름(종류 코드가 둘 이상), 같은 이름과 종류 코드에 행이 여럿인 새 실외기,
  행이 여럿인 새 실내기는 넣지 않고 이름을 출력한다. 새 실외기의 series는 종류 이름의 네 번째 칸이다.
  멈추는 경우는 다음과 같다. 검사는 제외할 행을 포함해 범위 안의 새 행 모두에 먼저 하고, 중복 제외는 그다음에 한다.
  - 파일 최상위가 객체가 아니거나 products가 목록이 아니거나 더할 모델이 하나도 없음(잘못된 파일 방지)
  - 새 실외기의 ID가 MODU_나 DODU_ 형식이 아님, 종류 이름이 네 칸보다 짧거나 네 번째 칸(series)이 비어 있음
  - 모듈 목록이나 조합 비율, name, typeName, coolingKw, 실외기 hp가 올바르지 않음
  - --verified-type-codes로 고른 종류에 DODU_ 실외기가 있음(제외할 행 포함, SHD에 넣을 ID 규칙을 확인하기 전이다)
  - 하이픈과 공백을 뺀 이름이 겹침(제외할 이름 포함, 원래 이름이 같은 행은 중복 제외로 처리)
- 순서는 종류(실내기, 실외기), 정리본 시리즈 순서, 그 밖의 시리즈 이름, 모델명이다.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from worker.export.catalog import model_ratings

LATS_VERSION = "1.9.14.0"
SERIES_ORDER = ("MULTI V i (프리미엄)", "SUPER 5", "MULTI V S", "GHP", "GHP HYBRID", "SUPER IV GEO", "SUPER II GEO")
KIND_ORDER = ("INDOOR_UNIT", "OUTDOOR_UNIT")
FLEXIBLE_KIND = "OUTDOOR_UNIT_FLEXIBLE_COMBINATION"


class CatalogError(Exception):
    """입력이 규칙에 어긋나 카탈로그를 만들 수 없음."""


def _norm(model: str) -> str:
    # worker/model_match.py의 _norm_model과 같은 규칙이다(스크립트에서 패키지를 가져오지 않아 복사함). 둘을 함께 고친다
    return re.sub(r"[\s-]+", "", model).upper()


def _positive(v) -> bool:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v) and v > 0         # 무한대는 표준 JSON이 아니다
    except OverflowError:                         # float로 바꿀 수 없을 만큼 큰 정수
        return False


def _unit_ids(outdoor_json: dict) -> dict[tuple[str, int], list[str | None]]:
    """모델명과 종류 코드가 같은 DB 행마다 ID를 모은다. ID가 없는 행도 한 행으로 센다."""
    ids: dict[tuple[str, int], list[str | None]] = {}
    for row in outdoor_json.get("products", []):
        code = (row.get("type") or {}).get("code")
        if isinstance(code, int):
            ids.setdefault((row.get("model"), code), []).append((row.get("specs") or {}).get("ID") or None)
    return ids


def _check_domestic_outdoor(name: str, r: dict) -> None:
    s, t = r.get("specs") or {}, r["type"]
    if not isinstance(r.get("product_name"), str) or not r["product_name"].strip():
        raise CatalogError(f"{name}: name(product_name)이 없음")
    if not isinstance(s.get("ID"), str) or not re.fullmatch(r"(MODU|DODU)_[0-9]+", s["ID"]):
        raise CatalogError(f"{name}: specs.ID가 MODU_나 DODU_ 형식이 아님 ({s.get('ID')!r})")
    cells = t["name"].split("/")
    if len(cells) < 4:
        raise CatalogError(f"{name}: 종류 이름이 네 칸보다 짧음 ({t['name']!r})")
    if not cells[3].strip():
        raise CatalogError(f"{name}: 종류 이름의 네 번째 칸(series)이 비어 있음 ({t['name']!r})")
    # 워커 로더(worker/export/catalog.py)는 combination을 쉼표로 나눠 빈 조각을 거부한다. 둘을 함께 고친다
    modules = (r.get("parts") or {}).get("modules")
    if (not isinstance(modules, list) or not modules
            or any(not isinstance(x, str) or not x.strip() or "," in x for x in modules)):
        raise CatalogError(f"{name}: 모듈 목록이 비었거나 빈 조각, 쉼표가 있음")
    if not -2**31 <= t["code"] < 2**31:
        raise CatalogError(f"{name}: typeCode가 int 범위를 벗어남 ({t['code']})")
    lo, hi = s.get("MIN_COMBI_POWERRATE"), s.get("MAX_COMBI_POWERRATE")
    if not (_positive(lo) and _positive(hi) and lo < hi):
        raise CatalogError(f"{name}: 조합 비율이 올바르지 않음 (min {lo!r}, max {hi!r})")
    if not _positive(s.get("NOMINAL_CAPACITY")):
        raise CatalogError(f"{name}: coolingKw가 0보다 커야 함")
    if not _positive(s.get("MODEL_HP")):
        raise CatalogError(f"{name}: 실외기 hp가 0보다 커야 함")


def _domestic_models(domestic: dict, taken: set[str], verified: set[int], report: list[str]) -> list[dict]:
    """LATS DB 전체 추출본에서 국내 민수 범위의 새 모델을 항목으로 만든다. taken은 이미 카탈로그에 있는 정규화 이름이다."""
    products = domestic.get("products") if isinstance(domestic, dict) else None
    if not isinstance(products, list) or not all(isinstance(r, dict) for r in products):
        raise CatalogError("국내 모델 파일(--domestic) 최상위가 객체가 아니거나 products가 행 목록이 아님")
    in_scope = [r for r in products if r.get("visible") == 1
                and (r.get("specs") or {}).get("HZ") == 1 and (r.get("specs") or {}).get("REFRIGERANT") == 2]
    outdoor_rows: dict[str, list[dict]] = {}
    indoor_rows: dict[str, list[dict]] = {}
    for r in in_scope:
        code = (r.get("type") or {}).get("code") if isinstance(r.get("type"), dict) else None
        if r.get("category") == "outdoor_unit":
            # 종류 정보가 형식에 안 맞는 행을 조용히 버리면 같은 이름의 다른 행만 남아 중복 제외와 DODU_ 검사가 빠진다
            t = r.get("type")
            if not isinstance(t, dict) or not isinstance(t.get("name"), str):
                raise CatalogError(f"{r.get('model')}: type이나 type.name이 형식에 맞지 않음 ({t!r})")
            if re.search("[가-힣]", t["name"]):              # 한글이 없는 종류는 국내가 아니라 코드 형식과 상관없이 건너뛴다
                if not isinstance(code, int) or isinstance(code, bool):
                    raise CatalogError(f"{r.get('model')}: 종류 코드(typeCode)가 int가 아님 ({code!r})")
                group = outdoor_rows
            else:
                continue
        elif r.get("category") == "indoor_unit" and 1 in (r.get("location_codes") or []):
            if not isinstance(r.get("type"), dict):
                raise CatalogError(f"{r.get('model')}: 실내기 type이 객체가 아님 ({r.get('type')!r})")
            if not isinstance(code, int) or isinstance(code, bool):
                raise CatalogError(f"{r.get('model')}: 실내기 종류 코드(typeCode)가 int가 아님 ({code!r})")
            group = indoor_rows
        else:
            continue
        # 확인한 종류 코드에 DODU_ 행이 있으면 이미 카탈로그에 있는 이름의 행이어도 멈춘다(SHD ID 규칙을 확인하기 전이다)
        uid = (r.get("specs") or {}).get("ID")
        if group is outdoor_rows and code in verified and isinstance(uid, str) and uid.startswith("DODU_"):
            raise CatalogError(f"DODU_ 실외기라 확인한 종류로 쓸 수 없음: 종류 코드 {code}, {r.get('model')}")
        if _norm(str(r.get("model") or "")) not in taken:
            name = r.get("model")
            # 워커 로더(worker/export/catalog.py)와 같은 기준이다. 둘을 함께 고친다
            if not isinstance(name, str) or not name or name != name.strip():
                raise CatalogError(f"모델명이 비었거나 앞뒤에 공백이 있음: {name!r}")
            group.setdefault(name, []).append(r)

    # 필수 값 검사는 중복으로 제외할 행까지 범위 안의 모든 새 행에 먼저 한다
    for name, rows in outdoor_rows.items():
        for r in rows:
            _check_domestic_outdoor(name, r)
    for name, rows in indoor_rows.items():
        for r in rows:
            t, s = r.get("type") or {}, r.get("specs") or {}
            if not isinstance(r.get("product_name"), str) or not r["product_name"].strip():
                raise CatalogError(f"{name}: name(product_name)이 없음")
            if not isinstance(t.get("name_kor"), str) or not t["name_kor"].strip():
                raise CatalogError(f"{name}: typeName(type.name_kor)이 없음")
            if not _positive(s.get("NOMINAL_CAPACITY")):
                raise CatalogError(f"{name}: coolingKw가 0보다 커야 함")

    # 하이픈과 공백을 뺀 이름 충돌은 제외할 이름까지 포함해 본다. 원래 이름이 같은 행은 아래 중복 제외로 처리한다
    seen: dict[str, tuple[str, str]] = {}
    for kind, group in (("OUTDOOR_UNIT", outdoor_rows), ("INDOOR_UNIT", indoor_rows)):
        for name in group:
            key = _norm(name)
            if key in seen:
                raise CatalogError(f"하이픈과 공백을 빼면 이름이 겹침: {seen[key][0]}, {name}")
            seen[key] = (name, kind)

    multi_type = [n for n, rows in outdoor_rows.items() if len({r["type"]["code"] for r in rows}) > 1]
    multi_row_out = [n for n, rows in outdoor_rows.items() if n not in multi_type and len(rows) > 1]
    multi_row_in = [n for n, rows in indoor_rows.items() if len(rows) > 1]
    for label, names in (("종류 코드가 둘 이상인 새 실외기", multi_type), ("같은 종류에 행이 여럿인 새 실외기", multi_row_out),
                         ("행이 여럿인 새 실내기", multi_row_in)):
        if names:
            report.append(f"제외한 {label} {len(names)}개: {', '.join(sorted(names))}")

    new: list[dict] = []
    for name, rows in outdoor_rows.items():
        if name in multi_type or name in multi_row_out:
            continue
        r = rows[0]
        s, t = r["specs"], r["type"]
        new.append({"model": name, "kind": "OUTDOOR_UNIT", "name": r["product_name"], "typeCode": t["code"],
                    "typeName": t["name"], "coolingKw": s["NOMINAL_CAPACITY"], "hp": s["MODEL_HP"],
                    "combination": ",".join(r["parts"]["modules"]), "minRatio": s["MIN_COMBI_POWERRATE"],
                    "maxRatio": s["MAX_COMBI_POWERRATE"], "series": t["name"].split("/")[3].strip(), "shdUnitId": s["ID"],
                    "shdVerified": t["code"] in verified, "suggest": False})
    for name, rows in indoor_rows.items():
        if len(rows) > 1:
            continue
        r = rows[0]
        t = r["type"]
        new.append({"model": name, "kind": "INDOOR_UNIT", "name": r["product_name"], "typeCode": t.get("code"),
                    "typeName": t["name_kor"], "coolingKw": r["specs"]["NOMINAL_CAPACITY"],
                    "shdVerified": False, "suggest": False})
    if not new:
        raise CatalogError("국내 모델 파일(--domestic)의 국내 범위 안에서 새로 더할 실외기나 실내기가 하나도 없음(잘못된 파일일 수 있음)"
                           + "".join(f"\n{line}" for line in report))
    return new


# LATS-HVAC 1.9.14.0에서 가져오기와 시스템 검사를 마친 모델만 초안으로 허용한다.
_DRAFT_MODELS = {
    ("INDOOR_UNIT", 5): {"RNW0231C2S", "RNW0321C2S", "RNW0401C2S"},
    ("INDOOR_UNIT", 37): {"RNW0401A2S", "RNW0521A2S", "RNW0601A2S", "RNW0721A2S", "RNW0831A2S", "RNW0831A2U", "RNW1001A2S", "RNW1101A2S", "RNW1301A2S", "RNW1451A2S"},
    ("OUTDOOR_UNIT", 129): {"RPUW121S9S"},
    ("OUTDOOR_UNIT", 132): {"RP-W281X9H", "RP-W381X9H", "RP-W461X9H", "RP-W481X9H", "RPUW121X9H", "RPUW181X9H", "RPUW221X9H", "RPUW241X9H"},
    ("OUTDOOR_UNIT", 163): {"RPUW122X9L"},
}


def _add_shd_specs(model, rows, report):
    """실기 시험에 사용한 지역의 원본 정격값만 넣는다."""
    draft = not model.get("shdVerified")
    if draft and model["model"] not in _DRAFT_MODELS.get((model["kind"], model.get("typeCode")), ()):
        return
    region = 1 if draft else 9
    indoor = model["kind"] == "INDOOR_UNIT"
    matches = [r for r in rows if (region in (r.get("location_codes") or []) if indoor
                                  else (r.get("type") or {}).get("region") == region)]
    where = f"{model['model']} SHD 정격값 보류"
    if len(matches) != 1:
        report.append(f"{where} (국내 원본 {len(matches)}건)")
        return
    data = matches[0].get("specs") or {}
    nominal = data.get("NOMINAL_CAPACITY")
    if not _positive(nominal) or nominal != model.get("coolingKw"):
        report.append(f"{where} (공칭 용량 불일치)")
        return
    values = {"hzType": data.get("HZ"), "powerSupply": data.get("POWER_SUPPLY")}
    if indoor:
        values.update(ratedPowerKw=data.get("RATED_POWER"), fla=data.get("FLA"), airflow=data.get("AIRFLOW_RATED_HIGH"))
    try:
        model_ratings(dict(model, shdSpecs=values), where)
    except RuntimeError as error:
        report.append(str(error))
        return
    if draft:
        if not indoor and model["combination"] != ",".join((matches[0].get("parts") or {}).get("modules") or []):
            report.append(f"{where} (실외기 조합 불일치)")
            return
        model["shdDraft"] = True
        model["suggest"] = True
    model["shdSpecs"] = values


def _add_specs(entries, products, report):
    """같은 모델의 지역별 사양이 섞이지 않게 종류와 실외기 ID까지 대조한다."""
    by_key = {}
    for row in products:
        category = row.get("category")
        if category not in ("indoor_unit", "outdoor_unit"):
            continue
        specs = row.get("specs") or {}
        uid = specs.get("ID") if category == "outdoor_unit" else None
        key = (category.upper(), row.get("model"), (row.get("type") or {}).get("code"), uid)
        by_key.setdefault(key, []).append(row)
    for m in entries:
        rows = by_key.get((m["kind"], m["model"], m["typeCode"], m.get("shdUnitId")), [])
        specs = (rows[0].get("specs") or {}) if len(rows) == 1 else {}
        power = specs.get("POWER_SUPPLY")
        if isinstance(power, str) and re.fullmatch(r"\d/\d/\d{3}/\d{2}", power):
            m["powerSupply"] = power
        _add_shd_specs(m, rows, report)
        if specs.get("REFRIGERANT") == 2:
            m["refrigerant"] = "R410A"
        heat = specs.get("HEATING_CAPACITY")
        if _positive(heat) and specs.get("TYPE_RUNNING") != 0:
            # 원본 냉난방 능력은 Btu/h다. 소비전력과 구분한다.
            m["heatingKw"] = round(heat / 3412.14, 3)
        count = specs.get("NUM_IDU")
        if m["kind"] == "OUTDOOR_UNIT" and type(count) is int and count > 0:
            m["maxIndoor"] = count


def build(series_dir: Path, outdoor_json: dict, verified: set[int], domestic: dict | None = None,
          report: list[str] | None = None) -> dict:
    """report에는 제외한 이름을 설명하는 한국어 줄을 더한다."""
    indoor: list[dict] | None = None
    outdoor: list[dict] = []
    files = sorted(Path(series_dir).glob("lats-1.9.14.0-models-*.json"))
    if not files:
        raise CatalogError(f"시리즈 파일이 없음: {series_dir}")
    for f in files:
        raw = json.loads(f.read_text(encoding="utf-8"))
        series = raw.get("series")
        models = raw.get("models") or []
        if raw.get("latsVersion") != LATS_VERSION:
            raise CatalogError(f"{f.name}: latsVersion이 {LATS_VERSION}이 아님")
        for m in models:
            if not isinstance(m, dict) or not isinstance(m.get("model"), str) or not m["model"].strip():
                raise CatalogError(f"{f.name}: model이 없는 항목이 있음")
            if m.get("kind") not in ("OUTDOOR_UNIT", "INDOOR_UNIT", FLEXIBLE_KIND):
                raise CatalogError(f"{f.name}: {m['model']}의 kind를 알 수 없음 ({m.get('kind')!r})")
        if not any(m.get("kind") == "OUTDOOR_UNIT" for m in models):
            continue                                    # 비표준 조합만 든 파일
        if series not in SERIES_ORDER:
            raise CatalogError(f"{f.name}: 알 수 없는 시리즈 ({series!r})")
        file_indoor = sorted(({k: v for k, v in m.items() if k != "series"}
                              for m in models if m.get("kind") == "INDOOR_UNIT" and m.get("model") != "-"),
                             key=lambda m: m["model"])
        if indoor is None:
            indoor = file_indoor
        elif indoor != file_indoor:
            raise CatalogError(f"{f.name}: 실내기 목록이 다른 시리즈 파일과 다름")
        outdoor += [{**m, "series": series} for m in models if m.get("kind") == "OUTDOOR_UNIT"]

    if not outdoor or not indoor:
        raise CatalogError("표준 실외기나 실내기가 하나도 없음")
    ids = _unit_ids(outdoor_json)
    for m in outdoor:
        found = ids.get((m["model"], m.get("typeCode")), [])
        if len(found) != 1 or not found[0]:
            raise CatalogError(f"{m['model']}(typeCode {m.get('typeCode')}): LATS DB 행이 {len(found)}개이거나 ID가 없음(ID가 든 행 하나여야 함)")
        m["shdUnitId"] = found[0]
        m["shdVerified"] = m.get("typeCode") in verified
        m["suggest"] = True
    for m in indoor:
        m["shdVerified"] = True                 # 정리본 실내기는 지금 SHD에 쓰인다
        m["suggest"] = True
    if domestic is not None:
        new = _domestic_models(domestic, {_norm(m["model"]) for m in indoor + outdoor}, verified,
                               report if report is not None else [])
        indoor += [m for m in new if m["kind"] == "INDOOR_UNIT"]
        outdoor += [m for m in new if m["kind"] == "OUTDOOR_UNIT"]
        _add_specs(indoor + outdoor, domestic["products"], report if report is not None else [])

    # 한 시리즈 안에도 LATS 종류 코드가 여럿이라(MULTI V i 147, 164) LATS에서 열어 본 단위는 종류 코드다
    unknown = verified - {m.get("typeCode") for m in outdoor}
    if unknown:
        raise CatalogError(f"--verified-type-codes가 실외기에 없는 종류 코드임: {sorted(unknown)}")

    for m in outdoor:
        # 워커 로더(worker/export/catalog.py)와 같은 기준이다. 둘을 함께 고친다. 로더는 어긋난 항목 하나에 카탈로그 전체를 거부한다
        if not isinstance(m["shdUnitId"], str) or not re.fullmatch(r"(MODU|DODU)_[0-9]+", m["shdUnitId"]):
            raise CatalogError(f"{m['model']}: shdUnitId 형식이 (MODU|DODU)_숫자가 아님 ({m['shdUnitId']!r})")
        # 확인한 종류는 MODU_ ID여야 한다. DODU_ ID 규칙은 아직 확인하지 않았다. 정리본 경로도 막는다
        if m["shdVerified"] and not m["shdUnitId"].startswith("MODU_"):
            raise CatalogError(f"DODU_ 실외기라 확인한 종류로 쓸 수 없음: 종류 코드 {m['typeCode']}, {m['model']} ({m['shdUnitId']})")

    entries = indoor + outdoor
    names: dict[str, str] = {}
    for m in entries:
        model = m.get("model")
        if not isinstance(model, str) or not model.strip():
            raise CatalogError(f"모델명이 비어 있음: {m}")
        if not m.get("name") or not m.get("typeName"):
            raise CatalogError(f"{model}: name이나 typeName이 없음")
        if not _positive(m.get("coolingKw")):
            raise CatalogError(f"{model}: coolingKw가 0보다 커야 함")
        if m["kind"] == "OUTDOOR_UNIT":
            if not _positive(m.get("hp")):
                raise CatalogError(f"{model}: 실외기 hp가 0보다 커야 함")
            if not m.get("combination"):
                raise CatalogError(f"{model}: combination이 없음")
        key = _norm(model)
        if key in names:
            raise CatalogError(f"하이픈과 공백을 빼면 이름이 겹침: {names[key]}, {model}")
        names[key] = model

    def rank(m: dict) -> tuple:
        if "series" not in m:
            return -1, "", m["model"]
        if m["series"] in SERIES_ORDER:
            return SERIES_ORDER.index(m["series"]), "", m["model"]
        return len(SERIES_ORDER), m["series"], m["model"]

    entries.sort(key=lambda m: (KIND_ORDER.index(m["kind"]), *rank(m)))
    return {"latsVersion": LATS_VERSION, "models": entries}


def _table_products(tables: dict) -> dict:
    """전체 추출본의 종류 코드와 장비 행을 기존 제품 목록 형식으로 맞춘다."""
    def rows(name):
        table = tables.get("LATS_MULTIV_" + name)
        data = table.get("rows") if isinstance(table, dict) else None
        if not isinstance(data, list) or not data or any(not isinstance(r, dict) for r in data):
            raise CatalogError(f"{name} 표에 장비 또는 코드 행이 없음")
        for key in ("row_count", "mdb_count"):
            if key in table and str(table[key]) != str(len(data)):
                raise CatalogError(f"{name} 표의 행 수가 {key}와 다름")
        return data

    def field(row, key):
        value = row.get(key, "")
        if not isinstance(value, str):
            raise CatalogError(f"{key} 값이 문자열이 아님")
        return value.strip()

    def number(row, key):
        value = field(row, key)
        if not value or (key == "HEATING_CAPACITY" and value.lower() == "nan"):
            return None
        if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value) or not math.isfinite(float(value)):
            raise CatalogError(f"{field(row, 'MODEL')}의 {key} 값이 올바르지 않음")
        return int(value) if re.fullmatch(r"-?[0-9]+", value) else float(value)

    codes = {}
    for row in rows("CODE"):
        group = field(row, "ID_NAME")
        if group not in ("cODUType", "cIDUModelType"):
            continue
        key = group, number(row, "CODE")
        if type(key[1]) is not int or key in codes:
            raise CatalogError(f"{group} 종류 코드가 잘못되거나 중복됨")
        codes[key] = row

    products = []
    for name, group, category in (("ODU", "cODUType", "outdoor_unit"), ("IDU", "cIDUModelType", "indoor_unit")):
        for row in rows(name):
            model, visible = field(row, "MODEL"), number(row, "VISIBLE")
            code = number(row, "TYPE_" + name)
            if name == "IDU" and visible == 0 and code is None:
                continue
            if not model or type(visible) is not int or type(code) is not int or (group, code) not in codes:
                raise CatalogError(f"{name} 모델명, 표시 여부 또는 종류 코드가 잘못됨 ({model})")
            t = codes[group, code]
            location = field(row, "LOCATION")
            if name == "IDU" and not re.fullmatch(r"/[0-9]+(?:/[0-9]+)*/?", location):
                raise CatalogError(f"{model}의 지역 코드가 올바르지 않음")
            specs = {k: number(row, k) for k in (
                "HZ", "REFRIGERANT", "TYPE_RUNNING", "NUM_IDU", "MODEL_HP", "NOMINAL_CAPACITY",
                "MIN_COMBI_POWERRATE", "MAX_COMBI_POWERRATE", "HEATING_CAPACITY", "RATED_POWER",
                "FLA", "AIRFLOW_RATED_HIGH")}
            if visible == 1 and any(type(specs[k]) is not int for k in ("HZ", "REFRIGERANT", "TYPE_RUNNING")):
                raise CatalogError(f"{model}의 주파수, 냉매 또는 운전 코드가 잘못됨")
            nominal = specs["NOMINAL_CAPACITY"]
            # 추출 과정에서 소수 한 자리의 공칭 용량이 한 표현 단위만큼 달라질 수 있다.
            if isinstance(nominal, float) and abs(nominal - round(nominal, 1)) <= math.ulp(nominal):
                specs["NOMINAL_CAPACITY"] = round(nominal, 1)
            specs.update(ID=field(row, "ID"), POWER_SUPPLY=field(row, "POWER_SUPPLY"))
            products.append(dict(model=model, product_name=field(row, "DESCRIPTION"), category=category,
                                 visible=visible, specs=specs, location_codes=[int(c) for c in location.split("/") if c],
                                 type=dict(code=code, name=field(t, "CODE_NAME"), name_kor=field(t, "CODE_NAME_KOR"),
                                           region=number(t, "REGION")),
                                 parts={"modules": [s.strip() for s in field(row, "COMBINATION").split(",")]}))
    return {"products": products}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("series_dir", type=Path)
    p.add_argument("outdoor_json", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--verified-type-codes", action="append", default=[],
                   help="LATS에서 SHD를 열고 System Check를 통과한 실외기 종류 코드. 반복하거나 쉼표로 나눈다")
    p.add_argument("--domestic", type=Path, help="국내 민수 모델을 더할 LATS DB 전체 추출본(LATS_products_MultiV.json)")
    args = p.parse_args(argv)
    try:
        verified = {int(s) for item in args.verified_type_codes for s in item.split(",") if s.strip()}
    except ValueError:
        print("카탈로그를 만들지 못함: --verified-type-codes는 숫자여야 함", file=sys.stderr)
        return 1
    try:
        source = args.outdoor_json
        if source.is_dir():
            source = source / "LATS_MultiV.json"
        inputs = [source, *args.series_dir.glob("lats-1.9.14.0-models-*.json")]
        if args.domestic:
            inputs.append(args.domestic)
        if args.output.exists() and any(args.output.samefile(p) for p in inputs):
            raise CatalogError("원본과 출력 경로가 같음")
        outdoor_json = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(outdoor_json, dict):
            raise CatalogError("실외기 목록이 객체가 아님")
        if "tables" in outdoor_json:
            if args.domestic or "products" in outdoor_json or not isinstance(outdoor_json["tables"], dict):
                raise CatalogError("전체 추출본은 제품 목록과 함께 사용할 수 없음")
            domestic = _table_products(outdoor_json["tables"])
            outdoor_json = {"products": [r for r in domestic["products"] if r["category"] == "outdoor_unit"]}
        else:
            domestic = json.loads(args.domestic.read_text(encoding="utf-8")) if args.domestic is not None else None
            if isinstance(domestic, dict) and "tables" in domestic:
                raise CatalogError("전체 추출본은 --domestic 대신 실외기 목록 자리에 지정해야 함")
        if args.domestic is not None and domestic is None:        # 파일 내용이 null이어도 옵션을 준 것이다
            raise CatalogError("국내 모델 파일(--domestic) 최상위가 객체가 아님(null)")
        report: list[str] = []
        catalog = build(args.series_dir, outdoor_json, verified, domestic, report)
    except (CatalogError, OSError, ValueError) as e:
        print(f"카탈로그를 만들지 못함: {e}", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    for line in report:
        print(line)
    models = catalog["models"]
    added = sum(not m["suggest"] or m.get("shdDraft", False) for m in models)
    print(f"실외기 {sum(m['kind'] == 'OUTDOOR_UNIT' for m in models)}개, "
          f"실내기 {sum(m['kind'] == 'INDOOR_UNIT' for m in models)}개를 {args.output}에 씀 (새로 더한 항목 {added}개)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
