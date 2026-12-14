"""L3 역할 검사 (AI 설계 v0.8 8장 G2와 G3, 11.4 계약 1.2 'L3' 행). 판정은 코드가 한다.

표준 키
  item은 outdoor_unit, indoor_unit, piping 가운데 하나
  attribute는 piping_mode(value는 4종 코드), model(공백과 하이픈을 지운 대문자), capacity_kw(숫자, kW가 아니면 코드가 환산)
  표준 키 밖의 조건은 시연에서 대조하지 않고 보류한다
G2 (D-021, 보류 코드 AI_NO_EVIDENCE)
  quote를 normalize_text(줄바꿈은 공백) 뒤 조항 원문의 부분 문자열로 찾지 못하면 탈락. 값 근거도 본다:
  model은 모델명이 quote 안에 영숫자 경계로, capacity_kw는 숫자와 단위가 quote 안에 있어야 한다.
  숫자 바로 뒤에 다른 단위가 붙어 있으면 그 단위의 값이므로 탈락한다 ('9,000 W, 난방 11 kW'의 9,000 kW).
  모델명 속 숫자, 맨 앞 항목 번호, 잘못된 쉼표 숫자(12,34)는 용량 숫자로 세지 않는다.
  piping_mode는 원문 부분 문자열 일치만 본다 (근거 낱말 검사는 하지 않음)
G3 (보류 코드 AI_OUT_OF_DOMAIN)
  표준 키 밖, 연산자 6개 밖, model 형식(빈 쉼표 항목 포함), capacity_kw 범위 값과 환산할 수 없는 단위
"""
from __future__ import annotations

import re
import unicodedata

from ..contract import normalize_text, normalize_unit, parse_number

OPERATORS = ["=", "!=", ">=", "<=", ">", "<"]       # 설계서 11.4 연산자 6개
# 기능 명세 R01, DB 설계 analysis.input_json.pipingMode. L3 행은 A03 제안값 후보일 뿐 (G7: 확정은 담당자)
PIPING_MODES = ("NEW_ROUTE", "REUSE_ROUTE", "REPLACE_AFTER_DEMO", "REUSE_PIPE")
STANDARD_ITEMS = ("outdoor_unit", "indoor_unit", "piping")
STANDARD_ATTRIBUTES = ("piping_mode", "model", "capacity_kw")
OTHER_KEY = "other"                                 # 스키마 enum에서 표준 키 밖 표시. postprocess가 AI_OUT_OF_DOMAIN 보류
SCHEMA_ITEMS = (*STANDARD_ITEMS, OTHER_KEY)
SCHEMA_ATTRIBUTES = (*STANDARD_ATTRIBUTES, OTHER_KEY)
UNIT_ITEMS = ("outdoor_unit", "indoor_unit")
# capacity_kw 환산 (설계서: kW가 아닌 단위는 코드가 kW로 바꾼다). 여기 없는 단위(HP, RT, 평형 등)는 환산 기준이
# 설계서에 없어 보류한다
TO_KW = {"kW": 1.0, "W": 0.001, "kcal/h": 0.001163}

_TILDE = str.maketrans({"∼": "~", "〜": "~", "～": "~", "˜": "~"})
_WS = re.compile(r"\s+")
_NUM = re.compile(r"\d+(?:\.\d+)?")
_UNIT_CH = "A-Za-z%°℃㎜㎝㎡㎏㎾㎫㎪㎩㎠Ω²³"
_NUMTOK = r"[-−]?\d[\d.,]*(?:/\d[\d.,]*)?"
_RANGE = re.compile(rf"^\s*{_NUMTOK}\s*(?:~|-|–|—|−|내지)\s*{_NUMTOK}\s*(?:[{_UNIT_CH}][{_UNIT_CH}/\d]*)?\s*$")
_MODEL_OK = re.compile(r"^[A-Z0-9][A-Z0-9./()]*$")
_DASHES = r"\-‐‑–—"
_UNIT_KEYS = {"kw": "kW", "w": "W", "kcal/h": "kcal/h", "kcal/hr": "kcal/h"}


def squash(s: str) -> str:
    return _WS.sub("", s or "")


def g2_strict(s: str) -> str:
    """D-021 인용문 대조용: normalize_text만 (줄바꿈과 연속 공백은 공백 하나로). 공백 전부 제거, NFKC는 하지 않는다."""
    return normalize_text(s)


