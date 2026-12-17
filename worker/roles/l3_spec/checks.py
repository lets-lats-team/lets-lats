"""L3 역할 검사 (AI 설계 v0.8 8장 G2와 G3, 11.4 계약 1.2 'L3' 행). 판정은 코드가 한다.

표준 키
  item은 outdoor_unit, indoor_unit, piping 가운데 하나
  attribute는 piping_mode(value는 4종 코드), model(공백과 하이픈을 지운 대문자), capacity_kw(숫자, kW가 아니면 코드가 환산)
  표준 키 밖의 조건은 시연에서 대조하지 않고 보류한다
G2 (D-021, 보류 코드 AI_NO_EVIDENCE)
  quote를 normalize_text(줄바꿈은 공백) 뒤 조항 원문의 부분 문자열로 찾지 못하면 탈락. 값 근거도 본다:
  model은 모델명이 quote 안에 영숫자 경계로, capacity_kw는 숫자와 단위가 quote 안에 있어야 한다.
  숫자 바로 뒤에 다른 단위가 붙어 있으면 그 단위의 값이므로 탈락한다 ('9,000 W, 난방 11 kW'의 9,000 kW).
  모델명 속 숫자, 항목 번호('1)', '(1)', '1.', 원문자 ①), 잘못된 쉼표 숫자(12,34)는 용량 숫자로 세지 않는다.
  다만 용량 머리글 바로 뒤에서 '이상'으로 끝나거나 다음 용량 머리글로 이어지는 값('냉방능력(kW) : (28) 이상')은 항목 번호로 지우지 않는다.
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


# 앞이 영문이나 숫자(XQ9000, AB-900)면 모델명 조각이고 쉼표 앞이 글자가 아니면 잘린 숫자다(',100'). '28kW,32kW'는 받는다.
# 단위는 숫자 바로 뒤 글자나 괄호 안 단위('9,000(W)'). 붙여 쓴 '/' 뒤 글자도 단위로 잇되(kW/ton) 설명 낱말은 아니다('28 kW/Heating').
# 공백으로만 이어진 숫자는 통째로 잡아 근거에서 뺀다: '2 800 5600'이 2,800인지 표의 수량, 풍량, 용량인지 알 수 없다
_QUOTE_NUMBER = re.compile(
    r"(?:(?<![a-z0-9.,])|(?<=[a-z가-힣)],))(?:(?<![a-z]-)|(?<=[\d ]kw-))(\d+(?:[.,]\d+)*(?:\s+\d+(?:[.,]\d+)*)*)"
    r"(?:\s*(?:((?!(?:cop|eer|iplv)(?![a-z]))[a-z]+(?:/(?:(?:m|ft)\d|(?!(?:heat(?:ing)?|cool(?:ing)?|power|max|cop|eer|iplv)(?![a-z])|(?<=w/)[ch]\s*:?\s*\d)[a-z]+(?![a-z\d])))?"
    r"|마력|평형|평(?![가-힣])|대(?!형)|개|(?<=\d)(?:상(?!당)|등급|층))"
    r"|[(\[]\s*(k?w|hp|rt|usrt|cmh|v|hz|마력|평형?|대|개|[a-z]+\d?/[a-z]+\d*)\s*[)\]]))?")
# 항목 번호 '1)', '(1)', '1.'. 맨 앞이 아니면 뒤에 글이나 값이 올 때만 번호다. '(28 kW, 32)'의 32와 '28) kW'의 28은 값이다
_ITEM_NUMBER = re.compile(r"^\s*\(?\d+(?:\)|\.(?!\d))|(?<![\da-z-])(?<!\d[.,])"
                          r"(?:(?:\(\d+\)|\d+\))(?=\s*[가-힣a-z\d])|\d+\.(?=\s*[가-힣a-z]))(?!\s*(?:k?w|kcal|hp|rt)(?![a-z]))")
# 두 숫자가 단위를 나눠 쓸 때 사이에 오는 글자: '23/26 kW', '5~7 kW', '28 이상, 난방 31.5 kW'
_SHARING = re.compile(r"[,;~∼〜˜/\-–—−·・]|또는|및|내지|와|과|에서|이상|이하|초과|미만|부터|혹은")
_SHARING_WORDS = re.compile(r"최대|최소|정격|표준|저온|고온|냉방|난방|능력|용량|cooling|heating|max|min|\b[ch]\b|[은는이의시약며고]")
# 숫자 앞 이름 판정에서만 쓴다. 숫자 사이 글자로 쓰면 '수량 2 이상 각각 냉방능력 28 kW'의 2가 단위를 빌린다
_LABEL_WORDS = re.compile(_SHARING_WORDS.pattern + "|각각|모두")


def _shares_unit(between: str) -> bool:
    return bool(_SHARING.search(between)) and not _SHARING_WORDS.sub("", _SHARING.sub("", between)).strip(" :()")


_LABEL = re.compile(r"냉방|난방|능력|용량|정격|cooling|heating|\b[ch]\b")


def _labeled(before: str) -> bool:
    """숫자 바로 앞이 용량 이름인가: '냉방 28', '냉방능력은 28'. '실외기 2'는 아니다."""
    label = None
    for label in _LABEL.finditer(before):
        pass
    return label is not None and not _LABEL_WORDS.sub("", before[label.end():]).strip(" :()")


_LABEL_END = re.compile(r"(?:냉방|난방|능력|용량|정격|cooling|heating)\s*(?:[(\[][^()\[\]]*[)\]])?\s*:?\s*$")


# 용량 머리글 바로 뒤의 숫자를 값으로 보는 경우. ')' 꼴('28)', '(28)')은 뒤가 '28) 이상'처럼 끝나야 하고 ('1) 냉방'의 1은 번호다)
# '.' 꼴은 뒤가 '28. 난방능력(kW)'처럼 그 자체로 머리글이어야 한다
_VALUE_NEXT_PAREN = re.compile(r"\s*(?:$|이상|이하|초과|미만|[,/])")
_VALUE_NEXT_DOT = re.compile(r"\s*[가-힣a-z]*(?:냉방|난방|능력|용량)[가-힣a-z]*\s*[(\[:]")


def _drop_item_number(m: re.Match) -> str:
    """앞에서 연 괄호를 닫는 숫자('(냉방 28 kW, 32) 이상')와 용량 머리글 바로 뒤에서 값처럼 끝나는 숫자('냉방능력(kW) : (28) 이상',
    '냉방능력(kW) 28. 난방')는 값이라 남긴다. '냉방능력(kW) 1) 실내기 28'의 1은 번호다."""
    before = m.string[:m.start()]
    if _LABEL_END.search(before) and (_VALUE_NEXT_PAREN if m.group()[-1] == ")" else _VALUE_NEXT_DOT).match(m.string, m.end()):
        return m.group()
    closes = m.group()[0] != "(" and m.group()[-1] == ")" and before.rfind("(") > before.rfind(")")
    return m.group() if closes else ";"


def _quote_numbers(quote: str, unit: str) -> set[float]:
    """인용문에서 이 단위의 값으로 볼 수 있는 숫자. 숫자에 단위가 붙어 있으면 그 단위가 같아야 한다.
    단위가 없는 숫자는 다음일 때만 받는다 ('3상 380V, 냉방 28 kW'의 3처럼 다른 숫자의 kW를 빌리지 않게)
      - 단위가 머리글처럼 숫자와 떨어져 있다: '냉방능력(kW) 28.0'
      - 바로 뒤 숫자와 단위를 나눠 쓴다: '23/26 kW', '냉방 28, 난방 31.5 kW'. 쉼표로 이으면 앞 숫자에도 용량 이름이 있어야
        한다 ('실외기 2, 냉방 28 kW'의 2는 수량이다). '28부터 32 kW', '28 혹은 31.5 kW'도 같다
      - 같은 단위의 값 바로 뒤에서 괄호나 문장이 끝난다: '(28 kW, 32)'"""
    q = re.sub("[①-⑳㉑-㉟㊱-㊿]", ";", normalize_text(quote))      # NFKC가 ①을 1로 바꾸기 전에 뺀다
    q = unicodedata.normalize("NFKC", q).lower().replace("|", " ")
    q = re.sub(r"(?<=kcal)\s*/\s*|\s*/\s*(?=(?:hr?|min|ton|rt|(?:m|ft)\d?)(?![a-z\d])(?!\s*[:\d]))", "/", q)
    q = re.sub(r"(\.\d+),(?=\d+\.\d)", r"\1, ", q)       # '28.0,31.5 kW'는 값 둘이다
    q = _ITEM_NUMBER.sub(_drop_item_number, q)
    want = _unit_fold(unit).replace("/hr", "/h")
    found = list(_QUOTE_NUMBER.finditer(q))
    header = _unit_in_quote(unit, _QUOTE_NUMBER.sub(" ", q))
    ok = [(m.group(2) or m.group(3) or "").replace("/hr", "/h") for m in found]
    gaps = [q[a.end() if a else 0:b.start()] for a, b in zip([None, *found], found)]        # 숫자마다 바로 앞 글자
    labeled = []
    for i, gap in enumerate(gaps):      # '냉방 23, 28, 32 kW'의 28은 앞 숫자의 이름을 잇는다
        labeled.append(_labeled(gap) or (i > 0 and not ok[i - 1] and labeled[-1] and not gap.strip(" ,/")))
    for i in reversed(range(len(found) - 1)):
        if not ok[i] and _shares_unit(gaps[i + 1]) and (labeled[i] or not re.search("[,;]|부터|혹은", gaps[i + 1])):
            ok[i] = ok[i + 1]
    for i in range(1, len(found)):
        if not ok[i] and gaps[i].strip() in (",", "/") and re.match(r"\s*(?:[).]|$)", q[found[i].end():]):
            ok[i] = ok[i - 1]
    values = {parse_number(m.group(1)) for m, u in zip(found, ok) if not want or u == want or (not u and header)}
    return values - {None}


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
                         item: str = "", clause_no: str = "") -> str | None:
    """G2 (D-021) + 값 근거. 문제 없으면 None (보류 코드는 AI_NO_EVIDENCE).
    값 근거는 설계서보다 엄격한 곳: 모델명은 인용문 안에 영숫자 경계로, 용량은 숫자와 단위(unit)가 모두 인용문 안에
    있어야 한다. piping_mode는 D-021 부분 문자열 일치만 본다.
    clause_no를 주면 인용문 맨 앞에 있는 그 조항의 소수점 번호('1.1 냉방능력(kW) 28')는 용량 숫자로 세지 않는다.
    바로 뒤에 용량 단위가 오면('1.5 kW 이상') 번호가 아니라 값이다.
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
        if normalize_text(unit) and not _unit_in_quote(unit, quote):
            return f"용량 단위 '{unit}'가 인용문에 없음 (9,000 W를 kW로 읽는 것 같은 단위 오류)"
        # 붙여 읽은 숫자(numbers)에도 있어야 한다: '5. 6 kW'의 6, 표 'AC-1 | 2'의 2처럼 잘린 조각을 막는다
        own = re.search(r"(\d+(?:\.\d+)+)(?:#\d+)?$", clause_no)
        # 뒤에 용량 단위가 바로 오면 조항 번호가 아니라 값이다 ('1.5 kW 이상')
        unit_next = r"(?!\s*[(\[]?\s*(?:k?w|㎾|kcal|hp|rt)(?![a-z]))"
        body = re.sub(rf"^{re.escape(own[1])}(?!\d|\.\d){unit_next}\.?", "", q, flags=re.I) if own else q
        found = {float(n) for n in numbers(body)} & _quote_numbers(body, unit)
        missing = [n for n in nums if float(n) not in found]
        if missing:
            return f"용량 숫자 {missing}가 인용문에 없거나 단위가 '{unit}'가 아님"
    return None
