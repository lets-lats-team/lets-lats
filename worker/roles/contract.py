"""역할 모듈 계약 1.2 (AI 설계 11.4).

역할 모듈은 이 파일의 타입과 공통 정규화만 쓰고 DB, 네트워크, 환경 변수, 다른 역할 모듈을 쓰지 않는다.
필드를 더하면 부 번호를 올리고 이름, 의미를 바꾸거나 지우면 주 번호를 올린다.
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

from jsonschema import Draft202012Validator, SchemaError
from pydantic import BaseModel, model_validator

CONTRACT_VERSION = "1.2"

Role = Literal["V1", "V2", "V3", "V4", "L1", "L2", "L3", "L4", "L5", "E1"]
DocRole = Literal["DRAWING", "BOQ", "SPEC", "NOTICE"]
HoldCode = Literal["AI_NO_RESPONSE", "AI_UNREADABLE", "AI_DISAGREE", "AI_NO_EVIDENCE",
                   "AI_NOT_ATTACHED", "AI_OUT_OF_DOMAIN", "AI_CONFLICT", "AI_BUDGET", "AI_DISABLED"]
InputErrorCode = Literal["UNSUPPORTED_FORMAT", "ENCRYPTED", "PARSE_FAILED", "EMPTY"]

# 한 결과에 보류 코드가 여럿이면 앞에 있는 것을 남긴다
HOLD_PRIORITY: tuple[HoldCode, ...] = (
    "AI_DISABLED", "AI_BUDGET", "AI_NO_RESPONSE", "AI_UNREADABLE", "AI_NO_EVIDENCE",
    "AI_OUT_OF_DOMAIN", "AI_NOT_ATTACHED", "AI_DISAGREE", "AI_CONFLICT")

# L1: 레이어 역할 12종 (DB drawing_layer.role, API LayerRole과 같다)
LAYER_ROLES = ("REFRIGERANT_PIPE", "DRAIN_PIPE", "BRANCH_FITTING", "UNIT_LABEL", "PIPE_TAG", "LEGEND_TABLE",
               "DEMOLITION", "ROOM_NAME", "ARCH_BACKGROUND", "ANNOTATION", "TITLE_BLOCK", "UNKNOWN")
LAYER_TEXT_SAMPLES_MAX = 10

# L2: 열 대응 키와 행 분류. 응답 스키마에 null을 쓸 수 없어 kind 없음은 "NONE"으로 받고 저장할 때 None으로 바꾼다
BOQ_COLUMNS = ("item", "spec", "unit", "qty")
ROW_CLASSES = ("SECTION", "ITEM", "SUBTOTAL")
ROW_KINDS = ("EQUIPMENT", "PIPE", "OTHER", "NONE")
L2_HEADER_ROWS_MAX = 5
L2_ROWS_PER_TASK = 50

# L3: 표준 키. 밖의 조건은 시연에서 대조하지 않고 보류한다
L3_ITEMS = ("outdoor_unit", "indoor_unit", "piping")
L3_ATTRIBUTES = ("piping_mode", "model", "capacity_kw")
PIPING_MODES = ("NEW_ROUTE", "REUSE_ROUTE", "REUSE_PIPE", "REPLACE_AFTER_DEMO")
OPERATORS = ("=", "!=", ">=", "<=", ">", "<")
UNITS = ("mm", "m", "kg", "kW", "HP", "W", "A", "V", "Pa", "kPa", "MPa", "℃", "%")

# Evidence.location의 종류별 필수 키
LOCATION_KEYS: dict[str, tuple[str, ...]] = {
    "CAD": ("handle",), "PDF": ("page", "clause_no"), "HWP": ("clause_no",),
    "XLSX": ("sheet", "cell"), "AI": ("image_key",), "MANUAL": ("note",)}

# 원본 문서가 없어 AITask.source가 None일 수 있는 역할
ROLES_WITHOUT_SOURCE = ("L5", "E1")
_A1_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
XLSX_MAX_COLUMN, XLSX_MAX_ROW = 16_384, 1_048_576   # XFD, 엑셀 시트 범위

# 응답 스키마 허용 범위: Luna Structured Outputs(strict)와 Haiku 도구 강제가 함께 받는 부분
SCHEMA_TYPES = ("object", "array", "string", "number", "integer", "boolean")
SCHEMA_KEYS = ("type", "enum", "items", "properties", "required", "additionalProperties", "description")


class DocumentRef(BaseModel):
    id: UUID
    role: DocRole
    file_name: str
    extension: str                    # 소문자, 점 없이
    revision_label: str | None = None


class Evidence(BaseModel):            # D05 source_ref 한 행이 된다
    kind: Literal["CAD", "PDF", "XLSX", "HWP", "AI", "MANUAL"]
    document_id: UUID | None          # MANUAL만 None (DB CHECK와 같다)
    location: dict
    quote: str | None = None          # 텍스트 역할은 필수 (G2)

    @model_validator(mode="after")
    def _check(self) -> "Evidence":
        if self.kind != "MANUAL" and self.document_id is None:
            raise ValueError(f"{self.kind} 근거에는 document_id가 필요하다")
        missing = [k for k in LOCATION_KEYS[self.kind] if k not in self.location]
        if missing:
            raise ValueError(f"{self.kind} 근거 location에 {missing} 키가 없다")
        if self.kind == "XLSX":
            sheet, cell = self.location["sheet"], self.location["cell"]
            if not isinstance(sheet, str) or not sheet.strip():
                raise ValueError("XLSX 근거의 sheet가 비었다")
            if not _valid_cell(cell):
                raise ValueError(f"XLSX 근거의 cell {cell!r}이 시트 범위 안의 A1 표기가 아니다")
        return self


def _valid_cell(cell) -> bool:
    m = _A1_CELL.fullmatch(cell) if isinstance(cell, str) else None
    if not m:
        return False
    column = 0
    for ch in m[1]:
        column = column * 26 + ord(ch) - 64
    return column <= XLSX_MAX_COLUMN and int(m[2]) <= XLSX_MAX_ROW


class Part(BaseModel):                # 모델에 실제로 보내는 조각
    kind: Literal["text", "image"]
    text: str | None = None
    image_key: str | None = None


class AITask(BaseModel):
    role: Role
    target_key: str                   # 분석 안에서 유일
    parts: list[Part]
    source: Evidence | None           # 원본 문서가 없는 L5, E1만 None
    affects_output: bool
    private: dict = {}                # 모델에 보내지 않는 역할 전용 자료

    @model_validator(mode="after")
    def _source_required(self) -> "AITask":
        if self.source is None and self.role not in ROLES_WITHOUT_SOURCE:
            raise ValueError(f"{self.role} 작업에는 원본 위치(source)가 필요하다")
        return self


class Candidate(BaseModel):           # 한 모델이 낸 후보 하나 (정규화 뒤)
    value: dict                       # 표기 원문은 넣지 않는다
    raw: dict
    evidence: list[Evidence]          # 첫 번째가 이 후보의 원문 위치
    hold_code: HoldCode | None = None


class CallMeta(BaseModel):            # 모델 호출 한 번의 기록
    model: str
    is_primary: bool
    response_id: str | None
    latency_ms: int
    tokens_in: int
    tokens_out: int


class AIResult(BaseModel):            # 엔진이 만든다. 역할 모듈은 만들지 않는다
    role: Role
    target_key: str
    pair_key: str | None
    status: Literal["PENDING", "HELD"]
    hold_code: HoldCode | None
    candidates: dict[str, Candidate]
    agreed: bool | None               # 단독 역할(시연 P0)은 None
    source: Evidence | None
    calls: list[CallMeta]


class RoleLimits(BaseModel):          # ai.routing의 역할 항목
    timeout_s: int = 20
    max_tokens: int = 1024
    max_prompt_tokens: int = 100_000
    chunk_tokens: int | None = None


class RoleInputError(Exception):      # prepare가 문서를 읽지 못함
    def __init__(self, code: InputErrorCode, document_id: UUID, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.document_id = document_id
        self.detail = detail          # 로그용. 문서 원문은 넣지 않는다


@runtime_checkable
class RoleContext(Protocol):          # 엔진이 만들어 넘긴다. DB를 바꾸지 않는다
    analysis_id: UUID

    def document_path(self, document_id: UUID) -> Path: ...
    def limits(self) -> RoleLimits: ...
    def count_tokens(self, text: str) -> int: ...
    def put_image(self, png: bytes, name: str) -> str: ...
    def layer_summary(self) -> list[dict]: ...
    # E1 시트 결정 {시트 순번: "SKIP" | "READ" | "HOLD"}. E1이 판단하지 않았으면 빈 dict (L2가 쓴다)
    def sheet_decisions(self, document_id: UUID) -> dict[int, str]: ...


@runtime_checkable
class RoleModule(Protocol):
    role: Role
    contract_version: str
    prompt_version: str
    system_prompt: str
    schema: dict
    document_roles: tuple[DocRole, ...]
    allow_empty: bool

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]: ...
    def postprocess(self, task: AITask, response: dict) -> list[Candidate]: ...
    def pair_key(self, candidate: Candidate) -> str: ...


_SPACES = re.compile(r"\s+")
# 전각 영숫자와 기호(U+FF01~U+FF5E, U+FFE0~U+FFE6)는 반각으로, 전각 공백은 공백으로. ①이나 ㎜ 같은 다른 호환 문자는 그대로 둔다
_HALF_WIDTH = ({cp: cp - 0xFEE0 for cp in range(0xFF01, 0xFF5F)} | {0x3000: 0x20}
               | dict(zip(range(0xFFE0, 0xFFE7), map(ord, "¢£¬¯¦¥₩"))))
_TEXT_TABLE = str.maketrans(_HALF_WIDTH | {ord(c): "Ø" for c in "φøΦ∅ϕ"})


def normalize_text(s: str) -> str:
    """정준 결합(NFC), 전각→반각, 지름 기호 통일, 줄바꿈을 포함한 연속 공백을 하나로, 앞뒤 공백 제거.
    호환 분해(NFKC)는 하지 않는다. 원문 그대로 인용해야 하므로(D-021) ㎜와 mm는 다른 글자다."""
    return _SPACES.sub(" ", unicodedata.normalize("NFC", s).translate(_TEXT_TABLE)).strip()


_UNIT_BY_KEY = {u.lower(): u for u in UNITS}


def normalize_unit(s: str) -> str:
    """단위 표기 통일. 단위 목록에 있으면 그 표기로 맞추고(대소문자 무시) 없으면 정리한 표기를 그대로 둔다."""
    t = unicodedata.normalize("NFKC", s).replace(" ", "")
    if t.lower() == "°c":
        return "℃"
    return _UNIT_BY_KEY.get(t.lower(), t)


_NUMBER = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")


def parse_number(s: str) -> float | None:
    """G3용 숫자 읽기. 천 단위 쉼표만 허용하고("1,500" → 1500) "1,2"처럼 다른 쉼표는 숫자로 보지 않는다."""
    t = normalize_text(s)
    if not _NUMBER.fullmatch(t):
        return None
    n = float(t.replace(",", ""))
    return n if math.isfinite(n) else None


def in_domain(value: str, allowed: tuple[str, ...]) -> bool:
    """G3용 값 범위 검사. 정규화한 값이 허용 목록에 있는가."""
    return normalize_text(value) in allowed


def quote_in_source(quote: str | None, source: str) -> bool:
    """G2: 인용문이 원문에 있는가. 둘 다 normalize_text(줄바꿈은 공백) 뒤 부분 문자열로 본다(D-021)."""
    q = normalize_text(quote or "")
    return bool(q) and q in normalize_text(source)


def schema_violations(schema: dict) -> list[str]:
    """응답 스키마가 JSON Schema로 틀렸거나 허용 범위 밖이면 그 위치를 돌려준다.
    object는 모든 속성이 required이고 additionalProperties가 false여야 한다."""
    if not isinstance(schema, dict):
        return ["$ 스키마가 객체가 아니다"]
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as e:
        return [f"$ JSON Schema 오류: {e.message}"]
    if schema.get("type") != "object":       # postprocess는 객체 응답을 받는다
        return ["$.type 최상위는 object여야 한다"]
    return _subset_violations(schema, "$")


def _subset_violations(schema, path: str) -> list[str]:
    if not isinstance(schema, dict):          # true, false 같은 불리언 스키마는 허용 범위 밖이다
        return [f"{path} 불리언 스키마"]
    out = [f"{path}.{k}" for k in schema if k not in SCHEMA_KEYS]
    t = schema.get("type")
    if t not in SCHEMA_TYPES:
        out.append(f"{path}.type={t!r}")
    if t == "object":
        props = schema.get("properties", {}) if isinstance(schema.get("properties", {}), dict) else {}
        if schema.get("additionalProperties") is not False:
            out.append(f"{path}.additionalProperties")
        if set(schema.get("required", [])) != set(props):
            out.append(f"{path}.required")
        for name, sub in props.items():
            out += _subset_violations(sub, f"{path}.{name}")
    if t == "array":
        out += _subset_violations(schema.get("items", {}), f"{path}[]")
    return out
