"""L2 내역서 읽기 (.xlsx만, openpyxl). 셀마다 A1 주소, 보이는 글자, 원래 값.

계약 1.2 L2 입력: 시트마다 머리글 후보 행(최대 5행)과 본문 행 묶음(요청당 50행), 셀마다 sheet, cell(A1), 원문 글자.
S5 공통 읽기(PR 13A 정식본)와 겹치지 않게 역할 안에서 필요한 만큼만 읽는다.
"""
from __future__ import annotations

import datetime as _dt
import math
import warnings
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any


@dataclass
class SheetData:
    name: str
    index: int
    rows: dict[int, dict[str, str]] = field(default_factory=dict)   # 행 → {열 문자: 보이는 글자} (빈 칸 없음)
    raw: dict[str, Any] = field(default_factory=dict)              # "D12" → 원래 값 (숫자 셀만)

    def nonempty_rows(self) -> list[int]:
        return sorted(self.rows)


def col_letter(c: int) -> str:
    s = ""
    while c:
        c, rem = divmod(c - 1, 26)
        s = chr(65 + rem) + s
    return s


def is_col_letter(s: str) -> bool:
    return bool(s) and s.isascii() and s.isalpha() and s.isupper() and len(s) <= 3


def number_text(v: float | int) -> str:
    """엑셀 숫자를 사람이 보는 글자로. 부동소수 찌꺼기를 없앤다 (유효숫자 12자리)."""
    if isinstance(v, bool) or isinstance(v, int):
        return str(v)
    if not math.isfinite(v):  # nan, inf, -inf는 Decimal로 바꿀 수 없고 보이는 수량도 아니다
        return ""
    if float(v).is_integer():
        return str(int(v))
    d = Decimal(repr(v))
    q = Decimal(f"{float(v):.12g}")
    s = format(q if abs(q - d) < Decimal("1e-9") else d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return number_text(v)
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.isoformat()
    return " ".join(str(v).split())          # 줄바꿈, 연속 공백은 공백 하나 (셀 안 줄바꿈 머리글)


def read_xlsx(path: Path) -> list[SheetData]:
    import openpyxl
    # 데이터 유효성(드롭다운) 확장 미지원 안내. 읽기 전용은 행을 읽을 때 시트를 해석하므로 읽는 동안 내내 끈다
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Data Validation extension", category=UserWarning)
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        try:
            out = []
            for i, ws in enumerate(wb.worksheets):
                sd = SheetData(ws.title, i)
                for row in ws.iter_rows():
                    for c in row:
                        v = getattr(c, "value", None)
                        t = _text(v)
                        if not t:
                            continue
                        letter = col_letter(c.column)
                        sd.rows.setdefault(c.row, {})[letter] = t
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            sd.raw[f"{letter}{c.row}"] = v
                out.append(sd)
            return out
        finally:
            wb.close()