def numbers(s: str) -> list[str]:
    """글 속 숫자들. 전각과 ㎜ 같은 호환 문자는 NFKC로 풀고, 천 단위 쉼표는 지운다 (1,500 → 1500)."""
    t = squash(unicodedata.normalize("NFKC", normalize_text(s)).translate(_TILDE).replace("|", ""))
    return _NUM.findall(re.sub(r"(?<=\d),(?=\d{3})", "", t))


def _alnum_bounded(v: str, q: str) -> bool:
    """v가 q 안에 있고, 영숫자 끝이 다른 ASCII 영숫자와 이어지지 않는가 (XYK800 ⊂ XYK800AB 막기)."""
    if not v:
        return False
    alnum = lambda c: c.isascii() and c.isalnum()  # noqa: E731
    i = q.find(v)
    while i >= 0:
        before, after = q[i - 1] if i else "", q[i + len(v)] if i + len(v) < len(q) else ""
        if not (alnum(v[0]) and before and alnum(before)) and not (alnum(v[-1]) and after and alnum(after)):
            return True
        i = q.find(v, i + 1)
    return False


def check_range(value: str) -> str | None:
    """범위 값(1.5~2, 1.5-2, 1.5 내지 2)은 한 규칙에 담지 않는다. 문제 없으면 None."""
    if _RANGE.match(normalize_text(value).translate(_TILDE)):
        return f"범위 값 '{value}'는 >=, <= 두 규칙으로 나눠야 함"
    return None


def normalize_method_value(v: str) -> str:
    """공사 방식 코드: 대문자, 공백과 하이픈은 밑줄 (reuse pipe → REUSE_PIPE)."""
    return re.sub(r"[\s\-]+", "_", normalize_text(v)).upper()


def _model_pieces(v: str) -> list[str]:
    """쉼표로 나눈 모델 조각 (원래 띄어쓰기 유지, 하이픈 제거 전). 빈 조각도 남긴다 (G3가 본다)."""
    return [x.strip() for x in normalize_text(v).upper().split(",")]


def normalize_model(v: str) -> str:
    """model value: 공백과 하이픈을 지운 대문자. 여러 모델이면 중복을 빼고 정렬해 쉼표로 잇는다.
    빈 쉼표 항목은 버린다 ('XY-K800AB,' → 'XYK800AB'). 빈 항목이 있던 값은 check_standard가 보류하므로 저장되지 않는다.
    '='는 목록 중 하나, '!='는 목록에 없음으로 해석한다 (S5-C 집합 비교)."""
    items = [re.sub(rf"[\s{_DASHES}]+", "", x) for x in _model_pieces(v)]
    return ",".join(sorted({x for x in items if x}))


def _unit_fold(unit: str) -> str:
    """단위 비교용: NFKC(㎾ → kW), 공백 제거, 소문자."""
    return unicodedata.normalize("NFKC", normalize_text(unit)).replace(" ", "").lower()


def _unit_key(unit: str) -> str:
    """capacity_kw 환산표 키. 대소문자 변형(KW, kw, w, KCAL/HR, Kcal/h)과 ㎾를 같은 키로 모은다."""
    return _UNIT_KEYS.get(_unit_fold(unit), normalize_unit(unit).replace(" ", ""))


def to_kw(value: str, unit: str) -> tuple[float | None, str | None]:
    """capacity_kw: (kW 숫자, 문제 사유). 천 단위 쉼표만 받고 소수 넷째 자리까지 반올림한다 (계약 1.2: value는 숫자)."""
    x = parse_number(value)
    if x is None:
        return None, f"capacity_kw 값 '{value}'가 숫자 하나가 아님"
    if x <= 0:
        return None, f"capacity_kw 값은 0보다 커야 함 (받은 값 '{value}')"
    u = _unit_key(unit)
    if u not in TO_KW:
        return None, f"capacity_kw 단위 '{unit}'를 kW로 바꾸는 기준이 없음 ({', '.join(TO_KW)}만)"
    return round(x * TO_KW[u], 4), None


