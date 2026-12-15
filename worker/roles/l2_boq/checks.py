"""L2 역할 검사 (AI 설계 v0.8 8장 G2, G3, 11.4 계약 1.2 L2 행). 판정은 코드가 한다.

G2 근거   머리글 행 (find_header_row): 수량 열 글자가 수량 머리글 단어(수량, 물량, QTY, Q'TY, QUANTITY)인 행을 먼저
          찾고(한 줄, 2줄 병합 순), 없으면 품명 열과 수량 열에 모두 글자가 있는 첫 행, 2줄 병합 머리글 순으로 찾는다.
          단어 밖 머리글(대수, 개수)도 받되 수량 글자가 숫자인 행(품목 행)은 머리글이 아니다. columns의 열 문자마다
          그 행(2줄 머리글일 때만 바로 아래 행까지)에 원문이 있어야 한다 (없으면 AI_NO_EVIDENCE).
          rows의 행 번호는 이 묶음이 보낸 행이어야 한다.
G3 값     품명(item), 수량(qty) 열은 꼭 있어야 하고, item, spec, unit, qty 가운데 비어 있지 않은 열 문자는
          서로 겹치면 안 된다 (AI_OUT_OF_DOMAIN). 수량 열 머리글이 단가, 금액, 재료비, 노무비, 경비여도 같다.
          ITEM 행은 kind가 있어야 하고 품명 칸이 비면 안 된다. EQUIPMENT 품목은 수량 칸이 숫자여야 한다
          (장비 대수는 class ITEM ∧ kind EQUIPMENT 행의 수량만 더한다).
수량 시트 필터 (L2 모듈 내부 상수): 시트 이름에 일위대가, 단가대비, 원가계산, 집계표가 들어 있으면
          prepare에서 작업을 만들지 않고 건너뛴다. 단가 시트의 품목이 장비 대수에 섞이지 않게 한다.
          실별 부하 계산표(load_calculation_sheet)도 건너뛴다. 장비를 고른 근거표라 세면 내역과 겹친다.
시트 모양 (sheet_shape,설계 밖 제안): 부하 신호가 없으면 PLAIN,알려진 부하표 모양이면 LOAD_KNOWN,
          부하 신호는 있는데 모양이 안 맞으면 AMBIGUOUS. AMBIGUOUS 시트만 E1이 판단한다.
"""
from __future__ import annotations

import math
import re

from openpyxl.utils.cell import column_index_from_string

from .sheets import is_col_letter

