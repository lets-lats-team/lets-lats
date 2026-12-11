"""정리본 시리즈 파일과 LATS DB 실외기 목록으로 catalog/lats-1.9.14.0-models.json을 만든다.

사용: python worker/scripts/build_catalog.py <시리즈 폴더> <LATS_outdoor_units.json> <출력 경로>
        --verified-type-codes 147,150
원본 자료는 저장소에 넣지 않는다. 입력이 규칙에 어긋나면 파일을 쓰지 않고 한국어 메시지와 함께 1로 끝난다.

규칙
- 실내기는 시리즈 파일마다 같아야 하며 한 번만 넣는다(series 키 없음). 모델명이 "-"인 줄은 뺀다.
- kind가 OUTDOOR_UNIT_FLEXIBLE_COMBINATION인 항목(비표준 조합)은 넣지 않는다.
- 실외기에는 series, shdUnitId(LATS DB에서 모델명과 typeCode가 같은 행의 specs.ID), shdVerified를 더한다.
- 순서는 종류(실내기, 실외기), 시리즈 순서, 모델명이다.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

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
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def _unit_ids(outdoor_json: dict) -> dict[tuple[str, int], list[str | None]]:
    """모델명과 종류 코드가 같은 DB 행마다 ID를 모은다. ID가 없는 행도 한 행으로 센다."""
    ids: dict[tuple[str, int], list[str | None]] = {}
    for row in outdoor_json.get("products", []):
        code = (row.get("type") or {}).get("code")
        if isinstance(code, int):
            ids.setdefault((row.get("model"), code), []).append((row.get("specs") or {}).get("ID") or None)
    return ids


def build(series_dir: Path, outdoor_json: dict, verified: set[int]) -> dict:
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
    # 한 시리즈 안에도 LATS 종류 코드가 여럿이라(MULTI V i 147, 164) LATS에서 열어 본 단위는 종류 코드다
    unknown = verified - {m.get("typeCode") for m in outdoor}
    if unknown:
        raise CatalogError(f"--verified-type-codes가 실외기에 없는 종류 코드임: {sorted(unknown)}")
    ids = _unit_ids(outdoor_json)
    for m in outdoor:
        found = ids.get((m["model"], m.get("typeCode")), [])
        if len(found) != 1 or not found[0]:
            raise CatalogError(f"{m['model']}(typeCode {m.get('typeCode')}): LATS DB 행이 {len(found)}개이거나 ID가 없음(ID가 든 행 하나여야 함)")
        m["shdUnitId"] = found[0]
        m["shdVerified"] = m.get("typeCode") in verified

    entries = (indoor or []) + outdoor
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

    entries.sort(key=lambda m: (KIND_ORDER.index(m["kind"]),
                                SERIES_ORDER.index(m["series"]) if "series" in m else -1, m["model"]))
    return {"latsVersion": LATS_VERSION, "models": entries}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("series_dir", type=Path)
    p.add_argument("outdoor_json", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--verified-type-codes", action="append", default=[],
                   help="LATS에서 SHD를 열고 System Check를 통과한 실외기 종류 코드. 반복하거나 쉼표로 나눈다")
    args = p.parse_args(argv)
    try:
        verified = {int(s) for item in args.verified_type_codes for s in item.split(",") if s.strip()}
    except ValueError:
        print("카탈로그를 만들지 못함: --verified-type-codes는 숫자여야 함", file=sys.stderr)
        return 1
    try:
        outdoor_json = json.loads(args.outdoor_json.read_text(encoding="utf-8"))
        catalog = build(args.series_dir, outdoor_json, verified)
    except CatalogError as e:
        print(f"카탈로그를 만들지 못함: {e}", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"실외기 {sum(m['kind'] == 'OUTDOOR_UNIT' for m in catalog['models'])}개, "
          f"실내기 {sum(m['kind'] == 'INDOOR_UNIT' for m in catalog['models'])}개를 {args.output}에 씀")
    return 0


if __name__ == "__main__":
    sys.exit(main())
