"""S5-C 문서 대조: 도면 장비 목록과 L2(내역서), L3(공고문, 시방서) 결과를 비교한다 (AI 설계 11.4, 기능 명세 4.1).

계산만 한다. AI를 부르거나 DB와 파일을 읽지 않는다. PENDING 값만 쓰고 모르면 NOT_COMPARABLE과 이유를 낸다.
모델 코드가 아닌 조건은 비교하지 않는다. '=' 모델 목록은 같은 역할과 문서 안에서만 합친다.
보류 행이나 모델을 모르는 장비로 대수를 확정할 수 없어도 해당 모델의 내역서 대수는 표시한다.

units   도면 장비 1대가 한 건. {"key", "kind": OUTDOOR_UNIT|INDOOR_UNIT, "model": str|None, "capacityKw": float|None}
rows    L2 AIResult 목록 (열 대응, 장비가 아닌 행, 보류된 행이 섞여 있음)
rules   [{"role": NOTICE|SPEC, "result": L3 AIResult}]
출력    {"verdict", "kind", "model", "drawingValue", "documentValue", "unit", "difference"(문서 빼기 도면),
         "unitKeys", "evidence", "reason", "holdCode"}. suggest_piping_mode는 {"value", "evidence"} 또는 None
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from worker.roles.contract import HOLD_PRIORITY, PIPING_MODES, AIResult, normalize_text, normalize_unit
from worker.roles.l2_boq.module import columns_conflict
from worker.roles.l3_spec.checks import normalize_model

COUNT_UNITS = ("대", "EA", "개")        # 대수로 셀 수 있는 내역서 단위. 식, 조, 빈칸은 대수가 아니다
UNIT_KIND = {"outdoor_unit": "OUTDOOR_UNIT", "indoor_unit": "INDOOR_UNIT"}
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
          unit_keys=(), evidence=(), reason=None, hold_code=None) -> dict:
    return {"verdict": verdict, "kind": kind, "model": model, "drawingValue": drawing, "documentValue": document,
            "unit": unit, "difference": difference, "unitKeys": list(unit_keys), "evidence": list(evidence),
            "reason": reason, "holdCode": hold_code}


def _is_model_code(model: str) -> bool:
    return (len(model) >= 8 and re.search(r"[A-Z]", model) is not None and re.search(r"\d", model) is not None
            and not _UNIT_NOISE.fullmatch(model))


def model_from_spec(spec: str) -> str | None:
    """내역서 규격 칸에서 모델명 하나를 뽑는다. 영문과 숫자가 섞인 8자 이상 토막이 정확히 하나일 때만 그것을 모델로 본다.
    없거나 둘 이상이면 None (모델 모름). 'XQ-W381X9H' → 'XQW381X9H', 'XQUW102X9T 1등급 HP 10(냉방29.2)' → 'XQUW102X9T'."""
    found, text = set(), _NOT_MODEL.sub(" ", normalize_text(spec or ""))
    for t in _TOKEN.finditer(text):
        m = normalize_model(t.group())
        if _is_model_code(m):
            # 'AB100CD01.1','AB1.CD100EF01'처럼 점으로 앞뒤가 이어지면 어디까지가 모델인지 모름
            if (re.match(_DOT_AFTER, text[t.end():]) or re.search(_DOT_BEFORE, text[:t.start()])):
                return None
            found.add(m)
    return found.pop() if len(found) == 1 else None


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


# ---------- 1. 내역서 대조 ----------

def compare_boq(units: list[dict], rows: list[AIResult]) -> list[dict]:
    """도면과 내역서의 장비 모델별 대수 비교. 어느 쪽이든 모르는 장비가 있으면 그것이 어느 모델의 대수든 바꿀 수 있으므로
    모델 줄을 모두 NOT_COMPARABLE로 낸다. 해당 모델의 내역서 대수는 표시하고 차이는 비운다."""
    doc_unknown, unknown_evidence = 0, []          # 보류된 결과, 모델을 모르는 장비 행
    unknown_hold_codes = set()
    doc: dict[str, dict] = defaultdict(lambda: {"qty": 0.0, "evidence": [], "bad_unit": set(), "fraction": False,
                                                "sheets": set(), "column_holds": set()})
    columns = defaultdict(list)                     # (문서, 시트) → PENDING 열 대응들
    task_columns, held_columns, row_tasks = {}, {}, set()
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
    conflicted = {k for k, vs in columns.items() if columns_conflict(vs)}
    seen = set()
    for r in rows:
        v = _value(r)
        if v is None:
            # 품명과 수량 열을 잡았는데 보류되고 행 후보도 없는 묶음은 읽지 못한 수량표다 (둘 중 하나라도 없으면 수량표가 아닌 시트)
            tables = [c for c in r.candidates.values() if r.target_key not in row_tasks
                      and c.value.get("type") == "COLUMNS" and c.value.get("item") and c.value.get("qty")]
            if tables or _maybe_equipment(r):
                doc_unknown += 1
                if r.status == "HELD":
                    unknown_hold_codes.add(r.hold_code)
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
        # 열 대응이 묶음마다 다른 시트(S5-R이 시트 전체를 보류할 대상), 모델 모름, 수량이 0 이상 유한한 숫자가 아님
        if ((doc_id, v.get("sheet")) in conflicted or model is None
                or not (isinstance(qty, (int, float)) and math.isfinite(qty) and qty >= 0)):
            doc_unknown += 1
            unknown_evidence += _evidence(r)
            continue
        d = doc[model]
        d["qty"] += qty
        d["fraction"] |= qty != int(qty)
        d["evidence"] += _evidence(r)
        d["sheets"].add((doc_id, v["sheet"]))
        unit = normalize_unit(v.get("unit") or "")
        # 단위 열이 있는데 칸이 비었거나 열 대응이 보류되어 단위 열이 있는지 모름
        if not unit and (task_columns.get(r.target_key, {}).get("unit") or r.target_key in held_columns):
            d["bad_unit"].add("빈칸")
            if code := held_columns.get(r.target_key):
                d["column_holds"].add(code)
        elif unit and unit.upper() not in COUNT_UNITS and unit not in COUNT_UNITS:   # 단위 열이 없으면 빈칸이다
            d["bad_unit"].add(unit)

    drawing: dict[str, list[dict]] = defaultdict(list)
    unknown_keys = []
    for u in units:
        if model := _unit_model(u):
            drawing[model].append(u)
        else:
            unknown_keys.append(u["key"])
    drawing_unknown = len(unknown_keys)

    if not units and not doc and not doc_unknown:
        return []
    if not doc and not doc_unknown:
        return [_line("NOT_COMPARABLE", unit_keys=[u["key"] for u in units], reason="내역서에서 장비 행을 찾지 못함")]
    if not units:
        return [_line("NOT_COMPARABLE", evidence=[e for d in doc.values() for e in d["evidence"]] + unknown_evidence,
                      reason="도면 장비 목록이 비어 있음")]

    out = []
    unknown_hold = next((code for code in HOLD_PRIORITY if code in unknown_hold_codes), None)
    for model in sorted(set(doc) | set(drawing)):
        us, d = drawing.get(model, []), doc.get(model)
        dc, cc = len(us), (round(d["qty"], 6) if d else 0)
        kinds = {u["kind"] for u in us}
        base = {"kind": kinds.pop() if len(kinds) == 1 else None, "model": model, "unit": "대",
                "unit_keys": [u["key"] for u in us], "evidence": d["evidence"] if d else []}
        reason, hold_code, document = None, None, None
        if d and d["bad_unit"]:
            reason = f"내역서 단위 {', '.join(sorted(d['bad_unit']))}은 대수가 아님"
            hold_code = next((code for code in HOLD_PRIORITY if code in d["column_holds"]), None)
        elif d and len(d["sheets"]) > 1:
            reason = "같은 모델이 내역서 여러 시트에 있어 겹쳐 센 것인지 알 수 없음"
        elif d and d["fraction"]:
            reason = f"내역서 수량 {_num(cc)}이 정수가 아님"
        elif doc_unknown:
            reason = f"내역서에 보류되었거나 모델을 모르는 장비 행이 {doc_unknown}개 있어 대수를 확정할 수 없음"
            hold_code = unknown_hold
            document = _num(cc) if d else None
        elif drawing_unknown:
            reason = f"도면에 모델을 모르는 장비가 {drawing_unknown}대 있어 대수를 확정할 수 없음"
            document = _num(cc) if d else None
        if reason:
            out.append(_line("NOT_COMPARABLE", drawing=_num(dc), document=document,
                             reason=reason, hold_code=hold_code, **base))
        else:
            out.append(_line("MATCH" if cc == dc else "DIFFERENT", drawing=_num(dc), document=_num(cc),
                             difference=None if cc == dc else _signed(cc - dc), **base))
    # 모르는 쪽도 화면에 남긴다 (줄이 없으면 비교하지 못한 사실이 사라진다)
    if doc_unknown:
        out.append(_line("NOT_COMPARABLE", evidence=unknown_evidence, hold_code=unknown_hold,
                         reason=f"내역서 장비 행 {doc_unknown}개가 보류되었거나 모델명을 읽지 못함"))
    if unknown_keys:
        out.append(_line("NOT_COMPARABLE", unit_keys=unknown_keys,
                         reason=f"도면 장비 {drawing_unknown}대의 모델을 모름"))
    return out


# ---------- 2. 공고문, 시방서 조건 ----------

_OPS = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b, ">=": lambda a, b: a >= b,
        "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b}


def check_rules(units: list[dict], rules: list[dict]) -> list[dict]:
    """도면 장비가 공고문과 시방서의 모델, 용량 조건에 맞는지. 어긴 장비만 CONDITION_UNMET (같은 규칙, 같은 모델은 한 줄)."""
    out, merged = [], {}
    for entry in rules:
        r = entry["result"]
        v = _value(r)
        if v is None:
            held = next(iter(r.candidates.values())).value if r.candidates else None
            evidence = _evidence(r) or ([r.source] if r.source else [])
            if evidence and r.status == "HELD" and (held is None or held.get("attribute") in ("model", "capacity_kw")):
                out.append(_line("NOT_COMPARABLE", kind=UNIT_KIND.get((held or {}).get("item")),
                                 evidence=evidence, hold_code=r.hold_code,
                                 reason=f"{entry['role']} 조건을 읽지 못함 ({r.hold_code})"))
            continue
        kind, attr = UNIT_KIND.get(v.get("item")), v.get("attribute")
        if kind is None or attr not in ("model", "capacity_kw"):
            continue
        evidence = _evidence(r)
        if attr == "model" and v["operator"] == "=":
            if entry.get("incomplete"):
                continue  # 실패한 묶음에 허용 모델이 더 있을 수 있다.
            # 한 문서에서 '=' 모델 목록이 여러 조항에 나뉘면 조항마다 대상이 다를 수 있다. 어느 목록에도 없을 때만 어긴 것
            doc_id = r.source.document_id if r.source else None
            if doc_id is None and evidence:
                doc_id = evidence[0].document_id
            m = merged.setdefault((entry["role"], doc_id, kind), {"models": set(), "evidence": []})
            m["models"] |= set(str(v["value"]).split(","))
            m["evidence"] += evidence
            continue
        out += _check_rule(kind, attr, v["operator"], v["value"], v.get("unit"), evidence,
                           [u for u in units if u.get("kind") == kind])
    for (_, _, kind), m in merged.items():
        out += _check_rule(kind, "model", "=", ",".join(sorted(m["models"])), "", m["evidence"],
                           [u for u in units if u.get("kind") == kind])
    return out


def _check_rule(kind, attr, op, value, unit, evidence, units) -> list[dict]:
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
        if open_list:
            out.append(_line("NOT_COMPARABLE", kind=kind, model=model, drawing=drawing_value, document=expected,
                             unit_keys=keys, evidence=evidence,
                             reason="동등 이상을 허용하는 조항이라 목록 밖 모델도 맞을 수 있음"))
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