COLUMN_ROLES = ("item", "spec", "unit", "qty")
ROW_CLASSES = ("SECTION", "ITEM", "SUBTOTAL")
ROW_KINDS = ("EQUIPMENT", "PIPE", "OTHER")
NO_KIND = "NONE"      # 스키마에서 null 대신 쓰는 글자 (허용 type에 null이 없음). 저장 값에서는 None
NON_QTY_NAME_WORDS = ("일위대가", "단가대비", "원가계산", "집계표")
QTY_HEADER_WORDS = ("수량", "물량", "QTY", "Q'TY", "QUANTITY")   # is_qty_header: 공백 지운 대문자 글자에서 찾음
_PRICE_HEADER = re.compile(r"단가|금액|재료비|노무비|경비(?!실)")
_NOTE = re.compile(r"별도|포함|제외|미정|협의")      # 품목의 수량 칸에 적는 말 ('단가별도')
_PRICE_END = re.compile(r"(?:단가|금액|재료비|노무비|경비)$")
# 금액 낱말 뒤에 오는 꼬리: 합계, 계, '/대' '/EA' 같은 단위, 괄호로 감싼 단위 '(원)' '(천원)' '(원/대)'
_PRICE_TAIL = re.compile(r"(?:단가|금액|재료비|노무비|경비)(?:합계|계|/[^()（）\[\]/]*|[(（\[][^)）\]]*[)）\]])*$")
_QTY_AND_PRICE = re.compile(r"(?:수량|물량|QTY|Q'TY|QUANTITY)(?:및|/|,|&)금액", re.I)     # 수량과 금액을 묶은 머리글
ITEM_HEADERS = ("품명", "품목", "명칭", "공종명", "장비명", "기기명", "자재명")   # 공백 지운 머리글의 앞부분
# 품명 표기가 낯설어도 내역표로 볼 머리글. '단위(대)'는 맞고 부하표 제목 줄의 '단위(kW)', '단위부하'는 아니다
_TABLE_HEADER = re.compile(r"규격(?:[(（\[].*)?|단위(?:[(（\[].*(?:[대개식조]|EA|SET).*)?", re.I)
_MODEL_HEADER = re.compile(r"모델(?:명|번호|코드|$|[(/])")
_TOTAL = re.compile(r"합계|소계|총계|^계(?:$|[(（])")   # 합계 줄의 첫 칸 ('기기 합계 | 총 수량')
_TOTAL_LABEL = re.compile(r"(?:합계|소계|총계|계)(?:$|[(（])")   # 합계 수량 칸 ('선정 수량 계(대)')
# 표의 첫 열로 흔한 머리글. 선정 칸 줄의 면적, 부하 열 쪽에 있으면 새 표다 ('기기 | 형식 | ... | 수량')
_TABLE_START = ("기기", "장비", "형식", "구분", "번호", "순번", "품목", "공종")
HEAD_EXTRA_ROWS = 2        # 부하표 머리글 첫 행 아래로 머리글 영역에 넣는 줄 수 (세 줄 머리글까지)
LOAD_HEADERS = (("호실", "실명"), ("면적",), ("부하",))
LOAD_SIGNAL = LOAD_HEADERS[1:]   # 부하 신호는 면적과 부하만 본다 ('호실 면적' 칸도 면적 칸)
LOAD_SIGNAL_ROWS = 12      # 부하 신호를 찾는 앞쪽 행 수 (비어 있지 않은 행)
SELECTION_WORDS = ("선정",)
KNOWN_SELECTION_WORDS = ("선정", "실내기", "실외기", "장비")   # 알려진 모양 C2: 선정 칸 윗줄 제목
# 천 단위 쉼표만 숫자로 본다 ('1,200', '-1,234.5', '1234'). '1,2', '1,2,3', '1,', ',100'은 숫자가 아니다
_NUM = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
# 숫자 데이터 칸 (공백 지운 글자): 숫자 하나에 면적, 부하, 수량 단위가 붙을 수 있다. '1층 수량', '1F'는 머리글이다
_DATA = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:㎡|M2|KW|W|KCAL/H|RT|대|개|EA|SET|식|조)?$", re.I)
_CELL = re.compile(r"^([A-Z]{1,3})(\d+)$")


def non_qty_sheet(name: str) -> str | None:
    """수량 시트가 아닌 이름이면 사유, 아니면 None."""
    squashed = "".join(name.split())
    hit = next((w for w in NON_QTY_NAME_WORDS if w in squashed), None)
    return f"시트 이름 '{name}'에 '{hit}' — 수량 시트가 아님 (단가, 금액 시트는 장비 대수에 넣지 않음)" if hit else None


def load_hits(texts: list[str], groups=LOAD_HEADERS) -> set[tuple[str, ...]]:
    """낱말 묶음(기본 LOAD_HEADERS) 가운데 이 칸들에 있는 것. 한 칸에 두 묶음 이상이 모이면(제목 칸) 세지 않는다."""
    hits = [[words for words in groups if any(w in t for w in words)] for t in texts]
    return {hit[0] for hit in hits if len(hit) == 1}


def load_signal(rows: dict[int, dict[str, str]]) -> bool:
    """부하 신호: 비어 있지 않은 앞 12행 안에 면적이 든 칸과 부하가 든 칸이 서로 다른 칸으로 있다. 호실 칸은 보지 않는다."""
    found = set()
    for r in sorted(rows)[:LOAD_SIGNAL_ROWS]:
        found |= load_hits(["".join(t.split()) for t in rows[r].values()], LOAD_SIGNAL)
    return set(LOAD_SIGNAL) <= found


def _squashed(cells: dict[str, str]) -> dict[str, str]:
    """비어 있지 않은 칸의 공백 지운 글자."""
    return {c: "".join(t.split()) for c, t in cells.items() if t.strip()}