def check_standard(item: str, attribute: str, operator: str, value: str, unit: str) -> str | None:
    """G3 표준 키 형식. 문제 없으면 None, 있으면 사유 (보류 코드는 AI_OUT_OF_DOMAIN)."""
    item, attribute, op = normalize_text(item), normalize_text(attribute), normalize_text(operator)
    if item not in STANDARD_ITEMS:
        return f"표준 키 밖의 item '{item}' (시연에서 대조하지 않음)"
    if attribute not in STANDARD_ATTRIBUTES:
        return f"표준 키 밖의 attribute '{attribute}' (시연에서 대조하지 않음)"
    if attribute == "piping_mode":
        if item != "piping":
            return f"piping_mode의 item은 'piping'만 (받은 값 '{item}')"
        if normalize_method_value(value) not in PIPING_MODES:
            return f"piping_mode 값 '{value}'가 4종 코드({', '.join(PIPING_MODES)})가 아님"
        if op != "=":
            return f"piping_mode operator는 '='만 (받은 값 '{operator}')"
        if normalize_unit(unit):
            return f"piping_mode에는 단위가 없다 (받은 값 '{unit}')"
        return None
    if item not in UNIT_ITEMS:
        return f"{attribute}의 item은 outdoor_unit, indoor_unit만 (받은 값 '{item}')"
    if attribute == "model":
        if op not in ("=", "!="):
            return f"model operator는 '=', '!='만 (받은 값 '{operator}')"
        if normalize_unit(unit):
            return f"model에는 단위가 없다 (받은 값 '{unit}')"
        pieces = [re.sub(rf"[\s{_DASHES}]+", "", x) for x in _model_pieces(value)]
        models = [m for m in pieces if m]
        if models and len(models) != len(pieces):
            return f"model 값 '{value}'에 빈 쉼표 항목이 있음 (앞뒤 쉼표, 연속 쉼표)"
        bad = [m for m in models if not (_MODEL_OK.match(m) and re.search(r"[A-Z]", m) and re.search(r"\d", m))]
        if not models or bad:
            return f"model 값 '{value}'가 모델명 형식이 아님 (영문 대문자, 숫자)"
        return None
    if op not in OPERATORS:
        return f"capacity_kw operator '{operator}'가 연산자 6개({', '.join(OPERATORS)})가 아님"
    if check_range(value):
        return f"범위 값 '{value}'는 >=, <= 두 규칙으로 나눠야 함"
    return to_kw(value, unit)[1]


def _unit_in_quote(unit: str, quote: str) -> bool:
    """capacity_kw 단위가 인용문에 실제로 있는가. 대소문자 무시, NFKC(㎾ → kW), 'kcal / h' 같은 공백 정리,
    kcal/h와 kcal/hr는 같은 단위. 앞뒤가 다른 ASCII 영문자와 이어지면 안 된다 ('9,000 W'의 W를 kW로,
    '28.0 kW'의 W를 W로 잘못 인정하지 않게)."""
    u = _unit_fold(unit)
    if not u:
        return True
    q = re.sub(r"\s*/\s*", "/", unicodedata.normalize("NFKC", normalize_text(quote)).lower())
    forms = [r"kcal/hr?"] if u in ("kcal/h", "kcal/hr") else [re.escape(u)]
    return any(re.search(rf"(?<![a-z]){f}(?![a-z])", q) for f in forms)


# 앞이 영문이나 숫자(XQ9000, AB-900)면 모델명 조각이다. 단위는 숫자 바로 뒤 글자
# 공백으로만 이어진 숫자는 통째로 잡아 근거에서 뺀다: '2 800 5600'이 2,800인지 표의 수량, 풍량, 용량인지 알 수 없다
_QUOTE_NUMBER = re.compile(r"(?<![a-z0-9.,])(?<![a-z]-)(\d+(?:[.,]\d+)*(?:\s+\d+(?:[.,]\d+)*)*)"
                           r"(?:\s*([a-z]+(?:/[a-z]+)?|마력|평형|평(?![가-힣])|대(?!형)|개))?")


def _quote_numbers(quote: str) -> list[tuple[float, str | None]]:
    """인용문의 숫자와 바로 뒤 단위. 단위가 떨어져 있으면(23/26 kW, 5~7 kW, 표) None."""
    q = unicodedata.normalize("NFKC", normalize_text(quote)).lower().replace("|", " ")
    q = re.sub(r"^\s*\(?\d+\)", "", re.sub(r"\s*/\s*", "/", q))
    out = []
    for m in _QUOTE_NUMBER.finditer(q):
        x = parse_number(m.group(1))
        if x is not None:
            out.append((x, m.group(2) and m.group(2).replace("/hr", "/h")))
    return out


