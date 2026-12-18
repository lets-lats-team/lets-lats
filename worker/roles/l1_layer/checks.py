"""L1 코드 검사 (AI 설계 v2 6.2 L1, 계약 1.2 L1 행). 걸리면 보류 코드, 통과하면 None."""
from __future__ import annotations

from ..contract import LAYER_ROLES, quote_in_source

LINE_TYPES = ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE", "MLINE")
PIPE_ROLES = ("REFRIGERANT_PIPE", "DRAIN_PIPE")
TEXT_ROLES = ("PIPE_TAG", "ROOM_NAME")


def evidence_hold(evidence: list[str], layer: dict) -> str | None:
    """G2. 근거는 그 레이어 글자 예시 중 하나에 들어 있어야 한다. 글자 예시가 있는 레이어는 근거가 1개 이상이어야 한다."""
    texts = layer["textSamples"]
    if texts and not evidence:
        return "AI_NO_EVIDENCE"
    if not all(any(quote_in_source(e, t) for t in texts) for e in evidence):
        return "AI_NO_EVIDENCE"
    return None


def role_hold(role: str, layer: dict) -> str | None:
    """G3. 12종 안의 코드이고 그 역할에 필요한 개체가 레이어에 있어야 한다."""
    if role not in LAYER_ROLES:
        return "AI_OUT_OF_DOMAIN"
    counts, texts = layer["entityCounts"], layer["textSamples"]
    if role in PIPE_ROLES and not any(counts.get(k, 0) for k in LINE_TYPES):
        return "AI_OUT_OF_DOMAIN"
    tables = layer.get("cadEvidence", {}).get("tables", {})
    if role == "LEGEND_TABLE" and not (texts or counts.get("ACAD_TABLE", 0) or tables.get("legendBlocks")):
        return "AI_OUT_OF_DOMAIN"
    # 배관 태그는 블록 속성(ATTDEF, ATTRIB)으로만 들어 있기도 하다(관경 기호 레이어). 숨김 속성만 있거나 값이 비면 글자 예시가 없다
    if role in TEXT_ROLES and not (texts or counts.get("ATTDEF", 0) or counts.get("ATTRIB", 0)):
        return "AI_OUT_OF_DOMAIN"
    return None