def _load_heads(rows: dict[int, dict[str, str]]) -> dict[int, int]:
    """부하표 머리글 영역: 행 → 그 영역의 첫 행. 숫자 없는 면적이나 부하 머리글 행(수량 칸이 함께 있으면 면적과 부하가 모두
    있어야 한다)에서 시작해 빈 행 없이 바로 이어지는 HEAD_EXTRA_ROWS줄까지다(두 줄로 나뉜 면적, 부하 머리글, 단위 줄, 선정 칸
    제목과 아랫줄). 면적, 부하 열이나 그 왼쪽 칸에 숫자가 든 줄('101호', '30')은 데이터라 영역이 끝난다.
    shortcut: '면적(m2)'처럼 머리글에 숫자가 있거나 부하 머리글 위에 시트 제목 줄이 있으면 선정 칸을 못 찾아 부하표 답이
    보류된다(안전한 쪽). 실제 자료에서 자주 나오면 단위 표기를 지우고 보거나 제목 줄을 건너뛴다."""
    out, start, edge = {}, None, 0
    for r in sorted(rows):
        cells = _squashed(rows[r])
        if start is not None and r - 1 in out and r - start <= HEAD_EXTRA_ROWS and cells and not any(
                ch.isdigit() for c, t in cells.items() if column_index_from_string(c) <= edge for ch in t):
            out[r] = start
            edge = max([edge] + [column_index_from_string(c) for c, t in cells.items() if load_hits([t], LOAD_SIGNAL)])
            continue
        start = None
        texts = list(cells.values())
        hits = load_hits(texts, LOAD_SIGNAL)
        if hits and not any(ch.isdigit() for t in texts for ch in t) and (
                hits == set(LOAD_SIGNAL) or not any(is_count_header(t) for t in texts)):
            start, out[r] = r, r
            edge = max(column_index_from_string(c) for c, t in cells.items() if load_hits([t], LOAD_SIGNAL))
    return out


def selection_header_rows(rows: dict[int, dict[str, str]]) -> set[int]:
    """부하표의 장비 선정 칸 아랫줄 머리글(장비명, 단위, 수량, 모델명). 이 줄의 품명, 수량 머리글은 내역표 근거로 보지 않는다.
    부하표 머리글 영역(_load_heads)의 첫 행이 아니고, 영역 첫 행에 품명 칸이 없고, 이 행에 금액 칸이 없으며, 다음 가운데
    하나다. 영역 첫 행에 호실(실명) 칸이 있고 품명, 수량, 모델명, 규격, 단위 머리글이 모두 영역의 면적, 부하 열보다 오른쪽에
    있으며, 면적, 부하 열과 그 왼쪽 칸(단위 '(평)', 'kcal/평' 자리)에 표 첫 열 머리글(기기, 장비, 형식, 구분, 번호 등)이 없다. 또는 영역 첫 행이 제목 한 칸이 아니고 선정 칸 제목(선정, 실내기, 실외기, 장비)이 있으며, 이 행에 모델명과 수량 칸만
    있다(알려진 모양 C2, C3, 표본 C형).
    선정 칸을 놓치면 E1의 부하표 답이 보류된다(안전한 쪽). 그래서 빈 행이나 데이터 행 뒤의 머리글은 선정 칸으로 보지 않는다."""
    heads = _load_heads(rows)
    out = set()
    for r, start in heads.items():
        head = _squashed(rows[start])
        if r == start or any(t.startswith(ITEM_HEADERS) for t in head.values()):
            continue
        texts = _squashed(rows[r])
        if any(_price_label(t) for t in texts.values()):
            continue
        load_cols = [column_index_from_string(c) for b in range(start, r + 1) if heads.get(b) == start
                     for c, t in _squashed(rows[b]).items() if load_hits([t], LOAD_SIGNAL)]
        marks = [column_index_from_string(c) for c, t in texts.items() if t.startswith(ITEM_HEADERS)
                 or is_count_header(t) or _MODEL_HEADER.match(t) or _TABLE_HEADER.fullmatch(t)]
        pure = all(_MODEL_HEADER.match(t) or is_count_header(t) for t in texts.values())
        titled = len(head) > 1 and any(w in t for t in head.values() for w in KNOWN_SELECTION_WORDS)
        room = LOAD_HEADERS[0] in load_hits(list(head.values()))      # 호실 칸 ('호실별 냉방부하' 제목 칸은 아니다)
        edge = max(load_cols)
        left = not any(t.startswith(_TABLE_START) for c, t in texts.items() if column_index_from_string(c) <= edge)
        if marks and (room and left and min(marks) > edge or pure and titled):
            out.add(r)
    return out


