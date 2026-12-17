"""LG 모델 후보 추천(S9). 카탈로그 낱말 겹침과 용량 범위로 후보를 고른다."""
from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

from .cad_text import ScheduleRow

logger = logging.getLogger(__name__)

CATALOG_PATH = Path(__file__).resolve().parent.parent / "catalog" / "lats-1.9.14.0-models.json"
MAX_RATIO = 1.25
_EXCLUDED_INDOOR_TYPE_NAMES = ("EEV KIT", "시스템 보일러")

_HYPHEN_NUM_LETTER = re.compile(r"(\d)-([a-z])")
_TOKEN_SPLIT = re.compile(r"[^a-z0-9가-힣]+")
# 시리즈 순서가 정렬 순서다. MULTI V i를 먼저 두고 용량이 같으면 종류 코드가 작은 쪽(프리미엄)이 앞이라 기존 후보가 그대로 남는다
_SERIES_ORDER = ("MULTI V i (프리미엄)", "SUPER 5", "MULTI V S", "GHP", "GHP HYBRID", "SUPER IV GEO", "SUPER II GEO")
_HP_TEXT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:HP|마력)\b", re.I)

_catalog: list[dict] | None = None
_catalog_warned = False
_indoor_index: dict | None = None


def _norm_kind(kind: str | None) -> str | None:
    if not kind:
        return None
    up = str(kind).strip().upper()
    if up in ("OUTDOOR_UNIT", "OUTDOOR"):
        return "OUTDOOR_UNIT"
    if up in ("INDOOR_UNIT", "INDOOR"):
        return "INDOOR_UNIT"
    return None


def _norm_model(model: str | None) -> str:
    if not model:
        return ""
    return re.sub(r"[\s-]+", "", model).upper()


def _tokenize(text: str) -> list[str]:
    """문자를 소문자 낱말로 나눈다. 숫자와 영문 사이 하이픈은 붙이고 끝의 '형'은 뗀다."""
    s = _HYPHEN_NUM_LETTER.sub(r"\1\2", text.lower())
    out: list[str] = []
    for raw in _TOKEN_SPLIT.split(s):
        if len(raw) < 2 or raw.isdigit():
            continue
        tok = raw[:-1] if len(raw) >= 3 and raw.endswith("형") else raw
        if len(tok) >= 2 and tok not in out:
            out.append(tok)
    return out


def _strip_modifier(text: str) -> str:
    """하이픈 뒤 일반 부가 표기(예: '- 일반')만 떼어 본래 형식 낱말을 남긴다."""
    return re.split(r"\s+-\s+", text, maxsplit=1)[0]


def _load_catalog() -> list[dict]:
    """카탈로그 JSON을 한 번만 읽는다. 파일이 없으면 경고를 한 번 남기고 빈 목록을 쓴다."""
    global _catalog, _catalog_warned, _indoor_index
    if _catalog is not None:
        return _catalog
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        models = raw.get("models", []) if isinstance(raw, dict) else []
        _catalog = [m for m in models if isinstance(m, dict) and "model" in m and "kind" in m and "coolingKw" in m]
    except Exception as exc:  # noqa: BLE001
        if not _catalog_warned:
            logger.warning("카탈로그 파일을 읽지 못함: %s (%s)", CATALOG_PATH, exc)
            _catalog_warned = True
        _catalog = []
    _indoor_index = None
    return _catalog


def _suggestable() -> list[dict]:
    """후보 제안에 쓰는 항목. suggest 값이 없으면 참으로 본다(값을 안 적은 작은 시험 목록을 그대로 쓰려는 것이다)."""
    return [m for m in _load_catalog() if m.get("suggest", True)]


def _is_excluded_indoor(item: dict) -> bool:
    tname = str(item.get("typeName") or "").strip().upper()
    return any(ex.upper() == tname for ex in _EXCLUDED_INDOOR_TYPE_NAMES)


