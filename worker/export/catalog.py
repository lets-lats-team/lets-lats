"""SHD 출력용 모델 카탈로그 엄격 로더와 스냅샷 모델 재검사(PR 15, 기능 명세 F-07)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import JobError
from . import shd_tree
from .shd_tree import PROGRAM_VERSION, SnapshotError

CATALOG_PATH = Path(__file__).resolve().parents[2] / "catalog" / "lats-1.9.14.0-models.json"
ALLOWED_KINDS = ("OUTDOOR_UNIT", "INDOOR_UNIT")


@dataclass(frozen=True)
class ExportCatalog:
    """출력 직전 모델과 버전과 계열을 대조하는 카탈로그."""

    lats_version: str
    series_by_key: dict[tuple[str, str], str]

    def has(self, model: str, kind: str) -> bool:
        return (model, kind) in self.series_by_key

    def series_of(self, model: str, kind: str) -> str | None:
        return self.series_by_key.get((model, kind))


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

    default_series = raw.get("series")
    if default_series is not None and (not isinstance(default_series, str) or not default_series.strip()):
        raise RuntimeError(f"카탈로그 최상위 series가 올바르지 않음: {target}")

    models = raw.get("models")
    if not isinstance(models, list) or not models:
        raise RuntimeError(f"카탈로그 models가 비어 있음: {target}")

    series_by_key: dict[tuple[str, str], str] = {}
    for idx, entry in enumerate(models):
        if not isinstance(entry, dict):
            raise RuntimeError(f"카탈로그 models[{idx}]가 객체가 아님: {target}")
        model = entry.get("model")
        kind = entry.get("kind")
        if not isinstance(model, str) or not model.strip() or model != model.strip():
            raise RuntimeError(f"카탈로그 models[{idx}].model이 올바르지 않음({model!r}): {target}")
        if kind not in ALLOWED_KINDS:
            raise RuntimeError(f"카탈로그 models[{idx}].kind가 올바르지 않음({kind!r}): {target}")
        series = entry["series"] if "series" in entry else default_series
        if not isinstance(series, str) or not series.strip():
            raise RuntimeError(f"카탈로그 models[{idx}]의 series가 비어 있음: {target}")
        key = (model, kind)
        if key in series_by_key:
            raise RuntimeError(f"카탈로그 models[{idx}]에 중복 항목이 있음({model!r}, {kind!r}): {target}")
        series_by_key[key] = series

    catalog = ExportCatalog(lats_version=lats_version, series_by_key=series_by_key)
    _cache[target] = (st.st_mtime_ns, st.st_size, catalog)
    return catalog


def _check_model(catalog: ExportCatalog, value: Any, kind: str, path: str) -> str:
    if value is None or value == "":
        raise JobError("SHD_MODEL_UNSUPPORTED", f"{path}: 모델명이 비어 있음")
    if not isinstance(value, str):
        raise SnapshotError(f"{path}: 모델명은 문자열이어야 함 ({value!r})")
    series = catalog.series_of(value, kind)
    if series is None:
        raise JobError("SHD_MODEL_UNSUPPORTED", f"{path}: 카탈로그에 없거나 종류({kind})가 다른 모델 ({value})")
    return series


def validate_snapshot_models(snapshot: Any, catalog: ExportCatalog) -> None:
    """스냅샷의 모든 실외기와 실내기 모델이 카탈로그에 정확히 있고 같은 제품 계열인지 검사한다.

    build_tree보다 먼저 호출해 앞뒤 공백이 붙은 모델명이 strip으로 통과하지 않게 막는다(Catalog.java와 같은 기준).
    """
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("outdoor"), dict):
        raise SnapshotError("스냅샷과 outdoor는 객체여야 함")

    used_series = {_check_model(catalog, snapshot["outdoor"].get("model"), "OUTDOOR_UNIT", "outdoor.model")}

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
            used_series.add(_check_model(catalog, node.get("model"), "INDOOR_UNIT", f"{path}.model"))
        else:
            raise SnapshotError(f"{path}: type은 BRANCH나 INDOOR여야 함 ({kind!r})")

    walk(snapshot.get("root"), "root", 1)
    if len(used_series) > 1:
        raise JobError("SHD_MODEL_UNSUPPORTED", f"한 계통에 여러 제품 계열이 섞임 ({sorted(used_series)})")
