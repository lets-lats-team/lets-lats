"""S2 계통도 층 수 후보. 도면 글자 맨 앞의 층 표기에서 지상 층 개수를 세어 A04 suggestedInputs.floorCount로 낸다(D-060).

shortcut: 블록 정의 안의 고정 글자와 계통도 영역은 보지 않고 모델 공간 전체 글자에서 센다. S3(PR 12)에서 개체 위치가 생기면 다시 본다.
shortcut: 범위 표기(`1~4층`)는 읽지 않는다. 실제 도면 세 장에 없다.
"""
import re
import unicodedata

MAX_LINE = 20                   # 공백을 뺀 길이. 층 라벨과 도면 제목은 들어오고 주기 문장은 빠진다
# 표기 뒤는 줄 끝, 공백, 한글, 닫는 괄호만. `150 F/D`, `RF-1`, `30F(냉방)`이 빠진다. 공백 뒤 `~`는 범위 표기라 뺀다
_TAIL = r"(?!\s*~)(?=$|[\s가-힣)\]])"
# 대안은 긴 표기를 먼저 두고 원자 그룹으로 묶는다. 짧은 쪽이 먼저 맞으면 `1FL`, `PH1`이 빠진다.
# 긴 표기가 뒤 글자 때문에 실패할 때 짧은 표기로 다시 맞으면 `옥상층-1`이 `옥상`이 된다
_BASEMENT = re.compile(r"(?>지하\s*(\d+)\s*(?>층|F)|B-?(\d+)\s*(?>FL|F|층))" + _TAIL, re.IGNORECASE)
_ROOF = re.compile(r"(?>R/F|R\.F|ROOF|RF|P\.H|PH\d+|PH|지붕층|옥상층|옥상|옥탑\d+층|옥탑)" + _TAIL, re.IGNORECASE)
_ABOVE = re.compile(r"(?:지상\s*)?(\d+)\s*(?>FL|F|층)" + _TAIL, re.IGNORECASE)
_LEAD = re.compile(r"^(?:[^\w+\-−]|_)+")   # 줄 앞의 공백, 기호, 밑줄, 여는 괄호. `-1층`, `−1F`의 부호는 남긴다
_FORMAT = re.compile(r"%%[UOK]", re.IGNORECASE)  # MTEXT에는 plain_text()가 벗기지 않는 밑줄, 윗줄, 취소선 코드
_UNICODE = re.compile(r"\\U\+([0-9A-F]{4})", re.IGNORECASE)    # DXF의 문자 표기(`\U+CE35`는 `층`)


def _lines(doc):
    for entity in doc.modelspace():
        kind = entity.dxftype()
        if kind in ("TEXT", "MTEXT"):
            yield from entity.plain_text().splitlines()
        elif kind == "INSERT":
            for attrib in entity.attribs:
                # 여러 줄 속성은 plain_text()가 첫 줄만 준다
                text = attrib.virtual_mtext_entity() if attrib.has_embedded_mtext_entity else attrib
                yield from text.plain_text().splitlines()


def floor_count_candidate(doc) -> dict | None:
    """`{"value": 지상 층 개수, "evidenceText": "B1F, 1층, 2층, RF"}`. 지상 표기가 없으면 None"""
    basement: dict[int, str] = {}
    above: dict[int, str] = {}
    roof: str | None = None
    for raw in _lines(doc):
        line = _UNICODE.sub(lambda m: chr(int(m.group(1), 16)), raw.replace("\x00", ""))
        line = unicodedata.normalize("NFC", _FORMAT.sub("", line))
        if len(re.sub(r"\s", "", line)) > MAX_LINE:      # 기호를 벗기기 전 길이로 잰다
            continue
        line = _LEAD.sub("", line)
        if not line:
            continue
        if m := _BASEMENT.match(line):
            floor, target = int(m.group(1) or m.group(2)), basement
        elif m := _ROOF.match(line):
            roof = roof or _label(m)
            continue
        elif m := _ABOVE.match(line):
            floor, target = int(m.group(1)), above
        else:
            continue
        if floor >= 1:
            target.setdefault(floor, _label(m))
    if not above:
        return None
    labels = [basement[k] for k in sorted(basement, reverse=True)] + [above[k] for k in sorted(above)] + [roof] * bool(roof)
    return {"value": len(above), "evidenceText": ", ".join(labels)}


def _label(m: re.Match) -> str:
    return re.sub(r"\s", "", m.group(0)).upper()
