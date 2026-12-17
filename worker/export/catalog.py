"""SHD 출력용 모델 카탈로그 엄격 로더와 스냅샷 모델 재검사(PR 15, 기능 명세 F-07)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import JobError
from . import shd_tree
from .shd_tree import PROGRAM_VERSION, SnapshotError

CATALOG_PATH = Path(__file__).resolve().parents[2] / "catalog" / "lats-1.9.14.0-models.json"
ALLOWED_KINDS = ("OUTDOOR_UNIT", "INDOOR_UNIT")


@dataclass(frozen=True)
class OutdoorShd:
    """실외기 한 모델의 SHD 값. series는 LATS 시리즈, verified는 그 종류 코드를 LATS에서 열어 System Check까지 마쳤는지다."""

    series: str
    combination: str
    type_code: int
    unit_id: str
    verified: bool


@dataclass(frozen=True)
class ExportCatalog:
    """출력 직전 모델과 버전을 대조하고 실외기의 SHD 값을 내주는 카탈로그."""

    lats_version: str
    keys: frozenset[tuple[str, str]]
    outdoors: dict[str, OutdoorShd]
    indoors: dict[str, bool]        # 실내기 모델명 → LATS에서 SHD를 열어 확인했는지
    ratings: dict[tuple[str, str], dict]

    drafts: frozenset[tuple[str, str]] = frozenset()

    def has(self, model: str, kind: str) -> bool:
        return (model, kind) in self.keys

    def build_kwargs(self, outdoor_model: str) -> dict:
        """워커와 골격 시험에 같은 실외기 정보와 모델별 정격값을 넘긴다."""
        o = self.outdoors[outdoor_model]
        return {"outdoor_combination": o.combination, "outdoor_unit_id": o.unit_id, "type_code": o.type_code,
                "ratings": self.ratings}


# 성공한 카탈로그만 파일 메타데이터(수정 시각, 크기)와 함께 캐시한다. 실패는 캐시하지 않는다.
_cache: dict[Path, tuple[int, int, ExportCatalog]] = {}


def load_export_catalog(path: Path | None = None) -> ExportCatalog:
    """카탈로그 JSON을 엄격하게 읽는다. 파일 누락이나 형식 오류는 배포 오류로 보고 JobError를 내지 않는다."""
    target = (CATALOG_PATH if path is None else Path(path)).resolve()
    st = target.stat()
    cached = _cache.get(target)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]

    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise RuntimeError(f"카탈로그 최상위가 객체가 아님: {target}")

    lats_version = raw.get("latsVersion")
    if not isinstance(lats_version, str) or not lats_version.strip():
        raise RuntimeError(f"카탈로그 latsVersion이 비어 있음: {target}")
    if lats_version != PROGRAM_VERSION:
        raise RuntimeError(f"카탈로그 버전({lats_version})이 워커 지원 버전({PROGRAM_VERSION})과 다름: {target}")

    models = raw.get("models")
    if not isinstance(models, list) or not models:
        raise RuntimeError(f"카탈로그 models가 비어 있음: {target}")

    keys: set[tuple[str, str]] = set()
    outdoors: dict[str, OutdoorShd] = {}
    indoors: dict[str, bool] = {}
    drafts = set()
    ratings = {}
    for idx, entry in enumerate(models):
        if not isinstance(entry, dict):
            raise RuntimeError(f"카탈로그 models[{idx}]가 객체가 아님: {target}")
        model = entry.get("model")
        kind = entry.get("kind")
        if not isinstance(model, str) or not model.strip() or model != model.strip():
            raise RuntimeError(f"카탈로그 models[{idx}].model이 올바르지 않음({model!r}): {target}")
        if kind not in ALLOWED_KINDS:
            raise RuntimeError(f"카탈로그 models[{idx}].kind가 올바르지 않음({kind!r}): {target}")
        key = (model, kind)
        if key in keys:
            raise RuntimeError(f"카탈로그 models[{idx}]에 중복 항목이 있음({model!r}, {kind!r}): {target}")
        keys.add(key)
        if kind == "OUTDOOR_UNIT":
            outdoors[model] = _outdoor_shd(entry, f"models[{idx}]", target)
        elif not isinstance(entry.get("shdVerified"), bool):
            raise RuntimeError(f"카탈로그 models[{idx}].shdVerified가 올바르지 않음: {target}")
        else:
            indoors[model] = entry["shdVerified"]
        if "shdSpecs" in entry:
            ratings[key] = model_ratings(entry, f"models[{idx}].shdSpecs")

        if "shdDraft" in entry:
            if entry["shdDraft"] is not True or entry["shdVerified"] or key not in ratings:
                raise RuntimeError(f"카탈로그 models[{idx}]의 초안 출력 조건이 올바르지 않음: {target}")
            drafts.add(key)

    catalog = ExportCatalog(lats_version=lats_version, keys=frozenset(keys), outdoors=outdoors, indoors=indoors,
                            ratings=ratings, drafts=frozenset(drafts))
    _cache[target] = (st.st_mtime_ns, st.st_size, catalog)
    return catalog


def model_ratings(entry: dict, where: str) -> dict:
    """카탈로그를 만들 때와 읽을 때 같은 기준으로 한 모델의 정격값 전체를 검사한다."""
    specs = entry["shdSpecs"]
    indoor = entry["kind"] == "INDOOR_UNIT"
    fields = {"ratedPowerKw": "m_fRatedPower", "fla": "m_fFLA", "airflow": "m_fAIRFLOW_RATED"} if indoor else {}
    if not isinstance(specs, dict) or specs.keys() != {"hzType", "powerSupply"} | fields.keys():
        raise RuntimeError(f"{where} 항목이 올바르지 않음")
    hz, power = specs.get("hzType"), specs.get("powerSupply")
    if (type(hz) is not int or hz != 1 or power not in ("1/2/220/60", "3/4/380/60")
            or entry.get("powerSupply", power) != power):
        raise RuntimeError(f"{where} 전원 또는 주파수 코드가 올바르지 않음")

    def number(value, name):
        if type(value) not in (float, int) or not 2**-149 <= value <= shd_tree.F32_MAX / 4:
            raise RuntimeError(f"{where}.{name} 값이 올바르지 않음")
        return value

    capacity = number(entry.get("coolingKw"), "coolingKw")
    result = {"m_fNominalCapa": capacity, "m_iHzType": hz, "m_strPower": power}
    if not indoor:
        result["m_fNominalCapaForBTU"] = capacity * 3.41214
    for key, field in fields.items():
        result[field] = number(specs[key], key)
    return result


def _outdoor_shd(entry: dict, where: str, target: Path) -> OutdoorShd:
    series, combination, unit_id = entry.get("series"), entry.get("combination"), entry.get("shdUnitId")
    type_code, verified = entry.get("typeCode"), entry.get("shdVerified")
    if not isinstance(series, str) or not series.strip():
        raise RuntimeError(f"카탈로그 {where}.series가 올바르지 않음: {target}")
    if not isinstance(combination, str) or any(not part.strip() for part in combination.split(",")):
        raise RuntimeError(f"카탈로그 {where}.combination이 올바르지 않음: {target}")
    if not isinstance(type_code, int) or isinstance(type_code, bool) or not -2**31 <= type_code < 2**31:
        raise RuntimeError(f"카탈로그 {where}.typeCode가 올바르지 않음: {target}")
    if not isinstance(unit_id, str) or not re.fullmatch(r"(MODU|DODU)_[0-9]+", unit_id):
        raise RuntimeError(f"카탈로그 {where}.shdUnitId가 올바르지 않음: {target}")
    if not isinstance(verified, bool):
        raise RuntimeError(f"카탈로그 {where}.shdVerified가 올바르지 않음: {target}")
    if verified and not unit_id.startswith("MODU_"):
        # DODU_ 실외기의 SHD ID 규칙은 아직 확인하지 않았다. 확인한 종류로 열어 두면 잘못된 ID로 SHD가 만들어진다
        raise RuntimeError(f"카탈로그 {where}: DODU_ 실외기를 확인한 것으로 표시할 수 없음({unit_id}): {target}")
    return OutdoorShd(series, combination, type_code, unit_id, verified)


def _check_model(catalog: ExportCatalog, value: Any, kind: str, path: str, acknowledged: bool) -> None:
    if value is None or value == "":
        raise JobError("SHD_MODEL_UNSUPPORTED", f"{path}: 모델명이 비어 있음")
    if not isinstance(value, str):
        raise SnapshotError(f"{path}: 모델명은 문자열이어야 함 ({value!r})")
    if not catalog.has(value, kind):
        raise JobError("SHD_MODEL_UNSUPPORTED", f"{path}: 카탈로그에 없거나 종류({kind})가 다른 모델 ({value})")
    if acknowledged and (value, kind) in catalog.drafts:
        return
    if kind == "OUTDOOR_UNIT" and not catalog.outdoors[value].verified:
        raise JobError("SHD_MODEL_UNSUPPORTED",
                       f"{path}: {value}의 종류(typeCode {catalog.outdoors[value].type_code}, {catalog.outdoors[value].series})는 "
                       "아직 LATS에서 확인하지 않아 SHD로 만들 수 없음")
    if kind == "INDOOR_UNIT" and not catalog.indoors[value]:
        raise JobError("SHD_MODEL_UNSUPPORTED", f"{path}: 실내기 {value}는 아직 LATS에서 확인하지 않아 SHD로 만들 수 없음")


def validate_snapshot_models(snapshot: Any, catalog: ExportCatalog) -> None:
    """스냅샷의 모든 실외기와 실내기 모델이 카탈로그에 정확히 있고 LATS에서 확인했는지 검사한다.

    build_tree보다 먼저 호출해 앞뒤 공백이 붙은 모델명이 strip으로 통과하지 않게 막는다(Catalog.java와 같은 기준).
    """
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("outdoor"), dict):
        raise SnapshotError("스냅샷과 outdoor는 객체여야 함")

    acknowledged = snapshot.get("draftAcknowledged") is True
    _check_model(catalog, snapshot["outdoor"].get("model"), "OUTDOOR_UNIT", "outdoor.model", acknowledged)

    def walk(node: Any, path: str, level: int) -> None:
        if not isinstance(node, dict):
            raise SnapshotError(f"{path}: 노드가 없음 (모든 실내기는 배관으로 실외기에 이어져야 함)")
        if level + 1 > shd_tree.MAX_DEPTH:
            raise SnapshotError(f"{path}: 트리가 너무 깊음 (역읽기 한도 {shd_tree.MAX_DEPTH}단)")
        kind = node.get("type")
        children = node.get("children", [])
        if not isinstance(children, list):
            raise SnapshotError(f"{path}.children: 목록이어야 함 ({children!r})")
        if kind == "BRANCH":
            for k, child in enumerate(children):
                walk(child, f"{path}.children[{k}]", level + 1)
        elif kind == "INDOOR":
            if children:
                raise SnapshotError(f"{path}: 실내기 아래에 다른 장비를 둘 수 없음")
            _check_model(catalog, node.get("model"), "INDOOR_UNIT", f"{path}.model", acknowledged)
        else:
            raise SnapshotError(f"{path}: type은 BRANCH나 INDOOR여야 함 ({kind!r})")

    walk(snapshot.get("root"), "root", 1)