def _get_indoor_index(models: list[dict]) -> dict:
    """카탈로그 실내기 typeName과 name에서 형식별 낱말 집합과 IDF 가중치를 만든다."""
    global _indoor_index
    if _indoor_index is not None:
        return _indoor_index

    groups: dict[int, list[dict]] = defaultdict(list)
    for m in models:
        if m.get("kind") == "INDOOR_UNIT" and not _is_excluded_indoor(m):
            groups[int(m.get("typeCode", -1))].append(m)

    cleaned_tokens: dict[int, set[str]] = {}
    for tc, items in groups.items():
        tname_raw = str(items[0].get("typeName") or "")
        tname_outside = re.sub(r"\([^)]*\)", " ", tname_raw)
        name_outside_sets = [
            set(_tokenize(re.sub(r"\([^)]*\)", " ", _strip_modifier(str(it.get("name") or "")))))
            for it in items
        ]
        common_outside = set.intersection(*name_outside_sets) if name_outside_sets else set()
        tname_atoms = set(_tokenize(tname_outside))
        # typeName에 괄호 표기가 있는 형식은 같은 형식의 name 괄호 낱말도 함께 쓴다
        paren_tokens: set[str] = set()
        if "(" in tname_raw:
            paren_tokens.update(_tokenize(tname_raw))
            for it in items:
                for p in re.findall(r"\(([^)]*)\)", str(it.get("name") or "")):
                    paren_tokens.update(_tokenize(p))

        atoms = set(common_outside) | paren_tokens
        final: set[str] = set()
        for tok in tname_atoms:
            parts = [a for a in common_outside if a != tok and a in tok]
            if parts and sum(len(a) for a in parts) >= len(tok) - 1:
                final.update(parts)
            else:
                final.add(tok)
        final.update(atoms)
        cleaned_tokens[tc] = final

    # 전체 카탈로그(괄호 포함) 기준 문서 빈도(DF)를 세어 공통 수식어(매립, 천장, 카세트 등)의 IDF를 낮춘다
    df: Counter[str] = Counter()
    all_doc_tokens: dict[int, set[str]] = {}
    for tc, items in groups.items():
        full = set(cleaned_tokens[tc])
        for it in items:
            full.update(_tokenize(_strip_modifier(str(it.get("name") or ""))))
        all_doc_tokens[tc] = full
        for tok in full:
            df[tok] += 1

    n_groups = max(len(groups), 1)
    idf = {tok: math.log((n_groups + 1) / (cnt + 1)) + 1.0 for tok, cnt in df.items()}
    _indoor_index = {
        "groups": groups,
        "tokens": cleaned_tokens,
        "idf": idf,
        "df": df,
    }
    return _indoor_index


def _token_in_query(tok: str, q_tokens: set[str], q_compact: str) -> bool:
    if tok in q_tokens:
        return True
    if len(tok) < 2:
        return False
    # 영숫자 낱말은 숫자 경계를 확인해 14way가 4way에 잘못 걸리지 않게 한다
    if tok.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(tok) + r"(?![a-z0-9])", q_compact) is not None
    return tok in q_compact


def _match_indoor_type(type_text: str | None, index: dict) -> int | None:
    """카탈로그 형식 이름과 같으면 그 형식, 아니면 낱말 겹침으로 실내기 형식을 고른다. 뚜렷하게 하나로 모이지 않으면 None이다."""
    if not type_text or not type_text.strip():
        return None
    for tc, items in index["groups"].items():
        if _norm_model(items[0].get("typeName")) == _norm_model(type_text):
            return tc
    q_norm = _HYPHEN_NUM_LETTER.sub(r"\1\2", type_text.lower())
    q_tokens = set(_tokenize(type_text))
    q_compact = re.sub(r"\s+", "", q_norm)
    if not q_compact:
        return None

    idf: dict[str, float] = index["idf"]
    df: Counter[str] = index["df"]
    type_tokens: dict[int, set[str]] = index["tokens"]

    scored: list[tuple[float, bool, int]] = []
    for tc, toks in type_tokens.items():
        if not toks:
            continue
        matched = {t for t in toks if _token_in_query(t, q_tokens, q_compact)}
        if not matched:
            continue
        match_idf = sum(idf[t] for t in matched)
        total_idf = sum(idf[t] for t in toks)
        max_type_idf = max(idf[t] for t in toks)
        # 이 형식을 대표하는 최고 특이도 낱말(df <= 2)이 하나 이상 겹쳐야 확정 후보가 된다
        has_defining = any(idf[t] >= max_type_idf - 1e-6 and df[t] <= 2 for t in matched)
        score = match_idf * (match_idf / total_idf)
        scored.append((score, has_defining, tc))

    if not scored:
        return None
    scored.sort(key=lambda x: (-x[0], x[2]))
    best_score, best_def, best_tc = scored[0]
    if not best_def:
        return None
    if len(scored) > 1:
        second_score = scored[1][0]
        if second_score > 0 and best_score < second_score * 1.25:
            return None
    return best_tc


