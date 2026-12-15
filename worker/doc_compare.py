"""S5-C 문서 대조: 도면 장비 목록과 L2(내역서), L3(공고문, 시방서) 결과를 비교한다 (AI 설계 11.4, 기능 명세 4.1).

계산만 한다. AI를 부르거나 DB와 파일을 읽지 않는다. PENDING 값만 쓰고 모르면 NOT_COMPARABLE과 이유를 낸다.
모델 코드가 아닌 조건은 비교하지 않는다. '=' 모델 목록은 같은 역할과 문서 안에서만 합친다.
보류 행이나 모델을 모르는 장비로 대수를 확정할 수 없어도 해당 모델의 내역서 대수는 표시한다.
내역서의 한 종류(품명의 실외기, 실내기)에 모델 코드 행이 없고 kW 용량만 있으면 그 종류는 용량별 대수로 비교한다(설계 밖).
종류를 아는 모르는 행과 장비는 같은 종류의 줄만 보류한다. 보류 행은 열 대응이 정상이고 품명으로 종류를 알 때만 그렇다.
양쪽 모두 0대인 줄은 만들지 않는다. 같은 모델인데 도면과 내역서의 종류가 다르면 비교하지 않는다.

units   도면 장비 1대가 한 건. {"key", "kind": OUTDOOR_UNIT|INDOOR_UNIT, "model": str|None, "capacityKw": float|None}
rows    L2 AIResult 목록 (열 대응, 장비가 아닌 행, 보류된 행이 섞여 있음)
rules   [{"role": NOTICE|SPEC, "result": L3 AIResult}]
출력    {"verdict", "kind", "model", "capacityKw", "drawingValue", "documentValue", "unit", "difference"(문서 빼기 도면),
         "unitKeys", "evidence", "reason", "holdCode"}. suggest_piping_mode는 {"value", "evidence"} 또는 None
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from worker.roles.contract import HOLD_PRIORITY, PIPING_MODES, AIResult, normalize_text, normalize_unit
from worker.roles.l2_boq.module import columns_conflict
from worker.roles.l3_spec.checks import normalize_model

COUNT_UNITS = ("대", "EA", "개")        # 대수로 셀 수 있는 내역서 단위. 식, 조, 빈칸은 대수가 아니다
UNIT_KIND = {"outdoor_unit": "OUTDOOR_UNIT", "indoor_unit": "INDOOR_UNIT"}
KIND_NAMES = {"OUTDOOR_UNIT": "실외기", "INDOOR_UNIT": "실내기"}
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-‐‑–—]*")
# 숫자+단위만 이어진 토막(220V, AC220V60HZ, 1PH220V60HZ, 23KW)은 모델이 아니다
_DOT_AFTER = r"[\-‐‑–—]*\.[\-‐‑–—]*[A-Za-z0-9]"
_DOT_BEFORE = r"[A-Za-z0-9][\-‐‑–—]*\.[\-‐‑–—]*$"
_UNIT_NOISE = re.compile(r"(?:AC|DC)?(?:\d+(?:\.\d+)?(?:V|HZ|KW|W|A|HP|PH|KG|MM|M|RT|CMH))+")
# 치수(840x840x204, W840xD840xH204, 1000Lx500W, Ø100x200T)와 KS 규격 번호(KSC8321-2020, KS C IEC 60335-2-40)는
# 토막으로 자르기 전에 지운다. 모델에도 X가 있어(AB-W381X9H) 앞뒤가 영문,숫자에 바로 또는 붙임표나 점을 사이에 두고
# 붙은 곳은 지우지 않는다. KS 번호 뒤에는 4자리 연도만 붙인다 (KSC2000-6 같은 모델은 남긴다).
# 공백은 normalize_text가 한 칸으로 줄이므로 ' ?'로만 받는다 (\s*를 겹쳐 쓰면 되짚기가 크게 늘어난다)
_D = "[‐‑–—-]"
_START, _END = r"(?<![A-Z0-9‐‑–—.-])", r"(?![‐‑–—.-]*[A-Z0-9])"
_NUM = r"[WDHLØ]? ?\d+(?:\.\d+)?(?: ?(?:MM|㎜|CM|M|T|L|W|D|H))?"
_NOT_MODEL = re.compile(
    rf"{_START}{_NUM}(?: ?[X×*] ?{_NUM})+{_END}"
    rf"|{_START}KS ?[A-Z] ?{_D}? ?(?:(?:IEC|ISO) ?{_D}? ?\d{{4,5}}(?: ?{_D} ?\d{{1,3}})*|\d{{4}})"
    rf"(?: ?[‐‑–—:-] ?(?:19|20)\d\d)?{_END}", re.I)


def _value(result: AIResult) -> dict | None:
    """PENDING 결과의 정규화 값. HELD이거나 후보가 없거나 두 모델이 어긋났으면 None."""
    if result.status != "PENDING" or not result.candidates or result.agreed is False:
        return None
    return next(iter(result.candidates.values())).value


def _evidence(result: AIResult) -> list:
    return next(iter(result.candidates.values())).evidence if result.candidates else []


def _num(x: float) -> str:                 # 비교와 같은 소수 6자리까지 보이고 끝의 0은 지운다
    return f"{round(x, 6):.6f}".rstrip("0").rstrip(".")


def _signed(x: float) -> str:
    return ("+" if x >= 0 else "-") + _num(abs(x))


def _line(verdict, kind=None, model=None, drawing=None, document=None, unit=None, difference=None,
          unit_keys=(), evidence=(), reason=None, hold_code=None, capacity=None) -> dict:
    return {"verdict": verdict, "kind": kind, "model": model, "capacityKw": capacity, "drawingValue": drawing,
            "documentValue": document, "unit": unit, "difference": difference, "unitKeys": list(unit_keys),
            "evidence": list(evidence), "reason": reason, "holdCode": hold_code}


def _is_model_code(model: str) -> bool:
    return (len(model) >= 8 and re.search(r"[A-Z]", model) is not None and re.search(r"\d", model) is not None
            and not _UNIT_NOISE.fullmatch(model))


def _model_codes(spec: str) -> set[str] | None:
    """규격 칸의 모델 코드 토막들(영문과 숫자가 섞인 8자 이상). 점으로 앞뒤가 이어져 경계를 모르면 None."""
    found, text = set(), _NOT_MODEL.sub(" ", normalize_text(spec or ""))
    for t in _TOKEN.finditer(text):
        m = normalize_model(t.group())
        if _is_model_code(m):
            # 'AB100CD01.1','AB1.CD100EF01'처럼 점으로 앞뒤가 이어지면 어디까지가 모델인지 모름
            if (re.match(_DOT_AFTER, text[t.end():]) or re.search(_DOT_BEFORE, text[:t.start()])):
                return None
            found.add(m)
    return found


def model_from_spec(spec: str) -> str | None:
    """내역서 규격 칸에서 모델명 하나를 뽑는다. 모델 코드 토막이 정확히 하나일 때만 그것을 모델로 본다.
    없거나 둘 이상이면 None (모델 모름). 'XQ-W381X9H' → 'XQW381X9H', 'XQUW102X9T 1등급 HP 10(냉방29.2)' → 'XQUW102X9T'."""
    found = _model_codes(spec)
    return found.pop() if found and len(found) == 1 else None


_DASHES = "~∼〜～‐‑–—−-"
_KW = r"(?<![A-Za-z0-9.,])(\d+(?:\.\d+)?) ?(?:kW|㎾)(?![A-Za-z])"     # 24kWh, AB12KWX 같은 토막은 아니다
_KW_ANY = re.compile(_KW, re.I)
# 장비 하나의 정격이 아닌 표현: 범위(5~7kW), 단위를 나눠 쓴 값(6.0/8.0 kW), 부등호와 조건(≤ 7.2kW, 4kW 이상), kW·h
_KW_NOT_SIZE = re.compile(rf"\d ?(?:kW|㎾)? ?[{_DASHES}] ?\d|\d ?/ ?\d+(?:\.\d+)? ?(?:kW|㎾)|(?:kW|㎾) ?[·・*/.]? ?h"
                          r"|[<>≤≥⩽⩾]|이상|이하|초과|미만", re.I)
# kW가 하나여도 난방이나 전력 값일 수 있는 문구. 있으면 '냉방'이 있고 이 낱말이 없는 칸의 값만 받는다
_KW_OTHER = re.compile(r"난방|전력|소비|입력|heat|power|input|consum", re.I)
_FIELD = re.compile(r"[/,|;]")
_NOT_KIND = re.compile(r"제외|미포함|불포함")


def _code_like(text: str) -> bool:
    """영문 2자 이상과 숫자 2자 이상이 섞인 토막(XQ72, ZX-100A, R410A)이 있는가. 길이와 상관없이 모델일 수 있다.
    숫자와 단위만 이어진 토막(57KW, 220V, 25HP)과 숫자가 하나인 형식 글자(4WAY)는 아니다."""
    for t in _TOKEN.finditer(_NOT_MODEL.sub(" ", text)):
        m = normalize_model(t.group())
        if (sum(c.isalpha() for c in m) >= 2 and sum(c.isdigit() for c in m) >= 2
                and not _UNIT_NOISE.fullmatch(m)):
            return True
    return False


def capacity_from_spec(spec: str) -> float | None:
    """내역서 규격 칸의 냉방 용량(kW). 모델일 수 있는 토막이 없을 때만 읽는다. 난방, 전력 문구가 없으면 kW 값 하나,
    있으면 '/ , | ;'로 나눈 칸 가운데 '냉방'이 있고 난방, 전력 낱말이 없는 칸의 kW 값 하나. 마력(HP)은 환산 기준이 설계에 없어 None.
    '냉방기준: 6.0kw' → 6.0, '냉방용량: 57kw/난방용량: 63kw' → 57.0."""
    text = normalize_text(spec or "")
    if _model_codes(text) != set() or _code_like(text) or _KW_NOT_SIZE.search(text):
        return None
    if _KW_OTHER.search(text):
        found = {float(x) for field in _FIELD.split(text) if "냉방" in field and not _KW_OTHER.search(field)
                 for x in _KW_ANY.findall(field)}
    else:
        found = {float(x) for x in _KW_ANY.findall(text)}
    if len(found) == 1 and (value := found.pop()) > 0:
        return value
    return None


def _names_both_kinds(text: str) -> bool:
    # '실 외 기'처럼 띄어 쓴 것도 찾되 '기계실 내'를 '실내'로 읽지 않는다
    return all(re.search(rf"실{c}|(?<![가-힣])실\s+{c}", text) for c in "외내")


def kind_from_item(item: str) -> str | None:
    """내역서 품명의 장비 종류. '실외기'와 '실내기' 가운데 하나만 있고 제외, 미포함 같은 말이 없을 때만 정한다."""
    text = item or ""
    if _NOT_KIND.search("".join(text.split())) or _names_both_kinds(text):     # '실외/실내기'는 둘 다일 수 있다
        return None
    # '실 외 기'처럼 띄어 쓴 품명도 받되 '기계실 내 기존 장비'를 실내기로 읽지 않는다
    found = {k for c, k in (("외", "OUTDOOR_UNIT"), ("내", "INDOOR_UNIT"))
             if re.search(rf"실{c}기|(?:실{c}|(?<![가-힣])실\s+{c})\s*기(?![가-힣])", text)}
    return found.pop() if len(found) == 1 else None


def _same_capacity(a: float, b: float) -> bool:
    # model_match.for_unit의 일람표 용량 허용치와 같다. 1e-9는 경계값의 부동소수점 오차
    return abs(a - b) <= max(0.02, 0.005 * max(a, b)) + 1e-9


def _unit_model(u: dict) -> str | None:
    """도면 장비의 모델. 비었거나 쉼표로 여러 개면 모름(None)."""
    m = normalize_model(u.get("model") or "")
    return m if m and "," not in m else None


def _maybe_equipment(r: AIResult) -> bool:
    """쓰지 못하는 L2 결과가 장비 행일 수 있는가. 묶음 실패(후보 없음), 어느 후보든 EQUIPMENT이거나 분류가 범위 밖인 행.
    열 대응 결과는 아니다 (그 묶음의 행이 따로 보류되어 온다). 모든 후보가 구역, 소계, PIPE, OTHER인 행도 아니다."""
    return not r.candidates or any(
        c.value.get("type") == "ROW" and c.value.get("class") not in ("SECTION", "SUBTOTAL")
        and c.value.get("kind") not in ("PIPE", "OTHER") for c in r.candidates.values())


def _held_row_kind(r: AIResult) -> str | None:
    """보류된 행의 장비 종류. 품명 칸은 원본 셀 글자라 모든 후보의 종류가 하나로 같을 때만 정한다."""
    kinds = {kind_from_item(c.value.get("item", "")) if c.value.get("type") == "ROW" else None
             for c in r.candidates.values()}
    return kinds.pop() if len(kinds) == 1 else None


# ---------- 1. 내역서 대조 ----------

def compare_boq(units: list[dict], rows: list[AIResult]) -> list[dict]:
    """도면과 내역서의 장비 모델별 대수 비교. 어느 쪽이든 모르는 장비가 있으면 그것이 같은 종류 어느 모델의 대수든 바꿀 수
    있으므로 그 종류의 모델 줄을 모두 NOT_COMPARABLE로 낸다 (종류도 모르면 모든 줄). 해당 모델의 내역서 대수는 표시하고 차이는 비운다."""
    doc_unknown, unknown_evidence = Counter(), []  # 종류(모르면 None)별 보류된 결과, 모델과 용량을 모르는 장비 행
    unknown_hold_codes = defaultdict(set)           # 종류(모르면 None)별 보류 코드
    seen_kinds = defaultdict(set)                   # 모델 → 세지 못한 행과 도면 장비까지 포함해 나온 종류. 둘이면 어느 쪽도 믿을 수 없다
    seen_evidence = defaultdict(list)               # 모델 → 세지 못한 행의 근거
    seen_hold_codes = defaultdict(set)              # 모델 → 세지 못한 행의 보류 코드
    # 키는 모델 코드 또는 (종류, 용량 kW)
    doc: dict = defaultdict(lambda: {"qty": 0.0, "evidence": [], "bad_unit": set(), "fraction": False,
                                     "sheets": set(), "column_holds": set(), "kinds": set()})
    columns = defaultdict(list)                     # (문서, 시트) → PENDING 열 대응들
    task_columns, held_columns, row_tasks = {}, {}, set()
    column_evidence = defaultdict(list)
    for r in rows:
        v = _value(r)
        for c in r.candidates.values():
            if c.value.get("type") == "COLUMNS" and v is None:
                held_columns[r.target_key] = r.hold_code
            elif c.value.get("type") == "ROW":
                row_tasks.add(r.target_key)
        if v and v.get("type") == "COLUMNS":
            task_columns[r.target_key] = v
            columns[(r.source.document_id if r.source else None, v.get("sheet"))].append(v)
            column_evidence[(r.source.document_id if r.source else None, v.get("sheet"))] += _evidence(r)
    conflicted = {k for k, vs in columns.items() if columns_conflict(vs)}
    conflicted_counted = set()
    seen, found = set(), []
    for r in rows:
        v = _value(r)
        if v is None:
            # 품명과 수량 열을 잡았는데 보류되고 행 후보도 없는 묶음은 읽지 못한 수량표다 (둘 중 하나라도 없으면 수량표가 아닌 시트)
            tables = [c for c in r.candidates.values() if r.target_key not in row_tasks
                      and c.value.get("type") == "COLUMNS" and c.value.get("item") and c.value.get("qty")]
            if tables or _maybe_equipment(r):
                doc_id = r.source.document_id if r.source else None
                # AI_NO_EVIDENCE는 보낸 적 없는 행 번호라 그 칸의 품명도 다른 행의 것이다
                trusted = r.target_key in task_columns and r.hold_code != "AI_NO_EVIDENCE" and not any(
                    (doc_id, c.value.get("sheet")) in conflicted for c in r.candidates.values())
                codes = [_model_codes(c.value.get("spec", "")) for c in r.candidates.values()]
                kind = _held_row_kind(r) if trusted and None not in codes else None
                for model in set().union(*codes) if kind else ():
                    seen_kinds[model].add(kind)
                    seen_evidence[model] += _evidence(r)
                    seen_hold_codes[model].add(r.hold_code)
                doc_unknown[kind] += 1
                if r.status == "HELD":
                    unknown_hold_codes[kind].add(r.hold_code)
                ev = [e for c in tables for e in c.evidence] or _evidence(r)
                unknown_evidence += ev or ([r.source] if r.source else [])
            continue
        if v.get("type") != "ROW" or v.get("class") != "ITEM" or v.get("kind") != "EQUIPMENT":
            continue
        doc_id = r.source.document_id if r.source else None
        if (doc_id, v.get("sheet"), v.get("row")) in seen:          # 같은 행을 두 번 세지 않는다
            continue
        seen.add((doc_id, v.get("sheet"), v.get("row")))
        qty = v.get("qty")
        model = model_from_spec(v.get("spec", ""))
        # 열 대응이 충돌한 시트는 품명 열도 믿을 수 없어 종류를 모른다
        kind = None if (doc_id, v.get("sheet")) in conflicted else kind_from_item(v.get("item", ""))
        capacity = capacity_from_spec(v.get("spec", "")) if model is None and kind else None
        # 열 대응이 묶음마다 다른 시트(S5-R이 시트 전체를 보류할 대상), 모델과 용량 모름, 수량이 0 이상 유한한 숫자가 아님
        if ((doc_id, v.get("sheet")) in conflicted or (model is None and capacity is None)
                or not (isinstance(qty, (int, float)) and math.isfinite(qty) and qty >= 0)):
            doc_unknown[kind] += 1
            seen_kinds[model].add(kind)
            seen_evidence[model] += _evidence(r)
            unknown_evidence += _evidence(r)
            if (doc_id, v.get("sheet")) in conflicted:
                conflicted_counted.add((doc_id, v.get("sheet")))
            continue
        found.append({"r": r, "v": v, "doc_id": doc_id, "qty": qty, "model": model, "kind": kind, "capacity": capacity})

    # 열 대응이 충돌한 시트는 장비 행이 하나도 안 보여도 장비가 있을 수 있다 (AI 설계 11.4: 시트 전체 보류)
    for key in sorted(conflicted - conflicted_counted, key=str):
        doc_unknown[None] += 1
        unknown_evidence += column_evidence[key]

    # 모델 행이 없는 종류만 용량으로 센다. 종류를 모르는 모델 행은 어느 종류든 될 수 있다
    model_kinds = {f["kind"] for f in found if f["model"]}
    by_capacity = set() if None in model_kinds else {f["kind"] for f in found if f["capacity"]} - model_kinds
    for f in found:
        r, v, kind = f["r"], f["v"], f["kind"]
        if f["model"] is None and kind not in by_capacity:
            doc_unknown[kind] += 1
            unknown_evidence += _evidence(r)
            continue
        d = doc[f["model"] or (kind, f["capacity"])]
        d["qty"] += f["qty"]
        d["fraction"] |= f["qty"] != int(f["qty"])
        d["evidence"] += _evidence(r)
        d["sheets"].add((f["doc_id"], v["sheet"]))
        if kind:
            d["kinds"].add(kind)
        elif _names_both_kinds(v.get("item", "")):      # 어느 종류인지 모르므로 종류 충돌로 보류한다
            d["kinds"] |= {"OUTDOOR_UNIT", "INDOOR_UNIT"}
        unit = normalize_unit(v.get("unit") or "")
        # 단위 열이 있는데 칸이 비었거나 열 대응이 보류되어 단위 열이 있는지 모름
        if not unit and (task_columns.get(r.target_key, {}).get("unit") or r.target_key in held_columns):
            d["bad_unit"].add("빈칸")
            if code := held_columns.get(r.target_key):
                d["column_holds"].add(code)
        elif unit and unit.upper() not in COUNT_UNITS and unit not in COUNT_UNITS:   # 단위 열이 없으면 빈칸이다
            d["bad_unit"].add(unit)

    drawing: dict = defaultdict(list)
    unknown_keys, no_capacity = [], defaultdict(list)       # 모델 모름, 용량으로 세는 종류인데 용량 모름
    drawing_unknown = Counter()
    kindless = 0                                            # 종류 없이 모델로 센 장비. 용량 줄의 대수를 바꿀 수 있다
    doc_capacities = defaultdict(list)
    for key in doc:
        if isinstance(key, tuple):
            doc_capacities[key[0]].append(key[1])
    for u in units:
        kind, cap = u.get("kind"), u.get("capacityKw")
        seen_kinds[_unit_model(u)].add(kind)
        if kind in by_capacity:
            if isinstance(cap, (int, float)) and not isinstance(cap, bool) and math.isfinite(cap) and cap > 0:
                near = [c for c in doc_capacities[kind] if _same_capacity(c, cap)]
                if len(near) <= 1:      # 허용치 안에 내역서 용량이 둘이면 어느 쪽인지 모른다
                    drawing[(kind, near[0] if near else round(cap, 6))].append(u)
                    continue
            no_capacity[kind].append(u["key"])
        elif model := _unit_model(u):
            drawing[model].append(u)
            kindless += kind is None and bool(by_capacity)
            continue
        else:
            unknown_keys.append(u["key"])
        drawing_unknown[kind] += 1

    if not units and not doc and not doc_unknown:
        return []
    if not doc and not doc_unknown:
        return [_line("NOT_COMPARABLE", unit_keys=[u["key"] for u in units], reason="내역서에서 장비 행을 찾지 못함")]
    if not units:
        return [_line("NOT_COMPARABLE", evidence=[e for d in doc.values() for e in d["evidence"]] + unknown_evidence,
                      reason="도면 장비 목록이 비어 있음")]

    def blocking(counter: Counter, kind: str | None) -> int:
        """이 종류의 대수를 바꿀 수 있는 모르는 수. 종류를 모르는 줄은 모든 종류가, 종류를 모르는 행은 모든 줄이 막는다."""
        return sum(counter.values()) if kind is None else counter[kind] + counter[None]

    def unknown_hold(kind: str | None) -> str | None:
        kinds = list(unknown_hold_codes) if kind is None else [kind, None]
        codes = {code for k in kinds for code in unknown_hold_codes.get(k, ())}
        return next((code for code in HOLD_PRIORITY if code in codes), None)

    out = []
    for key in sorted(set(doc) | set(drawing), key=lambda k: (1, *k) if isinstance(k, tuple) else (0, k, 0)):
        us, d = drawing.get(key, []), doc.get(key)
        if not us and not d["qty"]:     # 도면에 없고 내역서 수량도 0이면 확인할 것이 없다
            continue
        dc, cc = len(us), (round(d["qty"], 6) if d else 0)
        if isinstance(key, tuple):
            model, (kind, capacity), what, kinds_known = None, key, "용량", {key[0]}
        else:
            kinds = {u["kind"] for u in us} | (d["kinds"] if d else set())
            kinds_known = (kinds | seen_kinds[key]) - {None}
            model, kind, capacity, what = key, kinds.pop() if len(kinds) == 1 else None, None, "모델"
        base = {"kind": kind, "model": model, "capacity": capacity, "unit": "대",
                "unit_keys": [u["key"] for u in us], "evidence": d["evidence"] if d else []}
        reason, hold_code, document = None, None, None
        doc_n = blocking(doc_unknown, kind)
        drawing_n = blocking(drawing_unknown, kind) + (kindless if capacity is not None else 0)
        if d and d["bad_unit"]:
            reason = f"내역서 단위 {', '.join(sorted(d['bad_unit']))}은 대수가 아님"
            hold_code = next((code for code in HOLD_PRIORITY if code in d["column_holds"]), None)
        elif d and len(d["sheets"]) > 1:
            reason = f"같은 {what}이 내역서 여러 시트에 있어 겹쳐 센 것인지 알 수 없음"
        elif d and d["fraction"]:
            reason = f"내역서 수량 {_num(cc)}이 정수가 아님"
        elif len(kinds_known) > 1:
            reason = "같은 모델의 장비 종류가 실외기와 실내기로 갈려 대수를 비교할 수 없음"
            base["evidence"] = base["evidence"] + seen_evidence[key]
            hold_code = next((code for code in HOLD_PRIORITY if code in seen_hold_codes[key]), None)
            document = _num(cc) if d else None
        elif capacity is None and kind is None and by_capacity:
            reason = "종류를 모르는 도면 장비라 용량으로 센 내역서 행에 들어갈 수 있어 대수를 확정할 수 없음"
            document = _num(cc) if d else None
        elif doc_n:
            reason = f"내역서에 보류되었거나 {what}을 모르는 장비 행이 {doc_n}개 있어 대수를 확정할 수 없음"
            hold_code = unknown_hold(kind)
            document = _num(cc) if d else None
        elif drawing_n:
            label = f"{what}이나 종류를" if capacity is not None and kindless else f"{what}을"
            reason = f"도면에 {label} 모르는 장비가 {drawing_n}대 있어 대수를 확정할 수 없음"
            document = _num(cc) if d else None
        if reason:
            out.append(_line("NOT_COMPARABLE", drawing=_num(dc), document=document,
                             reason=reason, hold_code=hold_code, **base))
        else:
            out.append(_line("MATCH" if cc == dc else "DIFFERENT", drawing=_num(dc), document=_num(cc),
                             difference=None if cc == dc else _signed(cc - dc), **base))
    # 모르는 쪽도 화면에 남긴다 (줄이 없으면 비교하지 못한 사실이 사라진다)
    if total := sum(doc_unknown.values()):
        what = "모델명이나 용량" if by_capacity else "모델명"
        out.append(_line("NOT_COMPARABLE", evidence=unknown_evidence, hold_code=unknown_hold(None),
                         reason=f"내역서 장비 행 {total}개가 보류되었거나 {what}을 읽지 못함"))
    if unknown_keys:
        out.append(_line("NOT_COMPARABLE", unit_keys=unknown_keys,
                         reason=f"도면 장비 {len(unknown_keys)}대의 모델을 모름"))
    for kind, keys in sorted(no_capacity.items()):
        out.append(_line("NOT_COMPARABLE", kind=kind, unit_keys=keys,
                         reason=f"도면 {KIND_NAMES[kind]} {len(keys)}대의 용량을 모르거나 허용치 안에 내역서 용량이 둘임"))
    return out


# ---------- 2. 공고문, 시방서 조건 ----------

_OPS = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b, ">=": lambda a, b: a >= b,
        "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b}


def _document_id(r: AIResult):
    if r.source:
        return r.source.document_id
    evidence = _evidence(r)
    return evidence[0].document_id if evidence else None


def check_rules(units: list[dict], rules: list[dict]) -> list[dict]:
    """도면 장비가 공고문과 시방서의 모델, 용량 조건에 맞는지. 어긴 장비만 CONDITION_UNMET (같은 규칙, 같은 모델은 한 줄)."""
    out, merged = [], {}
    held_lists = set()      # 보류된 '=' 모델 조건이 있는 (역할, 문서, 종류. 모르면 None). 허용 모델이 더 있을 수 있다
    for entry in rules:
        r = entry["result"]
        v = _value(r)
        if v is None:
            held = next(iter(r.candidates.values())).value if r.candidates else None
            evidence = _evidence(r) or ([r.source] if r.source else [])
            held_lists |= {(entry["role"], _document_id(r), UNIT_KIND.get(c.value.get("item")))
                           for c in r.candidates.values()
                           if c.value.get("attribute") == "model" and c.value.get("operator") == "="}
            if evidence and r.status == "HELD" and (held is None or held.get("attribute") in ("model", "capacity_kw")):
                reason = f"{entry['role']} 조건을 읽지 못함 ({r.hold_code})"
                # 뽑은 값은 믿을 수 없으므로 원문에서 확인된 인용문을 보여 준다 (범위 밖 보류는 인용문 검사를 통과한 뒤에 난다)
                bad = next((c for c in r.candidates.values() if c.hold_code == r.hold_code == "AI_OUT_OF_DOMAIN"), None)
                if bad and bad.evidence:
                    held, evidence = bad.value, bad.evidence
                    reason = (f"{entry['role']} 조건의 값이 모델 코드나 kW 용량이 아니라 비교할 수 없음 ({r.hold_code}). "
                              f"원문: {evidence[0].quote[:100]}")
                out.append(_line("NOT_COMPARABLE", kind=UNIT_KIND.get((held or {}).get("item")),
                                 evidence=evidence, hold_code=r.hold_code, reason=reason))
            continue
        kind, attr = UNIT_KIND.get(v.get("item")), v.get("attribute")
        if kind is None or attr not in ("model", "capacity_kw"):
            continue
        evidence = _evidence(r)
        if attr == "model" and v["operator"] == "=":
            if entry.get("incomplete"):
                continue  # 실패한 묶음에 허용 모델이 더 있을 수 있다.
            # 한 문서에서 '=' 모델 목록이 여러 조항에 나뉘면 조항마다 대상이 다를 수 있다. 어느 목록에도 없을 때만 어긴 것
            m = merged.setdefault((entry["role"], _document_id(r), kind), {"models": set(), "evidence": []})
            m["models"] |= set(str(v["value"]).split(","))
            m["evidence"] += evidence
            continue
        out += _check_rule(kind, attr, v["operator"], v["value"], v.get("unit"), evidence,
                           [u for u in units if u.get("kind") == kind])
    for key, m in merged.items():
        out += _check_rule(key[2], "model", "=", ",".join(sorted(m["models"])), "", m["evidence"],
                           [u for u in units if u.get("kind") == key[2]], held_list=bool(held_lists & {key, (*key[:2], None)}))
    return out


def _check_rule(kind, attr, op, value, unit, evidence, units, held_list=False) -> list[dict]:
    if attr == "model" and op in ("=", "!="):
        allowed = set(str(value).split(","))
        if any(not _is_model_code(normalize_model(model)) for model in allowed):
            return [_line("NOT_COMPARABLE", kind=kind, document=f"{op} {value}", evidence=evidence,
                          unit_keys=[u["key"] for u in units], reason=f"모델 코드가 아닌 값({value})이라 비교할 수 없음")]
    if not units:
        return [_line("NOT_COMPARABLE", kind=kind, document=f"{op} {value}", evidence=evidence,
                      reason="도면에 이 조건을 적용할 장비가 없음")]
    if attr == "model":
        if op not in ("=", "!="):
            return [_line("NOT_COMPARABLE", kind=kind, document=f"{op} {value}", evidence=evidence,
                          reason=f"모델 조건 연산자 {op}는 비교하지 않음")]
        doc_unit, expected = None, f"{op} {value}"

        def read(u):
            return _unit_model(u)

        def fails(x):
            return (x in allowed) != (op == "=")

        # '또는 동등 이상'이 붙은 조항은 목록 밖 모델도 맞을 수 있다 (L3는 그래도 모델 코드를 '='로 뽑는다)
        open_list = op == "=" and any("동등" in normalize_text(e.quote or "") for e in evidence)

        def show(x):
            return x, None
    else:
        try:
            need = float(value)
        except (TypeError, ValueError):
            need = None
        if need is None or unit != "kW" or op not in _OPS:
            return [_line("NOT_COMPARABLE", kind=kind, document=f"{op} {value}", evidence=evidence,
                          reason=f"용량 조건 '{op} {value} {unit}'을 kW 숫자로 읽지 못함")]
        doc_unit, expected = "kW", f"{op} {_num(need)}"

        open_list = False

        def read(u):                    # 0 이하, NaN, 숫자가 아닌 값은 모름
            x = u.get("capacityKw")
            return x if isinstance(x, (int, float)) and math.isfinite(x) and x > 0 else None

        def fails(x):
            return not _OPS[op](round(float(x), 6), round(need, 6))

        def show(x):
            return _num(x), _signed(round(need - float(x), 6))

    unknown, bad = [], defaultdict(list)
    for u in units:
        x = read(u)
        if x is None:
            unknown.append(u["key"])
        elif fails(x):
            bad[_unit_model(u)].append((u["key"], x))
    out = []
    for model, hits in sorted(bad.items(), key=lambda kv: kv[0] or ""):
        keys, values = [k for k, _ in hits], sorted({x for _, x in hits}, key=str)
        if len(values) == 1:
            drawing_value, difference = show(values[0])
        else:                           # 같은 모델인데 값이 여럿이면 값을 모두 보이고 차이는 비운다
            drawing_value, difference = ", ".join(show(x)[0] for x in values), None
        if open_list or held_list:
            why = "동등 이상을 허용하는 조항이라" if open_list else "같은 문서에 보류된 모델 조건이 있어"
            out.append(_line("NOT_COMPARABLE", kind=kind, model=model, drawing=drawing_value, document=expected,
                             unit_keys=keys, evidence=evidence, reason=f"{why} 목록 밖 모델도 맞을 수 있음"))
            continue
        out.append(_line("CONDITION_UNMET", kind=kind, model=model, drawing=drawing_value, document=expected,
                         unit=doc_unit, difference=difference, unit_keys=keys, evidence=evidence))
    if unknown:
        what = "모델" if attr == "model" else "용량"
        out.append(_line("NOT_COMPARABLE", kind=kind, document=expected, unit=doc_unit, unit_keys=unknown,
                         evidence=evidence, reason=f"도면 장비 {len(unknown)}대의 {what}을 모름"))
    return out


# ---------- 3. 공사 방식 제안 ----------

def suggest_piping_mode(rules: list[dict]) -> dict | None:
    """공고문에서 한 가지만 나오면 그것, 공고문에 없으면 시방서에서 한 가지만 나올 때. 한 문서 종류 안에서 다르면 None."""
    for role in ("NOTICE", "SPEC"):
        found: dict[str, list] = defaultdict(list)
        for entry in rules:
            v = _value(entry["result"]) if entry["role"] == role else None
            if (v and v.get("item") == "piping" and v.get("attribute") == "piping_mode" and v.get("operator") == "="
                    and v.get("value") in PIPING_MODES):
                found[v["value"]] += _evidence(entry["result"])
        if len(found) == 1:
            value, evidence = found.popitem()
            return {"value": value, "evidence": evidence}
        if found or any(_maybe_piping(e["result"]) for e in rules if e["role"] == role):
            return None             # 다르거나, 이 문서에 읽지 못한 공사 방식 조항이 있을 수 있음
    return None


def _maybe_piping(r: AIResult) -> bool:
    """쓰지 못하는 L3 결과가 공사 방식 조항일 수 있는가. 묶음 실패(후보 없음)이거나 후보가 piping_mode."""
    if _value(r) is not None:
        return False
    return not r.candidates or any(c.value.get("attribute") == "piping_mode" for c in r.candidates.values())