def _model_in_quote(piece: str, q_spaced: str) -> bool:
    """모델 조각(원래 띄어쓰기 유지)이 인용문(하이픈만 지움, 공백 유지)에 영숫자 경계로 있는가.
    공백을 지운 모델명을 먼저 찾고, 모델명 자체에 공백이 있을 때만 그 자리에 선택적 공백을 허용한다
    ('XY-K800 AB' ↔ 원문 'XY-K800 AB'). 원문 공백을 마음대로 지우지 않아 뒤따르는 수량 숫자가 붙지 않는다
    ('XY-K800AB 1대'에서 'XYK800AB1', 'AB 100 대'에서 'AB100'은 탈락). 띄어 쓴 모델명의 마지막 조각이 숫자뿐이면
    ('XY-K800AB 1', 'AB 100') 수량이 붙은 것으로 보고 공백 허용을 하지 않는다."""
    p = re.sub(rf"[{_DASHES}]+", "", piece)
    if _alnum_bounded(p.replace(" ", ""), q_spaced):
        return True
    if " " not in p or p.split()[-1].isdigit():
        return False
    pat = r"\s*".join(re.escape(t) for t in p.split())
    return bool(re.search(rf"(?<![A-Za-z0-9]){pat}(?![A-Za-z0-9])", q_spaced, re.A))


def check_standard_quote(quote: str, source: str, attribute: str, value: str, unit: str = "",
                         item: str = "") -> str | None:
    """G2 (D-021) + 값 근거. 문제 없으면 None (보류 코드는 AI_NO_EVIDENCE).
    값 근거는 설계서보다 엄격한 곳: 모델명은 인용문 안에 영숫자 경계로, 용량은 숫자와 단위(unit)가 모두 인용문 안에
    있어야 한다. piping_mode는 D-021 부분 문자열 일치만 본다.
    item이나 attribute가 'other'면 D-021 인용문 일치만 보고 값 근거 검사는 건너뛴다 (G3가 AI_OUT_OF_DOMAIN 보류)."""
    q = g2_strict(quote)
    if not q:
        return "인용문 없음"
    if q not in g2_strict(source):
        return "인용문이 조항 원문에 없음 (normalize_text 뒤 부분 문자열, D-021)"
    attribute = normalize_text(attribute)
    if normalize_text(item) == OTHER_KEY or attribute == OTHER_KEY:
        return None
    if attribute == "model":
        pieces = [x for x in _model_pieces(value) if re.sub(rf"[\s{_DASHES}]+", "", x)]
        if not pieces:                           # 빈 값, 쉼표만
            return f"모델명 값 '{value}'가 비어 있음"
        q_spaced = re.sub(rf"[{_DASHES}]+", "", q.upper())
        missing = [x for x in pieces if not _model_in_quote(x, q_spaced)]
        if missing:
            return f"모델명 {missing}이 인용문에 없음 (다른 영숫자와 붙은 부분 일치 포함)"
    elif attribute == "capacity_kw":
        nums = numbers(value)
        if not nums:                             # nan, inf, 빈 값, 글자: 숫자가 없으면 근거를 볼 수 없다
            return f"용량 값 '{value}'에 숫자가 없음"
        have = _quote_numbers(quote)
        # 붙여 읽은 숫자(numbers)에도 있어야 한다: '5. 6 kW'의 6, 표 'AC-1 | 2'의 2처럼 잘린 조각을 막는다
        found = {float(n) for n in numbers(quote)} & {x for x, _ in have}
        missing = [n for n in nums if float(n) not in found]
        if missing:
            return f"용량 숫자 {missing}가 인용문에 없음"
        if normalize_text(unit) and not _unit_in_quote(unit, quote):
            return f"용량 단위 '{unit}'가 인용문에 없음 (9,000 W를 kW로 읽는 것 같은 단위 오류)"
        ok = {None, _unit_fold(unit).replace("/hr", "/h")}
        if normalize_text(unit) and any(ok.isdisjoint(u for x, u in have if x == float(n)) for n in nums):
            return f"용량 숫자 {nums}의 단위가 인용문에서는 '{unit}'가 아님"
    return None