def _name_rank(item: dict, type_text: str | None) -> tuple[int, int]:
    """같은 형식 안에서 모델 이름 겹침과 단순성으로 순서를 정한다(일반형이 미니보다 앞)."""
    name = _strip_modifier(str(item.get("name") or ""))
    name_toks = set(_tokenize(name))
    if not type_text:
        return (0, len(name_toks))
    q_norm = _HYPHEN_NUM_LETTER.sub(r"\1\2", type_text.lower())
    q_tokens = set(_tokenize(type_text))
    q_compact = re.sub(r"\s+", "", q_norm)
    matched = sum(1 for t in name_toks if _token_in_query(t, q_tokens, q_compact))
    unmatched = len(name_toks) - matched
    return (-matched, unmatched)


def _capacity_reason(model_val: float, target: float) -> str | None:
    """목표 용량 이상이면서 1.25배 이하인지 검사하고 사유를 돌려준다."""
    tol = max(0.02, 0.005 * target)
    if model_val < target - tol:
        return None
    if model_val > target * MAX_RATIO + 1e-9:
        return None
    return "SAME_CAPACITY" if abs(model_val - target) <= tol else "NEXT_LARGER"


def _candidate_dict(item: dict, reason: str) -> dict:
    return {
        "model": item["model"],
        "name": item.get("name"),
        "coolingKw": item["coolingKw"],
        "reason": reason,
    }


def indoor_type_name(model: str) -> str | None:
    item, _ = _find_exact_model("INDOOR_UNIT", model, _load_catalog())
    return item.get("typeName") if item else None


def _find_exact_model(kind: str, model: str | None, catalog: list[dict]) -> tuple[dict | None, bool]:
    key = _norm_model(model)
    if not key:
        return None, False
    for item in catalog:
        if item.get("kind") != kind:
            continue
        if _norm_model(item.get("model")) == key:
            if kind == "INDOOR_UNIT" and _is_excluded_indoor(item):
                return None, True
            return item, False
    return None, False


def _extract_hp(text: str | None) -> float | None:
    if not text:
        return None
    m = _HP_TEXT.search(text)
    if not m:
        return None
    val = float(m.group(1))
    return val if val > 0 else None


def _series_scope(*texts: str | None) -> set[str]:
    """모델명과 형식 글자에서 용량 검색 대상 시리즈를 좁힌다(GHP와 GEO를 함께 쓰면 합친다)."""
    text = " ".join(t for t in texts if t).casefold()
    scope: set[str] = set()
    if "ghp" in text or "가스" in text:
        scope |= {"GHP", "GHP HYBRID"}
    if "geo" in text or "지열" in text:
        scope |= {"SUPER IV GEO", "SUPER II GEO"}
    return scope or {"MULTI V i (프리미엄)", "MULTI V i", "SUPER 5", "MULTI V S"}


def _series_rank(m: dict) -> int:
    series = m.get("series")
    if series == "MULTI V i":
        return 0
    return _SERIES_ORDER.index(series) if series in _SERIES_ORDER else len(_SERIES_ORDER)


def _compatible(m: dict, row: ScheduleRow | None) -> bool:
    if not row:
        return True
    if row.ambiguous or (row.power_supply and row.power_supply != m.get("powerSupply")):
        return False
    if row.refrigerant and row.refrigerant != m.get("refrigerant"):
        return False
    if row.heating_kw and (m.get("heatingKw") or 0) < row.heating_kw:
        return False
    if row.cooling_kw and m["coolingKw"] < row.cooling_kw:
        return False
    way = re.search(r"([124])\s*-?\s*(?:WAY|방향)", row.type_text or "", re.I)
    if way and not re.search(way[1] + r"\s*-?\s*(?:WAY|방향)", m["name"] + " " + m["typeName"], re.I):
        return False
    return True