def separate_table_rows(rows: dict[int, dict[str, str]]) -> list[int]:
    """따로 붙은 장비표의 머리글로 볼 행: 수량 머리글(대수, 개수 포함, 금액 열 제외)이 있는 행은 모두 장비표 머리글이다(부하표
    위든 아래든, 두 줄 머리글이면 수량 칸이 있는 줄). ※로 시작하는 칸과 숫자 데이터 칸('2', '30㎡')은 보지 않는다.
    다음 줄만 뺀다. 부하표의 선정 칸 아랫줄(selection_header_rows), 호실, 면적, 부하가 함께 있는 부하표 머리글 한 줄,
    합계 줄(첫 칸이 수량 머리글이 아닌 합계 표기 '기기 합계 | 총 수량', 또는 숫자 칸이 있으면서 첫 칸이나 수량 칸이 합계
    표기인 줄 '선정 수량 합계 | 1', '기기 | 선정 수량 계(대) | 1').
    애매한 줄을 새 표로 잘못 보면 시트가 E1으로 가고 부하표 답이 보류된다(안전한 쪽). 놓치면 시트 전체가 빠지므로 넓게 잡는다."""
    selection = selection_header_rows(rows)
    out = []
    for r in sorted(rows):
        texts = [t for t in _squashed(rows[r]).values() if not t.startswith("※")]
        labels = [t for t in texts if not _DATA.match(t)]
        if r in selection or not any(is_count_header(t) for t in labels):
            continue
        if len(load_hits(labels)) == len(LOAD_HEADERS):
            continue      # 부하표 머리글 한 줄 (호실, 면적, 부하 옆의 선정 칸 형식, 수량)
        first = labels[0]
        total = _TOTAL.search(first) and not is_count_header(first) or len(labels) < len(texts) and (
            _TOTAL.search(first) or any(is_count_header(t) and _TOTAL_LABEL.search(t) for t in labels))
        if not total:
            out.append(r)
    return out


def sheet_shape(rows: dict[int, dict[str, str]], header_rows: list[int]) -> str:
    """PLAIN 부하 신호 없음, LOAD_KNOWN 알려진 부하표 모양, AMBIGUOUS 부하 신호는 있는데 모양이 안 맞음 (E1이 판단).
    부하 신호가 있으면 내역 머리글이 분명해 보여도 바로 읽지 않는다(장비 선정 칸과 모양으로 가를 수 없다). E1이 부하표라고
    답하면 내역 머리글 근거로 보류된다(sheet_kind._judge)."""
    if not load_signal(rows):
        return "PLAIN"
    return "LOAD_KNOWN" if load_calculation_sheet(rows, header_rows, known=True) else "AMBIGUOUS"