def candidates(
    kind: str,
    type_text: str | None,
    cooling_kw: float | None,
    limit: int = 3,
    *,
    model: str | None = None,
    hp: float | None = None,
    requirements: ScheduleRow | None = None,
) -> list[dict]:
    """카탈로그에서 같은 종류와 형식의 용량 후보를 골라 돌려준다."""
    norm_kind = _norm_kind(kind)
    if norm_kind is None or limit <= 0:
        return []
    catalog = _load_catalog()
    if not catalog:
        return []

    exact, excluded_exact = _find_exact_model(norm_kind, model, catalog)
    if excluded_exact:
        return []
    if model and exact is None:
        return []
    if exact is None:
        exact, excluded_exact = _find_exact_model(norm_kind, type_text, catalog)
        if excluded_exact:
            return []
    if exact is not None:
        return [_candidate_dict(exact, "EXACT_MODEL")]

    if norm_kind == "OUTDOOR_UNIT":
        scope = _series_scope(model, type_text)
        outdoors = [m for m in _suggestable() if m.get("kind") == "OUTDOOR_UNIT" and m.get("series") in scope
                    and ("GEO" not in m["typeName"].upper() or "SUPER IV GEO" in scope)
                    and "냉방전용" not in m["typeName"].replace(" ", "")
                    and _compatible(m, requirements)]
        if cooling_kw is not None and math.isfinite(cooling_kw) and cooling_kw > 0:
            ranked = []
            for m in outdoors:
                reason = _capacity_reason(float(m["coolingKw"]), float(cooling_kw))
                if reason is not None:
                    ranked.append((0 if reason == "SAME_CAPACITY" else 1, (bool(m.get("shdDraft")), _series_rank(m)), float(m["coolingKw"]), m["typeCode"], m["model"], m, reason))
            ranked.sort(key=lambda x: x[:5])
            return [_candidate_dict(m, r) for _, _, _, _, _, m, r in ranked[:limit]]
        # kW가 없고 마력(HP)만 있을 때 카탈로그 hp로 고른다
        target_hp = hp if (hp is not None and math.isfinite(hp) and hp > 0) else _extract_hp(type_text)
        if target_hp is None:
            return []
        ranked = []
        for m in outdoors:
            m_hp = m.get("hp")
            if m_hp is None:
                continue
            reason = _capacity_reason(float(m_hp), float(target_hp))
            if reason is not None:
                ranked.append((0 if reason == "SAME_CAPACITY" else 1, (bool(m.get("shdDraft")), _series_rank(m)), float(m_hp), m["typeCode"], m["model"], m, reason))
        ranked.sort(key=lambda x: x[:5])
        return [_candidate_dict(m, r) for _, _, _, _, _, m, r in ranked[:limit]]

    # 실내기: 용량이 없으면 후보를 낼 수 없다
    if cooling_kw is None or not math.isfinite(cooling_kw) or cooling_kw <= 0:
        return []

    index = _get_indoor_index(_suggestable())
    matched_tc = _match_indoor_type(type_text, index)
    if matched_tc is not None:
        ranked = []
        for m in index["groups"][matched_tc]:
            if not _compatible(m, requirements):
                continue
            reason = _capacity_reason(float(m["coolingKw"]), float(cooling_kw))
            if reason is not None:
                nrank = (bool(m.get("shdDraft")), _name_rank(m, type_text))
                ranked.append((0 if reason == "SAME_CAPACITY" else 1, float(m["coolingKw"]), nrank, m["model"], m, reason))
        ranked.sort(key=lambda x: x[:4])
        return [_candidate_dict(m, r) for _, _, _, _, m, r in ranked[:limit]]

    # 형식을 못 정해도 용량을 알면 카탈로그 형식별로 하나씩 TYPE_UNKNOWN 후보를 낸다(limit 미적용)
    per_type: list[tuple[int, float, int, dict]] = []
    for tc, items in sorted(index["groups"].items()):
        best = None
        for m in items:
            if not _compatible(m, requirements):
                continue
            reason = _capacity_reason(float(m["coolingKw"]), float(cooling_kw))
            if reason is None:
                continue
            nrank = (bool(m.get("shdDraft")), _name_rank(m, None))
            key = (0 if reason == "SAME_CAPACITY" else 1, float(m["coolingKw"]), nrank, m["model"])
            if best is None or key < best[0]:
                best = (key, m)
        if best is not None:
            key, m = best
            per_type.append((key[0], key[1], tc, m))
    per_type.sort(key=lambda x: (x[0], x[1], x[2]))
    return [_candidate_dict(m, "TYPE_UNKNOWN") for _, _, _, m in per_type]