def load_calculation_sheet(rows: dict[int, dict[str, str]], header_rows: list[int], known: bool = False) -> bool:
    """실별 부하 계산표인가: 머리글 후보 행에 호실(실명), 면적, 부하가 서로 다른 칸으로 모두 있고(제목 한 칸에 모인 낱말은
    세지 않는다), 시트 어디에도 품명이나 규격, 단위('단위(대)' 포함) 머리글 칸이 없다. 모델명이나 수량(대수, 개수)이 호실과
    같은 행에 있으면 내역표일 수 있다(부하 계산표는 장비 선정 칸 아랫줄에 둔다). 호실 행이 아니어도 시트 어느 행이든 수량 칸이
    금액 칸과 같은 행에 있거나, 모델명 칸과 같은 행이면서 그 행이 장비 선정 칸 바로 아랫줄이 아니면 내역표다(수량 칸은 금액 칸이
    아닌 '수량', '대수', '개수' 칸이다. '금액(수량×단가)'는 금액 칸). 내역표가 섞였을 수 있는 시트는 건너뛰지 않는다.
    머리글 후보 밖(6행 이후)의 내역표 머리글은 열 검사가 보지 않는다. 그 열의 머리글이 후보 행에 없으면 check_columns가
    AI_NO_EVIDENCE로 보류하지만 앞쪽 부하표 머리글과 열이 겹치면 그 글자를 머리글로 본다(분석 전에도 같았다).

    known=True는 알려진 부하표 변형도 받는다 (sheet_shape 전용,설계 밖 제안).
    C2 선정 칸 윗줄 제목이 실내기,실외기,장비여도 된다. C3 그 제목이 두 줄 위에 있어도 된다 (부하 데이터 아래의 새 표는 separate_table_rows가 먼저 가른다).
    C5 ※로 시작하는 비고 칸은 보지 않는다. 선정 칸의 금액 열(C4)은 받지 않는다 (옆의 금액 내역표와 가를 수 없어 E1에 맡긴다).
    C6 호실,면적,부하가 모두 있는 행은 앞 5행 밖이어도 머리글로 본다 (층별로 되풀이한 표)."""
    if separate_table_rows(rows):
        return False      # 부하표 아래에 따로 붙은 장비표가 있으면 시트를 통째로 건너뛰지 않는다
    found = set()
    info = {}
    for r, cells in rows.items():
        texts = ["".join(t.split()) for t in cells.values()]
        if known:
            texts = [t for t in texts if not t.startswith("※")]
        if any(t.startswith(ITEM_HEADERS) or _TABLE_HEADER.fullmatch(t) for t in texts) or any(_QTY_AND_PRICE.search(t) for t in texts):
            return False      # 품명 머리글이나 '수량 및 금액' 머리글이 있으면 내역표가 섞인 시트다
        here = set()
        hits = load_hits(texts)
        if r in header_rows or known and len(hits) == len(LOAD_HEADERS):   # 부하표 낱말은 머리글 후보 행에서만 찾는다 (known은 C6 되풀이 머리글도)
            here = hits
            found |= here
        info[r] = (texts, here)
    words = KNOWN_SELECTION_WORDS if known else SELECTION_WORDS

    def selection_above(r: int, k: int) -> bool:
        if k == 2 and r - 1 not in rows:
            return False      # 두 줄 위 제목은 가운데 칸 제목 행이 있을 때만 (빈 행 아래는 새 표)
        above = info.get(r - k)
        return bool(above) and LOAD_HEADERS[0] in above[1] and any(w in t for t in above[0] for w in words)

    for r, (texts, here) in info.items():      # 내역표 머리글은 시트 전체 행에서 찾는다
        counts = [is_count_header(t) for t in texts]
        model = any(_MODEL_HEADER.match(t) for t in texts)
        if LOAD_HEADERS[0] in here and (any(counts) or model):
            return False
        if not any(counts):
            continue
        if any(_price_label(t) for t in texts):
            return False      # 수량 칸에 금액 칸이 붙어 있으면 부하표가 아니라 내역표다
        selection = selection_above(r, 1) or known and selection_above(r, 2)
        if model and not selection:
            return False      # 모델명, 수량이 장비 선정 칸 바로 아랫줄이 아니면 부하표의 선정 칸이 아니다
    return len(found) == len(LOAD_HEADERS)


def norm_columns(cols: dict) -> dict[str, str]:
    return {k: "".join(str(cols.get(k, "") or "").split()).upper() for k in COLUMN_ROLES}


def is_qty_header(text: str) -> bool:
    """수량 머리글 단어인가: 공백을 지우고 대소문자 무시, 수량, 물량, QTY, Q'TY, QUANTITY 가운데 하나를 포함."""
    squashed = "".join((text or "").split()).upper()
    return any(w in squashed for w in QTY_HEADER_WORDS)


def _outside(text: str) -> str:
    return re.sub(r"[(（\[].*?[)）\]]", "", text)


def _count_label(text: str) -> bool:
    """대수를 적는 열의 머리글인가 (공백 지운 글자). 수량 낱말이나 대수, 개수. 세대수는 아니다."""
    return is_qty_header(text) or re.search(r"(?:(?<!세)대수|개수)$", _outside(text)) is not None


def _ends_with_price(text: str) -> bool:
    """괄호 안팎 어느 쪽이든 금액 낱말로 끝나는가. '금액(원)', '수량(단가)'는 맞고 '단가별도'는 아니다."""
    return any(_PRICE_END.search(part) for part in re.split(r"[()（）\[\]]", text))


def _price_label(text: str) -> bool:
    """금액 열의 머리글인가 (공백 지운 글자). '수량당 단가', '수량×단가'는 맞고 '수량(단가 별도)'는 아니다."""
    outside = _outside(text)
    return (_PRICE_HEADER.search(outside) is not None or _ends_with_price(text)
            or (_PRICE_HEADER.search(text) is not None and not _count_label(outside)))


def is_count_header(text: str) -> bool:
    """공백을 지운 수량 머리글에서 금액 열을 뺀다."""
    return _count_label(text) and not _price_label(text)


def _row_texts(cells: dict[str, str], r: int) -> list[str]:
    """그 행의 보이는 글자들 (빈 칸 제외)."""
    out = []
    for a, t in cells.items():
        m = _CELL.match(a)
        if m and int(m.group(2)) == r and t:
            out.append(t)
    return out


def find_header_row(cols: dict[str, str], cells: dict[str, str], header_rows: list[int]) -> tuple[int | None, bool]:
    """(머리글 행, 2줄 머리글인가). 앞 순위에서 찾으면 뒤 순위는 보지 않는다.
    0순위 (수량 머리글 단어 우선, is_qty_header)
      1) 한 줄: 같은 행에 품명 열 글자가 있고 수량 열 글자가 수량 머리글 단어인 첫 행
         (한 줄 머리글 우선. 1행 공사명이 2행 '수량'을 끌어당기지 않게)
      2) 2줄: 아래 '2줄 머리글 조건'을 만족하고 수량 원문이 수량 머리글 단어인 첫 행
    0순위가 없을 때 (대수, 개수처럼 단어 목록 밖 머리글 호환. 수량 글자가 숫자인 행은 뺀다)
      1순위: 한 줄, 같은 행에 품명 열과 수량 열 글자가 모두 있는 첫 행
      2순위: 2줄, 아래 조건을 만족하는 첫 행
    2줄 머리글 조건 (r행과 r+1행이 한 머리글. 병합 셀은 openpyxl에서 왼쪽 위 칸에만 값이 있다)
      - 품명 열 글자가 r행에 있다 (세로 병합 머리글은 위 칸에 값이 있다. 제목 줄과 아래 행 머리글을 묶지 않게)
      - r행은 단독 셀 제목 줄이 아니다 (비어 있지 않은 칸이 2개 이상)
      - r+1행이 머리글 후보 안에 있고, 비어 있지 않은 칸이 2개 이상이며, 숫자 칸이 하나도 없다 (데이터 행, 공종 제목 행 차단)
      - 품명, 수량 머리글 원문이 숫자가 아니다"""
    item, qty = cols["item"], cols["qty"]
    if not (item and qty):
        return None, False

    def is_label(text: str) -> bool:
        return bool(text) and parse_qty(None, text) is None

    def qty_word(text: str) -> bool:
        return is_label(text) and is_qty_header(text)

    def same_row(r: int, ok) -> bool:
        return is_label(cells.get(f"{item}{r}", "")) and ok(cells.get(f"{qty}{r}", ""))

    def two_line(r: int, ok) -> bool:
        if r + 1 not in header_rows or not is_label(cells.get(f"{item}{r}", "")):
            return False
        if len(_row_texts(cells, r)) < 2:
            return False
        below = _row_texts(cells, r + 1)
        if len(below) < 2 or any(parse_qty(None, t) is not None for t in below):
            return False
        return ok(header_text(cells, r, qty, header_rows, two_line=True))

    for test, ok, two in ((same_row, qty_word, False), (two_line, qty_word, True),
                          (same_row, is_label, False), (two_line, is_label, True)):
        hit = next((r for r in header_rows if test(r, ok)), None)
        if hit is not None:
            return hit, two
    return None, False


def header_row(cols: dict[str, str], cells: dict[str, str], header_rows: list[int]) -> int | None:
    """머리글 행 번호만 (find_header_row 참고)."""
    return find_header_row(cols, cells, header_rows)[0]


def header_text(cells: dict[str, str], hr: int | None, letter: str, header_rows: list[int], two_line: bool = True) -> str:
    """그 열의 머리글 원문: 머리글 행의 글자. 2줄 머리글(two_line)이고 비었으면 바로 아래 행(후보 행 안일 때).
    한 줄 머리글이면 아래 행(첫 데이터 행)을 절대 보지 않는다."""
    if hr is None or not letter:
        return ""
    for r in ((hr, hr + 1) if two_line else (hr,)):
        if r in header_rows and (t := cells.get(f"{letter}{r}", "")):
            return t
    return ""