def indoor_types() -> list[str]:
    """카탈로그의 실내기 형식 이름. L4가 이 가운데서 고른다."""
    names = (m.get("typeName") for m in _suggestable() if m["kind"] == "INDOOR_UNIT" and not _is_excluded_indoor(m))
    return list(dict.fromkeys(n for n in names if n))


def _rows_conflict(rows: list[ScheduleRow]) -> bool:
    """같은 모델의 일람표 행들 사이에 용량이나 종류, 형식이 엇갈리는지 확인한다."""
    kinds = {r.kind for r in rows if r.kind is not None}
    if len(kinds) > 1:
        return True
    caps = [r.cooling_kw for r in rows if r.cooling_kw is not None]
    if len(caps) > 1:
        base = caps[0]
        tol = max(0.02, 0.005 * base)
        if any(abs(c - base) > tol for c in caps[1:]):
            return True
    types = {_norm_model(r.type_text) for r in rows if r.type_text and r.type_text.strip()}
    return len(types) > 1 or any(len({getattr(r, field) for r in rows if getattr(r, field) is not None}) > 1
                                for field in ("heating_kw", "power_supply", "refrigerant"))


def for_unit(
    kind: str,
    model: str | None,
    schedule: list[ScheduleRow],
    capacity_kw: float | None = None,
    *, plan_row: ScheduleRow | None = None,
) -> dict:
    """도면 모델명으로 일람표 행을 찾아 용량과 형식, LG 모델 후보를 돌려준다."""
    norm_kind = _norm_kind(kind)
    if plan_row and not model:
        model = plan_row.model
    target_key = _norm_model(model)
    matched_rows = [
        r for r in (schedule or [])
        if target_key and _norm_model(r.model) == target_key
    ]

    if plan_row and target_key and _norm_model(plan_row.model) != target_key:
        if _norm_model(plan_row.model) and not matched_rows:
            return {"capacityKw": None, "typeText": None, "candidates": []}
        plan_row = None
    if plan_row and plan_row not in matched_rows:
        matched_rows.append(plan_row)
    if matched_rows and _rows_conflict(matched_rows):
        return {"capacityKw": None, "typeText": None, "candidates": []}

    # 요청한 종류와 일람표 행의 종류가 엇갈리면 채우지 않는다
    if matched_rows and norm_kind is not None:
        row_kinds = {r.kind for r in matched_rows if r.kind is not None}
        if row_kinds and norm_kind not in row_kinds:
            return {"capacityKw": None, "typeText": None, "candidates": []}

    sched_cap = next((r.cooling_kw for r in matched_rows if r.cooling_kw is not None), None)
    type_text = next((r.type_text for r in matched_rows if r.type_text), None)

    if sched_cap is not None and capacity_kw is not None:
        tol = max(0.02, 0.005 * sched_cap)
        if abs(sched_cap - capacity_kw) > tol:
            return {"capacityKw": None, "typeText": None, "candidates": []}
    eff_cap = sched_cap if sched_cap is not None else capacity_kw

    row = plan_row or (matched_rows[0] if matched_rows else None)
    if row and len(matched_rows) > 1:
        # 같은 모델의 일람표에서 전원과 냉매가 다른 행에 적힌 경우가 있다.
        row = replace(row, cooling_kw=sched_cap, type_text=type_text,
                      power_supply=next((r.power_supply for r in matched_rows if r.power_supply), None),
                      refrigerant=next((r.refrigerant for r in matched_rows if r.refrigerant), None),
                      heating_kw=next((r.heating_kw for r in matched_rows if r.heating_kw is not None), None),
                      ambiguous=any(r.ambiguous for r in matched_rows))
    cands = candidates(norm_kind or "", type_text, eff_cap, model=model, requirements=row)
    # 지정 모델의 용량 차이가 크면 일람표 규격을 남겨 담당자가 대조할 수 있게 한다.
    if eff_cap and cands and cands[0]["reason"] == "EXACT_MODEL" and abs(cands[0]["coolingKw"] - eff_cap) > 0.05 * eff_cap:
        cands = []
    return {
        "capacityKw": eff_cap,
        "typeText": type_text,
        "candidates": cands,
        "row": row,
    }