def check_columns(cols: dict[str, str], cells: dict[str, str], header_rows: list[int]) -> tuple[str | None, str, int | None]:
    """(보류 코드, 사유, 머리글 행). 문제 없으면 (None, "", 행)."""
    for role in ("item", "qty"):
        if not cols[role]:
            return "AI_OUT_OF_DOMAIN", f"{role} 열이 없음 (품명, 수량 열은 꼭 있어야 함)", None
    bad = [f"{role}={v}" for role, v in cols.items() if v and not is_col_letter(v)]
    if bad:
        return "AI_OUT_OF_DOMAIN", f"열 문자가 아님: {bad}", None
    used = [(role, cols[role]) for role in COLUMN_ROLES if cols[role]]
    dup = sorted({v for _, v in used if sum(1 for _, w in used if w == v) > 1})
    if dup:
        roles = [f"{role}={v}" for role, v in used if v in dup]
        return "AI_OUT_OF_DOMAIN", f"역할 열이 서로 겹침: {roles} (한 열은 한 역할만)", None
    hr, two = find_header_row(cols, cells, header_rows)
    if hr is None:
        return "AI_NO_EVIDENCE", (f"머리글 후보 행에 품명 열 {cols['item']}과 수량 열 {cols['qty']}의 머리글이 함께 있는 행이 없음"
                                  " (2줄 머리글이면 바로 아래 행까지 봄)"), None
    # 윗줄이 '합계'이고 아랫줄이 '금액'인 병합 머리글도 있어 수량 낱말이 없으면 바로 아래 행까지 본다.
    # 아래 행의 수량 칸만 본다: 숫자이면 품목 행이라 금액 머리글이 아니고 숫자가 아니면 머리글 줄이다 (다른 칸의 호실 번호는 보지 않는다).
    # 머리글 줄에서는 '부가세 포함 금액(천원)', '부가세 별도 단가/EA'처럼 금액 낱말로 끝나는 말만 '별도', '포함'이 있어도 금액으로 본다.
    # 윗줄이 금액 머리글이면 '수량 및 금액' 아래 수량, 대수, 개수만 수량 열이다 ('수량당 단가' 아래 '수량'은 금액 열)
    head, below = ("".join(cells.get(f"{cols['qty']}{r}", "").split()) if r in header_rows else "" for r in (hr, hr + 1))
    if not _price_label(head):
        note = _NOTE.search(_outside(below) or below)
        below_price = _price_label(below) and (not note or _PRICE_TAIL.search(below))
        head = below if not _count_label(head) and below_price else ""
    elif _count_label(head) and _QTY_AND_PRICE.search(head) and _count_label(below) and not _price_label(below):
        head = ""
    if head:
        return "AI_OUT_OF_DOMAIN", f"수량 열 {cols['qty']}의 머리글 '{head}'은 금액 열임", hr
    missing = [f"{role}={v}" for role, v in cols.items() if v and not header_text(cells, hr, v, header_rows, two)]
    if missing:
        where = f"머리글 행 {hr}~{hr + 1}(2줄 머리글)" if two else f"머리글 행 {hr}(한 줄 머리글)"
        return "AI_NO_EVIDENCE", f"{where}에 그 열의 원문이 없음: {missing}", hr
    return None, "", hr


def parse_qty(raw, text: str) -> float | None:
    """수량 셀 → 숫자. 숫자 셀은 그대로, 글자는 '1,234', '-12.5' 모양만 (천 단위 쉼표만). 유한하지 않으면 None.
    음수는 원본 그대로 둔다 (공제, 고재 행. S25 정답 -912). 장비 행의 음수는 module이 보류한다."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        x = float(raw)
    elif text and _NUM.match(text.strip()):
        x = float(text.strip().replace(",", ""))
    else:
        return None
    return x if math.isfinite(x) else None


def norm_kind(cls: str, kind: str | None) -> str | None:
    """SECTION, SUBTOTAL은 kind 없음. ITEM은 모델 답 그대로 (NONE이면 None)."""
    if cls != "ITEM":
        return None
    return None if kind in (None, "", NO_KIND) else kind
