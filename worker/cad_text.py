"""도면 글자 읽기: 장비 모델과 관경 표기, 장비일람표. 형식을 가리지 않고 TEXT, MTEXT, ATTRIB에서 읽는다."""
from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from ezdxf.enums import TextEntityAlignment
from ezdxf.math import Matrix44, Vec3

from .roles.contract import LAYER_ROLES

MAX_NEST = 8
KCAL_PER_KW = 860.0
MIN_PIPE_MM = 3.0
MAX_PIPE_MM = 150.0

_DIA_MARK = r"(?:%%[cC]|ø|Ø|Φ|φ|⌀)"
_NUM = r"\d+(?:,\d{3})*(?:\.\d+)?"
_THICK_SUFFIX = r"(?:\s*[xX×*]\s*\d+(?:\.\d+)?\s*[tT])?"

_DIA_ITEM = re.compile(
    r"(?P<side>R\s*/\s*[LG]|액\s*(?:배)?관|가스\s*(?:배)?관|(?<![A-Z])[LG](?=\s*[:：]|\s*" + _DIA_MARK + r"))?"
    r"\s*[:：]?\s*"
    r"(?P<sym>" + _DIA_MARK + r")?\s*"
    r"(?P<val>\d+(?:\.\d+)?)"
    r"(?P<thick>" + _THICK_SUFFIX + r")"
    r"(?P<unit>\s*(?:mm|V|Hz|A|W|kW|HP|P|상|℃|C|t|T|m))?",
    re.I,
)
_DIA_PAIR_SLASH = re.compile(
    r"^" + _DIA_MARK + r"\s*(\d+(?:\.\d+)?)" + _THICK_SUFFIX + r"\s*/\s*"
    r"(?:" + _DIA_MARK + r"\s*)?(\d+(?:\.\d+)?)" + _THICK_SUFFIX + r"(?:\s*mm)?$",
    re.I,
)
_CAP_KW = re.compile(r"^(?:냉방\s*[:：]?\s*)?(" + _NUM + r")(?:\s*/\s*" + _NUM + r")*\s*kW$", re.I)
_CAP_KCAL = re.compile(r"^(?:냉방\s*[:：]?\s*)?(" + _NUM + r")(?:\s*/\s*" + _NUM + r")*\s*kcal\s*/\s*hr?$", re.I)
_CAP_UNIT_IN_TEXT = re.compile(r"(" + _NUM + r")\s*(kW|kcal\s*/\s*hr?)\b", re.I)
_POWER_NOISE = re.compile(r"소비|전력|출력|모터|전동기|열전도")

_MODEL_PREFIX = re.compile(r"^(?:MODEL|모델(?:명)?)\s*[:：]\s*(\S+)$", re.I)
_MODEL_SHAPE = re.compile(r"^[A-Z]{2,5}(?:-[A-Z]{1,4})?\d{2,5}[A-Z][A-Z0-9-]{0,10}$")
_PURE_INT = re.compile(r"^\d{1,3}(?:,\d{3})*(?:\s*(?:대|EA|SET))?$", re.I)
_PURE_NUM = re.compile(r"^[+-]?" + _NUM + r"$")
_DIM_TEXT = re.compile(r"(?<![A-Z0-9])\d+\s*[xX×*]\s*\d+(?:\s*[xX×*]\s*\d+)*(?![A-Z0-9])", re.I)
_ELEC_TEXT = re.compile(r"(?<![A-Z0-9])\d+\s*(?:V|Hz|Ph|A|mA|mm²|㎟|SQ|core|C)\b", re.I)
_REFRIGERANT = re.compile(r"^R-?\d{2,3}[A-Z]?$", re.I)
_SUMMARY_WORD = re.compile(r"^(?:합계|총계|소계|계|TOTAL)$", re.I)

_UNIT_KW = re.compile(r"^\(?kW\)?$", re.I)
_UNIT_W = re.compile(r"^\(?W\)?$")
_UNIT_KCAL = re.compile(r"^\(?kcal/hr?\)?$", re.I)
_UNIT_HP = re.compile(r"^\(?HP\)?$", re.I)
_UNIT_QTY = re.compile(r"^\(?(?:대|EA|SET)\)?$", re.I)
_NON_QTY_UNIT = re.compile(r"\((?:[^)]*[\s/-])?(?:HP|kg|mm|A|V|W|kW|dB|dBA|Pa|mmAq|CMM|RT)\)", re.I)
_NOTE_PREFIX = re.compile(r"^(?:[*※→]|주\s*\d*\s*[).:])")
_NON_TITLE_PREFIX = re.compile(r"^(?:[*※주]|\d+\.)")

_NON_EQUIP_TITLE = ("분지관", "단열")
_COMPONENT_WORDS = (
    "송풍기", "압축기", "응축기", "증발기", "팬", "배관", "접속구경",
    "가스엔진", "전동기", "모터", "전기특성", "소비전력", "운전전류",
    "차단기", "보온", "치수", "제품크기", "전선", "통신선", "전원선", "효율", "소음",
)
_CAP_BAD_HEAD = (
    "소비전력", "전력", "전류", "모터", "전동기", "출력", "압축기",
    "송풍기", "풍량", "중량", "치수", "배관", "소음", "정압", "효율", "연료", "차단기",
    "입력", "히터", "전열기", "현열", "POWER", "INPUT", "CONSUMPTION", "MOTOR", "HEATER",
    "%", "용량비", "능력비", "계수", "COP", "EER", "전기용량",
)
# 장비 이름이나 조건에도 쓰여 냉방 능력이라고 적힌 열에서는 막지 않는다
_CAP_WEAK_BAD_HEAD = ("전기", "FAN", "ELECTRIC", "면적", "온도", "유량", "부하")
_RATIO = re.compile(r"RATIO(?!N)")              # REFRIGERATION은 비율이 아니다
_COOL_WORDS = ("냉방", "냉난방", "냉/난", "난/냉", "COOL")
# 단위만으로는 소비전력과 가를 수 없어 용량 열은 머리글에 이 낱말이 있어야 한다
_CAP_WORDS = (*_COOL_WORDS, "능력", "용량", "성능", "CAPA")
_QTY_WORDS = ("수량", "대수", "댓수", "개수", "QTY", "Q'TY", "QUANTITY")
# 냉방 용량에 쓰이지만 kW로 바꾸지 않는 단위
_OTHER_CAP_UNIT = re.compile(r"(?<![A-Z])(?:(?:US)?RT|BTU|MCAL|MJ|HP)(?![A-Z])|냉동톤|마력")
_PAREN_UNIT = re.compile(r"\((?!COOL)[^가-힣()]+\)")
_PAIR_WITH_UNIT = re.compile(r"^(" + _NUM + r")\s*/\s*(" + _NUM + r")\s*(kW|kcal\s*/\s*hr?)$", re.I)
_NOISE_ROLE_FOR_MODEL = ("TITLE_BLOCK", "ROOM_NAME", "ARCH_BACKGROUND", "BRANCH_FITTING")
_SKIP_ROLE_FOR_SCHEDULE = ("TITLE_BLOCK", "ROOM_NAME", "ARCH_BACKGROUND", "DEMOLITION")


@dataclass(frozen=True)
class Label:
    handle: str
    group: str                      # 층 묶음: 가장 바깥 INSERT 핸들. 모델 공간이면 ""
    layer: str
    role: str | None                # 담당자가 확정한 레이어 역할
    x: float                        # 글자 상자 가운데(세계 좌표, 도면 단위)
    y: float
    height: float
    text: str
    kind: str                       # MODEL | DIAMETER | CAPACITY | OTHER
    model: str | None = None
    liquid_mm: float | None = None
    gas_mm: float | None = None
    capacity_kw: float | None = None


@dataclass(frozen=True)
class ScheduleRow:
    kind: str | None                # OUTDOOR_UNIT | INDOOR_UNIT | None(모름)
    mark: str | None                # 장비 기호(EHP-1 등)
    model: str | None
    type_text: str | None           # 형식 원문(천장형 4WAY 카세트 등)
    cooling_kw: float | None
    quantity: int | None
    heating_kw: float | None = None
    power_supply: str | None = None
    refrigerant: str | None = None
    ambiguous: bool = False


def _clean_text(raw: str) -> str:
    return raw.replace("\x00", "").replace("㎾", "kW").strip()


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _head_text(text: str) -> str:
    """머리글 비교용. 단위를 [kW], [EA]처럼 대괄호에 쓴 것도 소괄호와 같게 본다."""
    return _compact(text).replace("[", "(").replace("]", ")")


def _norm_model_key(text: str) -> str:
    return re.sub(r"[\s-]+", "", text).upper()


def _text_width(text: str, height: float, width_factor: float = 1.0) -> float:
    """문자 폭 합계로 로컬 좌표의 글자 상자 너비를 어림한다."""
    units = 0.0
    for ch in text:
        units += 1.0 if unicodedata.east_asian_width(ch) in ("W", "F") else 0.65
    return units * height * max(width_factor, 0.1)


def _text_center(entity, text: str, matrix: Matrix44) -> tuple[float, float, float] | None:
    """TEXT와 ATTRIB의 글자 상자 가운데 세계 좌표와 글자 높이를 구한다."""
    try:
        height = float(entity.dxf.height)
        if not math.isfinite(height) or height <= 0:
            return None
        align, p1, p2 = entity.get_placement()
        rot = math.radians(float(entity.dxf.get("rotation", 0.0)))
        wf = float(entity.dxf.get("width", 1.0))
        ux = Vec3(math.cos(rot), math.sin(rot), 0.0)
        uy = Vec3(-math.sin(rot), math.cos(rot), 0.0)
        if align in (TextEntityAlignment.ALIGNED, TextEntityAlignment.FIT) and p2 is not None:
            center_ocs = (Vec3(p1) + Vec3(p2)) * 0.5 + uy * (0.5 * height)
        else:
            w = _text_width(text, height, wf)
            if align in (
                TextEntityAlignment.LEFT,
                TextEntityAlignment.BOTTOM_LEFT,
                TextEntityAlignment.MIDDLE_LEFT,
                TextEntityAlignment.TOP_LEFT,
            ):
                dx = 0.5 * w
            elif align in (
                TextEntityAlignment.RIGHT,
                TextEntityAlignment.BOTTOM_RIGHT,
                TextEntityAlignment.MIDDLE_RIGHT,
                TextEntityAlignment.TOP_RIGHT,
            ):
                dx = -0.5 * w
            else:
                dx = 0.0
            if align in (
                TextEntityAlignment.TOP_LEFT,
                TextEntityAlignment.TOP_CENTER,
                TextEntityAlignment.TOP_RIGHT,
            ):
                dy = -0.5 * height
            elif align in (
                TextEntityAlignment.MIDDLE,
                TextEntityAlignment.MIDDLE_LEFT,
                TextEntityAlignment.MIDDLE_CENTER,
                TextEntityAlignment.MIDDLE_RIGHT,
            ):
                dy = 0.0
            else:
                dy = 0.5 * height
            center_ocs = Vec3(p1) + ux * dx + uy * dy
        wcs = entity.ocs().to_wcs(center_ocs)
        world = matrix.transform(wcs)
        w_height = matrix.transform_direction(entity.ocs().to_wcs(uy * height)).magnitude
        if not (math.isfinite(world.x) and math.isfinite(world.y) and math.isfinite(w_height)):
            return None
        return float(world.x), float(world.y), float(w_height)
    except Exception:  # noqa: BLE001 손상된 개체는 건너뛴다
        return None


def _mtext_center(entity, plain: str, matrix: Matrix44) -> tuple[float, float, float] | None:
    """MTEXT의 글자 상자 가운데 세계 좌표와 글자 높이를 구한다."""
    try:
        height = float(entity.dxf.char_height)
        if not math.isfinite(height) or height <= 0:
            return None
        lines = [ln for ln in plain.splitlines() if ln.strip()] or [plain]
        w = max(_text_width(ln, height, 1.0) for ln in lines)
        total_h = height * (len(lines) + 0.5 * (len(lines) - 1))
        ap = int(entity.dxf.get("attachment_point", 1))
        col = (ap - 1) % 3
        row = (ap - 1) // 3
        dx = 0.5 * w if col == 0 else (-0.5 * w if col == 2 else 0.0)
        dy = -0.5 * total_h if row == 0 else (0.5 * total_h if row == 2 else 0.0)
        extrusion = Vec3(entity.dxf.get("extrusion", (0.0, 0.0, 1.0)))
        if entity.dxf.hasattr("text_direction"):
            ux = Vec3(entity.dxf.text_direction)
            ux = ux.normalize() if ux.magnitude > 1e-12 else Vec3(1.0, 0.0, 0.0)
        else:
            rot = math.radians(float(entity.dxf.get("rotation", 0.0)))
            ux = entity.ocs().to_wcs(Vec3(math.cos(rot), math.sin(rot), 0.0)).normalize()
        uy = extrusion.cross(ux)
        uy = uy.normalize() if uy.magnitude > 1e-12 else Vec3(0.0, 1.0, 0.0)
        wcs = Vec3(entity.dxf.insert) + ux * dx + uy * dy
        world = matrix.transform(wcs)
        w_height = matrix.transform_direction(uy * height).magnitude
        if not (math.isfinite(world.x) and math.isfinite(world.y) and math.isfinite(w_height)):
            return None
        return float(world.x), float(world.y), float(w_height)
    except Exception:  # noqa: BLE001 손상된 개체는 건너뛴다
        return None


def _parse_diameter(text: str) -> tuple[bool, float | None, float | None]:
    """관경 표기를 판별하고 액관과 가스관 지름(mm)을 나눈다. 구분이 안 되면 둘 다 None이다."""
    s = text.strip()
    if not s or len(s) > 48:
        return False, None, None
    if _ELEC_TEXT.search(s) or re.search(r"전원|전기|차단기", s):
        return False, None, None

    pair = _DIA_PAIR_SLASH.match(s)
    if pair:
        a, b = float(pair.group(1)), float(pair.group(2))
        if MIN_PIPE_MM <= a <= MAX_PIPE_MM and MIN_PIPE_MM <= b <= MAX_PIPE_MM:
            if a == b:
                return True, None, None
            return True, min(a, b), max(a, b)
        return False, None, None

    liquids: set[float] = set()
    gases: set[float] = set()
    unlabeled: list[float] = []
    has_marker = False
    for m in _DIA_ITEM.finditer(s):
        side = m.group("side")
        sym = m.group("sym")
        unit = (m.group("unit") or "").strip().lower()
        if not side and not sym:
            continue
        if unit and unit not in ("mm",):
            continue
        val = float(m.group("val"))
        if not (MIN_PIPE_MM <= val <= MAX_PIPE_MM):
            continue
        has_marker = True
        if side:
            side_c = _compact(side).upper()
            if side_c in ("R/L", "L") or side_c.startswith("액"):
                liquids.add(val)
            else:
                gases.add(val)
        else:
            unlabeled.append(val)

    if not has_marker:
        return False, None, None

    if liquids or gases:
        if len(liquids) > 1 or len(gases) > 1:
            return True, None, None
        liq = next(iter(liquids)) if len(liquids) == 1 else None
        gas = next(iter(gases)) if len(gases) == 1 else None
        return True, liq, gas

    if len(unlabeled) == 2 and unlabeled[0] != unlabeled[1]:
        return True, min(unlabeled), max(unlabeled)
    return True, None, None


def _parse_capacity(text: str) -> float | None:
    """단위가 붙은 냉방 용량 표기를 kW로 바꾼다. kcal/h는 860으로 나눈다."""
    s = " ".join(text.split())
    if not s or len(s) > 40 or _POWER_NOISE.search(s):
        return None
    m = _CAP_KW.match(s)
    if m:
        val = float(m.group(1).replace(",", ""))
        return round(val, 2) if 0.5 <= val <= 1000.0 else None
    m = _CAP_KCAL.match(s)
    if m:
        val = float(m.group(1).replace(",", "")) / KCAL_PER_KW
        return round(val, 2) if 0.5 <= val <= 1000.0 else None
    return None


def _looks_like_model(text: str) -> str | None:
    """글자와 숫자 배열 모양으로 장비 모델명 후보를 가른다. 도면번호와 치수, 실 번호, 축 번호는 걸러낸다."""
    s = text.strip()
    if not s or len(s) > 30:
        return None
    pm = _MODEL_PREFIX.match(s)
    if pm:
        token = pm.group(1)
    else:
        token = s.strip("()[]")
        if any(ch.isspace() for ch in token):
            return None
    up = token.upper()
    if _REFRIGERANT.match(up) or _DIM_TEXT.search(up) or _ELEC_TEXT.search(up):
        return None
    alnum = up.replace("-", "")
    if not (6 <= len(alnum) <= 20):
        return None
    if not _MODEL_SHAPE.match(up):
        return None
    return up


def _classify(text: str, role: str | None, schedule_models: set[str]) -> tuple[str, str | None, float | None, float | None, float | None]:
    is_dia, liq, gas = _parse_diameter(text)
    if is_dia:
        return "DIAMETER", None, liq, gas, None
    cap = _parse_capacity(text)
    if cap is not None:
        return "CAPACITY", None, None, None, cap
    if role not in _NOISE_ROLE_FOR_MODEL:
        stripped = text.strip().strip("()[]")
        if schedule_models and stripped and not any(ch.isspace() for ch in stripped):
            if _norm_model_key(stripped) in schedule_models:
                return "MODEL", stripped.upper(), None, None, None
        mod = _looks_like_model(text)
        if mod is not None:
            return "MODEL", mod, None, None, None
    return "OTHER", None, None, None, None


class _TextCollector:
    """모델 공간과 블록 안의 글자를 세계 좌표로 편다. 철거 레이어와 글자 없는 배경 블록은 건너뛴다."""

    def __init__(self, doc, roles: dict | None, *, include_demolition=False, visible_only=False):
        self.doc = doc
        self.include_demolition = include_demolition
        self.hidden_layers = {layer.dxf.name.casefold() for layer in doc.layers
                              if visible_only and (layer.is_off() or layer.is_frozen())}
        self.visible_only = visible_only
        self.role_map = {
            name.casefold(): role
            for name, role in (roles or {}).items()
            if role in LAYER_ROLES
        }
        self._has_text: dict[str, bool] = {}
        self._has_non_arch_text: dict[str, bool] = {}
        self.raw: list[tuple[str, str, str, str | None, float, float, float, str]] = []
        self._visit(doc.modelspace(), Matrix44(), "", "", 0)

    def _role(self, layer: str) -> str | None:
        return self.role_map.get(layer.casefold())

    def _effective_layer(self, own: str, inherited: str) -> str:
        if own == "0" and inherited:
            return inherited
        return own

    def _scan_block(self, name: str) -> tuple[bool, bool]:
        if name in self._has_text:
            return self._has_text[name], self._has_non_arch_text[name]
        seen: set[str] = set()
        stack = [name]
        has_any = False
        has_non_arch = False
        while stack and not (has_any and has_non_arch):
            bname = stack.pop()
            block = self.doc.blocks.get(bname)
            if block is None or block.block_record_handle in seen:
                continue
            seen.add(block.block_record_handle)
            for e in block:
                try:
                    kind = e.dxftype()
                    lay = e.dxf.layer
                except Exception:  # noqa: BLE001
                    continue
                role = self._role(lay)
                if role == "DEMOLITION" and not self.include_demolition:
                    continue
                if kind in ("TEXT", "MTEXT", "ACAD_TABLE"):
                    has_any = True
                    if lay != "0" and role != "ARCH_BACKGROUND":
                        has_non_arch = True
                elif kind == "INSERT":
                    if e.attribs:
                        has_any = True
                        if lay != "0" and role != "ARCH_BACKGROUND":
                            has_non_arch = True
                    stack.append(e.dxf.name)
        self._has_text[name] = has_any
        self._has_non_arch_text[name] = has_non_arch
        return has_any, has_non_arch

    def _add(self, handle: str, group: str, layer: str, role: str | None, pos: tuple[float, float, float] | None, text: str) -> None:
        if pos is None or not text:
            return
        self.raw.append((handle, group, layer, role, pos[0], pos[1], pos[2], text))

    def _visit(self, entities, matrix: Matrix44, group: str, inherited_layer: str, depth: int) -> None:
        for e in entities:
            try:
                kind = e.dxftype()
                layer = self._effective_layer(e.dxf.layer, inherited_layer)
                role = self._role(layer)
                if self.visible_only and (layer.casefold() in self.hidden_layers or e.dxf.get("invisible", 0)):
                    continue
            except Exception:  # noqa: BLE001
                continue
            if role == "DEMOLITION" and not self.include_demolition:
                continue
            if kind == "TEXT":
                try:
                    text = _clean_text(e.dxf.text)
                except Exception:  # noqa: BLE001
                    continue
                self._add(e.dxf.handle, group, layer, role, _text_center(e, text, matrix), text)
            elif kind == "MTEXT":
                try:
                    text = _clean_text(e.plain_text())
                except Exception:  # noqa: BLE001
                    continue
                self._add(e.dxf.handle, group, layer, role, _mtext_center(e, text, matrix), text)
            elif kind == "INSERT":
                for attrib in e.attribs:
                    try:
                        if attrib.is_invisible:
                            continue
                        alayer = self._effective_layer(attrib.dxf.layer, layer)
                        arole = self._role(alayer)
                        if self.visible_only and alayer.casefold() in self.hidden_layers:
                            continue
                        if arole == "DEMOLITION" and not self.include_demolition:
                            continue
                        if attrib.has_embedded_mtext_entity:
                            mt = attrib.virtual_mtext_entity()
                            text = _clean_text(mt.plain_text())
                            pos = _mtext_center(mt, text, matrix)
                        else:
                            text = _clean_text(attrib.dxf.text)
                            pos = _text_center(attrib, text, matrix)
                        self._add(attrib.dxf.handle, group, alayer, arole, pos, text)
                    except Exception:  # noqa: BLE001
                        continue
                if depth >= MAX_NEST:
                    continue
                try:
                    bname = e.dxf.name
                except Exception:  # noqa: BLE001
                    continue
                has_any, has_non_arch = self._scan_block(bname)
                if not has_any:
                    continue
                if role == "ARCH_BACKGROUND" and not has_non_arch:
                    continue
                block = self.doc.blocks.get(bname)
                if block is None:
                    continue
                try:
                    child_matrix = e.matrix44() @ matrix
                except Exception:  # noqa: BLE001
                    continue
                self._visit(block, child_matrix, group or e.dxf.handle, layer, depth + 1)
            elif kind == "ACAD_TABLE" and depth < MAX_NEST:
                try:
                    bname = e.get_block_name()
                    block = self.doc.blocks.get(bname) if bname else None
                    if block is None:
                        continue
                    ins = Vec3(e.get_insert_location())
                    child_matrix = Matrix44.translate(ins.x, ins.y, ins.z) @ matrix
                except Exception:  # noqa: BLE001
                    continue
                self._visit(block, child_matrix, group or e.dxf.handle, layer, depth + 1)


def labels(doc, roles: dict) -> list[Label]:
    """모델 공간과 블록 안의 글자를 세계 좌표로 펴고 종류를 분류한다."""
    collector = _TextCollector(doc, roles)
    prelim = [
        Label(handle, group, layer, role, x, y, height, text, "OTHER")
        for handle, group, layer, role, x, y, height, text in collector.raw
    ]
    rows = equipment_schedule(prelim)
    schedule_models = {_norm_model_key(r.model) for r in rows if r.model}
    result: list[Label] = []
    for handle, group, layer, role, x, y, height, text in collector.raw:
        kind, model, liq, gas, cap = _classify(text, role, schedule_models)
        result.append(Label(handle, group, layer, role, x, y, height, text, kind, model, liq, gas, cap))
    return result


def note_labels(doc, roles: dict) -> list[Label]:
    collector = _TextCollector(doc, roles, include_demolition=True, visible_only=True)
    return [Label(handle, group, layer, role, x, y, height, text, "OTHER")
            for handle, group, layer, role, x, y, height, text in collector.raw]


# 장비일람표 판독


def _dedup_labels(found: list[Label]) -> list[Label]:
    """같은 자리에 겹쳐 찍힌 동일 글자를 하나로 줄이고 표와 무관한 역할 글자를 뺀다."""
    kept: list[Label] = []
    buckets: dict[tuple[str, int, int], list[Label]] = defaultdict(list)
    for lb in found:
        if lb.role in _SKIP_ROLE_FOR_SCHEDULE:
            continue
        if not lb.text.strip() or lb.height <= 0 or not (math.isfinite(lb.x) and math.isfinite(lb.y)):
            continue
        cell = max(lb.height * 0.5, 1e-3)
        gx, gy = int(round(lb.x / cell)), int(round(lb.y / cell))
        key = (lb.text.strip(), gx, gy)
        dup = False
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for prev in buckets.get((key[0], gx + di, gy + dj), ()):
                    tol = 0.25 * max(lb.height, prev.height)
                    if abs(lb.x - prev.x) <= tol and abs(lb.y - prev.y) <= tol:
                        dup = True
                        break
                if dup:
                    break
            if dup:
                break
        if not dup:
            buckets[key].append(lb)
            kept.append(lb)
    return kept


def _is_unit_label(text: str) -> str | None:
    c = _head_text(text)
    if _UNIT_KW.match(c):
        return "kW"
    if _UNIT_W.match(c):
        return "W"
    if _UNIT_KCAL.match(c):
        return "kcal/h"
    if _UNIT_HP.match(c):
        return "HP"
    if _UNIT_QTY.match(c):
        return "QTY"
    return None


def _extract_unit_from_header(text: str) -> str | None:
    c = _head_text(text)
    if re.search(r"kcal/hr?", c, re.I):
        return "kcal/h"
    if re.search(r"(?:^|[(/])kW(?:[)/]|$)", c, re.I):
        return "kW"
    if re.search(r"\(W\)", c):
        return "W"
    if re.search(r"(?:^|[(/])HP(?:[)/]|$)", c, re.I):
        return "HP"
    return None


def _looks_data_cell(text: str) -> bool:
    """셀 값이 머리글이 아니라 표의 데이터 값 모양인지 판별한다."""
    s = text.strip()
    if not s or s == "-":
        return False
    c = _compact(s)
    if _is_unit_label(c) is not None:
        return False
    if re.match(r"^-?\d+\s*℃$", c) or re.match(r"^-?\d+\s*C$", c, re.I):
        return False
    if _PURE_NUM.match(c):
        return True
    if _parse_capacity(s) is not None:
        return True
    if _looks_like_model(s) is not None:
        return True
    inner = c.strip("()")
    parts = inner.split("/")
    if 2 <= len(parts) <= 3 and all(_PURE_NUM.match(p) for p in parts):
        return True
    if _DIM_TEXT.search(s) or _REFRIGERANT.match(c):
        return True
    return False


def _is_summary_strip(strip: list[Label]) -> bool:
    if not strip:
        return False
    if _SUMMARY_WORD.match(_compact(strip[0].text)):
        return True
    return len(strip) <= 3 and any(_SUMMARY_WORD.match(_compact(lb.text)) for lb in strip)


def _is_note_strip(strip: list[Label]) -> bool:
    if len(strip) > 2:
        return False
    return _NOTE_PREFIX.match(strip[0].text.strip()) is not None


def _title_kind(text: str) -> str | None:
    c = _compact(text).upper()
    if len(c) > 40 or _NON_TITLE_PREFIX.match(c):
        return None
    has_out = any(w in c for w in ("실외기", "OUTDOOR", "ODU"))
    has_in = any(w in c for w in ("실내기", "INDOOR", "IDU"))
    if has_out and not has_in:
        return "OUTDOOR_UNIT"
    if has_in and not has_out:
        return "INDOOR_UNIT"
    return None


def _is_data_strip(strip: list[Label]) -> bool:
    """가로줄이 표의 본문 데이터 행 모양인지 확인한다. 윗첨자만 있는 줄은 걸러낸다."""
    if len(strip) < 3 or _is_summary_strip(strip) or _is_note_strip(strip):
        return False
    if all(len(_compact(lb.text)) == 1 and _compact(lb.text).isdigit() for lb in strip):
        return False
    h_med = sorted(lb.height for lb in strip)[len(strip) // 2]
    data_cells = [
        lb for lb in strip
        if not (len(_compact(lb.text)) == 1 and lb.height < 0.75 * h_med)
        and _looks_data_cell(lb.text)
    ]
    if len(data_cells) < 2:
        return False
    unit_only = sum(1 for lb in strip if _is_unit_label(lb.text) is not None)
    if unit_only >= len(data_cells):
        return False
    # 머리글 전용 낱말이 대부분인 줄은 본문 행이 아니다
    hdr_only = sum(
        1 for lb in strip
        if _extract_unit_from_header(lb.text) is not None or any(w in _compact(lb.text) for w in _COMPONENT_WORDS)
    )
    if hdr_only >= len(data_cells):
        return False
    return True


def _strip_meta(strip: list[Label]) -> tuple[float, float, float, float]:
    y = sum(lb.y for lb in strip) / len(strip)
    h = sorted(lb.height for lb in strip)[len(strip) // 2]
    x0 = min(lb.x - 0.5 * _text_width(lb.text, lb.height) for lb in strip)
    x1 = max(lb.x + 0.5 * _text_width(lb.text, lb.height) for lb in strip)
    return y, h, x0, x1


def _group_data_strips(items: list[Label]) -> list[list[Label]]:
    """글자를 비슷한 높이끼리 같은 가로줄로 묶고 표 사이 가로 빈틈에서 나눈다."""
    ordered = sorted(items, key=lambda lb: (-lb.y, lb.x))
    lines: list[tuple[float, float, list[Label]]] = []  # (avg_y, ref_h, labels)
    for lb in ordered:
        matched = None
        for idx in range(len(lines) - 1, -1, -1):
            ly, lh, bucket = lines[idx]
            if ly - lb.y > 0.7 * max(lh, lb.height):
                if ly - lb.y > 3.0 * max(lh, lb.height):
                    break
                continue
            ratio = max(lh, lb.height) / max(min(lh, lb.height), 1e-6)
            if ratio <= 1.65 and abs(ly - lb.y) <= 0.55 * max(lh, lb.height):
                matched = idx
                break
        if matched is not None:
            ly, lh, bucket = lines[matched]
            n = len(bucket)
            bucket.append(lb)
            lines[matched] = ((ly * n + lb.y) / (n + 1), lh, bucket)
        else:
            lines.append((lb.y, lb.height, [lb]))

    strips: list[list[Label]] = []
    for _ly, _lh, line in lines:
        line.sort(key=lambda lb: lb.x)
        h_med = sorted(lb.height for lb in line)[len(line) // 2]
        cur = [line[0]]
        for lb in line[1:]:
            prev = cur[-1]
            prev_w = _text_width(prev.text, prev.height)
            cur_w = _text_width(lb.text, lb.height)
            edge_gap = (lb.x - 0.5 * cur_w) - (prev.x + 0.5 * prev_w)
            h_ratio = max(prev.height, lb.height) / max(min(prev.height, lb.height), 1e-6)
            if (edge_gap > 25.0 * h_med and (lb.x - prev.x) > 30.0 * h_med) or (
                h_ratio > 1.35 and edge_gap > 10.0 * min(prev.height, lb.height)
            ):
                strips.append(cur)
                cur = [lb]
            else:
                cur.append(lb)
        strips.append(cur)
    return strips


def _find_data_tables(items: list[Label]) -> list[dict]:
    """데이터 행 모양 가로줄을 세로 근접성과 가로 범위로 묶어 표 본문 덩어리를 찾는다."""
    strips = _group_data_strips(items)
    data_strips = [(st, _strip_meta(st)) for st in strips if _is_data_strip(st)]
    barriers = [
        (*_strip_meta(st), _is_note_strip(st))
        for st in strips
        if _is_summary_strip(st) or _is_note_strip(st) or (len(st) == 1 and _title_kind(st[0].text) is not None)
    ]

    tables: list[dict] = []
    for st, (y, h, x0, x1) in data_strips:
        best_idx = None
        best_dy = math.inf
        for idx, tbl in enumerate(tables):
            ref_h = tbl["h"]
            dy = tbl["y_bot"] - y
            if dy < -0.5 * ref_h or dy > 8.5 * ref_h:
                continue
            if not (0.55 <= h / ref_h <= 1.8):
                continue
            overlap = min(x1, tbl["x1"]) - max(x0, tbl["x0"])
            span = max(min(x1 - x0, tbl["x1"] - tbl["x0"]), ref_h)
            if overlap < 0.5 * span:
                continue
            blocked = False
            tbl_mid_x = 0.5 * (tbl["x0"] + tbl["x1"])
            for by, _bh, bx0, bx1, is_note in barriers:
                if y < by < tbl["y_bot"] and min(bx1, tbl["x1"]) - max(bx0, tbl["x0"]) > 0:
                    # 표 오른쪽 절반(비고 열 등)에만 놓인 주석 글자는 행 사이 장벽이 아니다
                    if is_note and bx0 > tbl_mid_x:
                        continue
                    blocked = True
                    break
            if blocked:
                continue
            if abs(dy) < best_dy:
                best_dy = abs(dy)
                best_idx = idx

        if best_idx is None:
            tables.append({
                "anchors": [st],
                "ys": [y],
                "h": h,
                "x0": x0,
                "x1": x1,
                "y_top": y,
                "y_bot": y,
            })
        else:
            tbl = tables[best_idx]
            tbl["anchors"].append(st)
            tbl["ys"].append(y)
            tbl["x0"] = min(tbl["x0"], x0)
            tbl["x1"] = max(tbl["x1"], x1)
            tbl["y_bot"] = min(tbl["y_bot"], y)
            tbl["y_top"] = max(tbl["y_top"], y)

    # 가로와 세로 범위가 겹치는 조각 표(한 행이 빈 칸으로 양분된 경우 등)를 하나로 합친다
    merged: list[dict] = []
    for tbl in tables:
        hit = None
        for cur in merged:
            if not (0.55 <= tbl["h"] / cur["h"] <= 1.8):
                continue
            ref_h = max(tbl["h"], cur["h"])
            x_ov = min(tbl["x1"], cur["x1"]) - max(tbl["x0"], cur["x0"])
            y_ov = min(tbl["y_top"], cur["y_top"]) - max(tbl["y_bot"], cur["y_bot"])
            if x_ov > 0 and y_ov >= -0.8 * ref_h:
                hit = cur
                break
        if hit is None:
            merged.append(tbl)
        else:
            hit["anchors"].extend(tbl["anchors"])
            hit["ys"].extend(tbl["ys"])
            hit["x0"] = min(hit["x0"], tbl["x0"])
            hit["x1"] = max(hit["x1"], tbl["x1"])
            hit["y_bot"] = min(hit["y_bot"], tbl["y_bot"])
            hit["y_top"] = max(hit["y_top"], tbl["y_top"])
    tables = merged

    # 표 가로 범위 안에서 빈 칸 때문에 갈라졌던 데이터 행을 보충한다
    claimed_handles = {lb.handle for tbl in tables for st in tbl["anchors"] for lb in st}
    for tbl in tables:
        h = tbl["h"]
        x_lo, x_hi = tbl["x0"] - 2.5 * h, tbl["x1"] + 2.5 * h
        band = [
            lb for lb in items
            if x_lo <= lb.x <= x_hi
            and lb.y <= tbl["y_top"] + 0.5 * h
            and 0.55 * h <= lb.height <= 1.8 * h
        ]
        band.sort(key=lambda lb: (-lb.y, lb.x))
        row_lines: list[list[Label]] = []
        for lb in band:
            if row_lines and abs(row_lines[-1][0].y - lb.y) <= 0.55 * h:
                row_lines[-1].append(lb)
            else:
                row_lines.append([lb])
        for ln in row_lines:
            ln.sort(key=lambda lb: lb.x)
            ln_y = sum(lb.y for lb in ln) / len(ln)
            if ln_y > tbl["y_top"] - 0.5 * h:
                continue
            if tbl["y_bot"] - ln_y > 8.5 * h:
                break
            if _is_summary_strip(ln) or _is_note_strip(ln) or (len(ln) == 1 and _title_kind(ln[0].text) is not None):
                break
            if any(_is_unit_label(lb.text) is not None or _extract_unit_from_header(lb.text) is not None for lb in ln):
                if ln_y < tbl["y_bot"] - 0.5 * h:
                    break
                continue
            if any(abs(ln_y - ay) <= 0.8 * h for ay in tbl["ys"]):
                continue
            if any(lb.handle in claimed_handles for lb in ln):
                break
            if _is_data_strip(ln):
                tbl["anchors"].append(ln)
                tbl["ys"].append(ln_y)
                tbl["y_bot"] = min(tbl["y_bot"], ln_y)
                claimed_handles.update(lb.handle for lb in ln)
    return tables


def _cluster_x(xs: list[float], tol: float) -> list[float]:
    if not xs:
        return []
    ordered = sorted(xs)
    groups: list[list[float]] = [[ordered[0]]]
    for x in ordered[1:]:
        if x - (sum(groups[-1]) / len(groups[-1])) <= tol:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [sum(g) / len(g) for g in groups]


def _col_bounds(centers: list[float]) -> list[tuple[float, float]]:
    bounds: list[tuple[float, float]] = []
    for i, cx in enumerate(centers):
        left = -math.inf if i == 0 else 0.5 * (centers[i - 1] + cx)
        right = math.inf if i == len(centers) - 1 else 0.5 * (cx + centers[i + 1])
        bounds.append((left, right))
    return bounds


def _find_col(x: float, bounds: list[tuple[float, float]]) -> int:
    for i, (left, right) in enumerate(bounds):
        if left <= x < right:
            return i
    return len(bounds) - 1


def _parse_cooling_cell(texts: list[str], unit: str | None, heating_first: bool = False) -> float | None:
    """냉방 능력 칸의 글자 목록에서 냉방 kW 값을 읽는다."""
    if not texts:
        return None
    if heating_first:
        # 난방이 앞인 칸: '8.0/7.2 kW'는 뒤 숫자만 남긴다. 숫자가 여러 글자로 나뉘면 어느 쪽이 냉방인지 모른다
        texts = [m.expand(r"\2 \3") if (m := _PAIR_WITH_UNIT.match(" ".join(t.split()))) else t for t in texts]
        if unit != "DUAL_KCAL_KW" and sum(any(ch.isdigit() for ch in t) for t in texts) > 1:
            return None
    for t in texts:
        cap = _parse_capacity(t)
        if cap is not None:
            return cap

    if unit == "DUAL_KCAL_KW":
        kw_val: float | None = None
        kcal_val: float | None = None
        for t in texts:
            s = t.strip()
            in_parens = s.startswith("(") and s.endswith(")")
            inner = _compact(s.strip("()"))
            parts = [p for p in inner.split("/") if p]
            idx = 1 if (heating_first and len(parts) >= 2) else 0
            if not parts or not _PURE_NUM.match(parts[idx]):
                continue
            num = float(parts[idx].replace(",", ""))
            if in_parens and num < 1000.0:
                kw_val = round(num, 2)
            elif not in_parens and num >= 500.0:
                kcal_val = round(num / KCAL_PER_KW, 2)
        if kw_val is not None:
            return kw_val
        return kcal_val

    for t in texts:
        inner = _compact(t.strip().strip("()"))
        parts = [p for p in inner.split("/") if p]
        if not parts:
            continue
        idx = 1 if (heating_first and len(parts) >= 2) else 0
        if not _PURE_NUM.match(parts[idx]):
            continue
        num = float(parts[idx].replace(",", ""))
        if num <= 0:
            continue
        if unit == "kW":
            return round(num, 2) if 0.5 <= num <= 1000.0 else None
        if unit == "W":
            return round(num / 1000.0, 2) if num >= 500.0 else None
        if unit == "kcal/h":
            return round(num / KCAL_PER_KW, 2) if num >= 500.0 else None
        if unit is None and 1.0 <= num <= 500.0:
            return round(num, 2)
    return None


def _parse_quantity_cell(texts: list[str]) -> int | None:
    for t in texts:
        c = _compact(t)
        if not _PURE_INT.match(c):
            continue
        digits = re.sub(r"[^\d]", "", c)
        if digits:
            val = int(digits)
            if 0 <= val <= 9999:
                return val
    return None


def _extract_headers_and_title(tbl: dict, items: list[Label], upper_bound_y: float) -> tuple[list[Label], str]:
    """데이터 본문 바로 위쪽에서 머리글 띠와 표 제목을 찾는다."""
    h = tbl["h"]
    x0, x1 = tbl["x0"] - 3.5 * h, tbl["x1"] + 3.5 * h
    y_top = tbl["y_top"]
    # 본문 첫 행 위쪽으로 최대 15배 높이까지 훑되 위쪽 표와 겹치지 않게 끊는다
    max_y = min(upper_bound_y, y_top + 16.0 * h)

    above = [
        lb for lb in items
        if x0 <= lb.x <= x1 and (y_top + 0.4 * h) < lb.y <= max_y
        and 0.55 * h <= lb.height <= 3.5 * h
        and not (len(_compact(lb.text)) == 1 and lb.height < 0.75 * h)
    ]
    if not above:
        return [], ""

    # 위쪽 글자를 가로줄로 묶어 아래에서 위로 올라가며 머리글과 제목을 가른다
    above.sort(key=lambda lb: (lb.y, lb.x))
    lines: list[list[Label]] = []
    for lb in above:
        if lines and abs(lines[-1][0].y - lb.y) <= 0.55 * max(lines[-1][0].height, lb.height):
            lines[-1].append(lb)
        else:
            lines.append([lb])

    max_anchor_cols = max(len(st) for st in tbl["anchors"])
    tbl_mid_x = 0.5 * (tbl["x0"] + tbl["x1"])
    header_labels: list[Label] = []
    title_parts: list[str] = []
    prev_y = y_top
    for ln in lines:
        ln_y = sum(lb.y for lb in ln) / len(ln)
        ln_h = sorted(lb.height for lb in ln)[len(ln) // 2]
        gap = ln_y - prev_y
        if _is_summary_strip(ln):
            break
        if _is_note_strip(ln):
            ln_x0 = min(lb.x - 0.5 * _text_width(lb.text, lb.height) for lb in ln)
            # 머리글을 아직 만나기 전 표 오른쪽 절반(비고 칸)에 놓인 주석 줄은 건너뛴다
            if not header_labels and ln_x0 > tbl_mid_x:
                continue
            break
        if _is_data_strip(ln) and header_labels:
            break
        # 본문 바로 위 첫 줄이 첫 행의 위쪽 꺾인 줄이면 머리글이 아니다
        has_unit_in_ln = any(
            _is_unit_label(lb.text) is not None or _extract_unit_from_header(lb.text) is not None
            for lb in ln
        )
        if not header_labels and not has_unit_in_ln and gap <= 1.8 * h:
            sparse_limit = max(2, int(0.35 * max_anchor_cols))
            if len(ln) <= sparse_limit and (
                gap <= 1.15 * h
                or any(_looks_data_cell(lb.text) for lb in ln)
                or all(len(_compact(lb.text)) <= 4 for lb in ln)
            ):
                continue

        # 표 제목 줄인지 확인한다(단독 줄이며 실외기/실내기/표 제목 표식을 포함하거나 큰 글자)
        ln_text = " ".join(lb.text.strip() for lb in sorted(ln, key=lambda x: x.x))
        is_title_line = (
            len(ln) <= 2
            and (
                ln_text.startswith(("▣", "◎", "■", "□"))
                or _title_kind(ln_text) is not None
                or ("일람표" in _compact(ln_text) and len(_compact(ln_text)) <= 16)
            )
        )
        if is_title_line:
            if gap <= 8.0 * h:
                title_parts.append(ln_text)
                if _title_kind(ln_text) is not None or any(w in _compact(ln_text).upper() for w in _NON_EQUIP_TITLE):
                    break
                prev_y = ln_y
                continue
            break

        # 머리글 띠 안의 세로 간격이 너무 벌어지면 머리글이 끝난 것이다
        max_gap = 6.0 * h if not header_labels else 4.0 * max(h, ln_h)
        if gap > max_gap:
            break
        # 글자가 본문보다 훨씬 크고 단독이면 제목으로만 본다
        if len(ln) == 1 and ln_h > 1.35 * h and header_labels:
            title_parts.append(ln_text)
            break
        header_labels.extend(ln)
        prev_y = ln_y

    # 왼쪽 첫 열(품번, 분류 등)이 2줄 셀이라 앵커에서 빠진 경우 같은 머리글 띠의 인접 열 머리글을 보충한다
    if header_labels:
        hdr_y_min = min(lb.y for lb in header_labels) - 0.5 * h
        hdr_y_max = max(lb.y for lb in header_labels) + 0.5 * h
        seen_ids = {id(lb) for lb in header_labels}
        band_cands = [
            lb for lb in items
            if id(lb) not in seen_ids
            and hdr_y_min <= lb.y <= hdr_y_max
            and 0.7 * h <= lb.height <= 1.5 * h
            and not _looks_data_cell(lb.text)
            and not _is_note_strip([lb])
            and not _is_summary_strip([lb])
        ]
        # 현재 머리글 왼쪽 끝에서 10h 이내로 이어지는 인접 머리글만 단계적으로 포함한다
        changed = True
        while changed:
            changed = False
            cur_left = min(lb.x - 0.5 * _text_width(lb.text, lb.height) for lb in header_labels)
            for lb in list(band_cands):
                r_edge = lb.x + 0.5 * _text_width(lb.text, lb.height)
                if cur_left - 10.0 * h <= r_edge <= cur_left + 1.5 * h:
                    header_labels.append(lb)
                    band_cands.remove(lb)
                    changed = True

    return header_labels, " ".join(title_parts)


def _infer_columns(
    header_labels: list[Label],
    rows_cells: list[dict[int, list[Label]]],
    col_centers: list[float],
    col_bounds: list[tuple[float, float]],
    h_med: float,
) -> dict:
    """표의 열 역할을 단위와 값 모양, 상위 통합 머리글, 보조 낱말로 정한다."""
    n_cols = len(col_centers)
    col_headers: list[list[Label]] = [[] for _ in range(n_cols)]
    for lb in header_labels:
        col_headers[_find_col(lb.x, col_bounds)].append(lb)

    # 머리글을 세로 줄로 나누어 위쪽 통합 제목(여러 하위 열을 묶는 제목)을 하위 열에 전파한다
    col_super: list[list[str]] = [[] for _ in range(n_cols)]
    comp_xs: list[float] = []
    if header_labels:
        y_top = max(lb.y for lb in header_labels)
        y_bot = min(lb.y for lb in header_labels)
        hdr_span = y_top - y_bot
        # 각 열의 가장 위 머리글 y를 구한다
        col_max_y = [max((lb.y for lb in col_headers[j]), default=-math.inf) for j in range(n_cols)]
        top_row = [lb for lb in header_labels if y_top - lb.y <= 0.9 * h_med]
        top_row.sort(key=lambda lb: lb.x)
        # 통합 제목은 아래쪽에 별도 하위 머리글이 존재하는 경우만 전파한다
        if hdr_span > 1.2 * h_med and top_row:
            # 윗줄 통합 제목들의 가로 구간(인접 통합 제목의 중간점)을 만든다
            top_xs = [lb.x for lb in top_row]
            top_bounds = _col_bounds(top_xs)
            for j in range(n_cols):
                # 이 열에 자체 최상단 머리글이 없고 아래쪽 하위 머리글만 있을 때만 통합 제목을 물려받는다
                if col_max_y[j] < y_top - 0.9 * h_med:
                    ti = _find_col(col_centers[j], top_bounds)
                    top_left = top_row[ti].x - 0.5 * _text_width(top_row[ti].text, top_row[ti].height)
                    # 통합 제목이 열 왼쪽 끝보다 지나치게 멀면 물려주지 않는다
                    if abs(col_centers[j] - top_xs[ti]) <= 18.0 * h_med or (ti > 0 and top_bounds[ti][0] <= col_centers[j] <= top_bounds[ti][1]):
                        # 첫 번째 통합 제목 왼쪽 바깥의 독립 열(수량, 분류, 기호 등)에는 물려주지 않는다
                        if not (ti == 0 and col_centers[j] < top_left - 1.5 * h_med):
                            col_super[j].append(_head_text(top_row[ti].text))
        for lb in header_labels:
            if any(w in _compact(lb.text) for w in _COMPONENT_WORDS):
                comp_xs.append(lb.x)

    first_comp_x = min(comp_xs) if comp_xs else math.inf

    def hdr_texts(j: int) -> list[str]:
        return [_head_text(lb.text) for lb in sorted(col_headers[j], key=lambda x: -x.y)]

    def is_under_component(j: int) -> bool:
        own = hdr_texts(j)
        if any(any(w in t for w in _COMPONENT_WORDS) for t in own):
            return True
        if any(any(w in t for w in _COMPONENT_WORDS) for t in col_super[j]):
            return True
        if comp_xs and col_centers[j] >= first_comp_x - 1.5 * h_med:
            return True
        return False

    col_vals: list[list[list[str]]] = [[] for _ in range(n_cols)]
    for r in rows_cells:
        for j in range(n_cols):
            if j in r:
                col_vals[j].append([lb.text.strip() for lb in r[j] if lb.text.strip() and lb.text.strip() != "-"])

    # 1. 냉방 용량 열 찾기
    cap_candidates: list[tuple[int, int, str | None, bool]] = []
    cap_unread = False              # 냉방 용량 열은 있지만 단위를 몰라 읽지 않았다
    for j in range(n_cols):
        own = hdr_texts(j)
        sup = col_super[j]
        own_joined = " ".join(own)
        own_upper = own_joined.upper()
        all_joined = own_upper + " " + " ".join(sup).upper()

        if any(w in all_joined for w in _CAP_BAD_HEAD) or _RATIO.search(all_joined) or not any(w in all_joined for w in _CAP_WORDS):
            continue
        has_cool_word = any(w in all_joined for w in _COOL_WORDS)
        has_capacity_word = any(w in all_joined for w in ("능력", "용량", "CAPA"))
        if not (has_cool_word and has_capacity_word) and any(w in all_joined for w in _CAP_WEAK_BAD_HEAD):
            continue
        if _OTHER_CAP_UNIT.search(own_upper):
            cap_unread = cap_unread or has_cool_word
            continue
        # 수량이나 기호 전용 머리글, 단위 열은 용량 열로 고르지 않는다
        if any(_is_unit_label(t) == "QTY" or "(대)" in t or "(EA)" in t.upper() for t in own):
            continue
        if any(w in own_joined.upper() for w in ("수량", "대수", "QTY", "Q'TY", "기호", "장비번호", "기기번호", "MARK", "TAG")):
            continue
        # '냉난방' 안의 '난방'을 난방 전용으로 오인하지 않게 떼고 판별한다
        stripped_pair = all_joined.replace("냉난방", "")
        heat_words = ("난방", "HEATING")
        # 이 열의 머리글이 난방이면 위 통합 제목에 냉난방이 있어도 난방 열이다
        own_rest = [t.upper().replace("냉난방", "") for t in own]
        own_heat = any(w in t for t in own_rest for w in heat_words) and not any(w in t for t in own_rest for w in _COOL_WORDS)
        if own_heat or (any(w in stripped_pair for w in heat_words) and not has_cool_word):
            continue

        units_found: list[str] = []
        for t in own:
            u = _is_unit_label(t) or _extract_unit_from_header(t)
            if u in ("kW", "W", "kcal/h"):
                units_found.append(u)
        cell_units: set[str] = set()
        for cell in col_vals[j]:
            for t in cell:
                um = _CAP_UNIT_IN_TEXT.search(t)
                if um:
                    cell_units.add("kW" if um.group(2).lower() == "kw" else "kcal/h")

        unit: str | None = None
        if "kcal/h" in units_found and "kW" in units_found:
            unit = "DUAL_KCAL_KW"
        elif "kW" in units_found or "kW" in cell_units:
            unit = "kW"
        elif "W" in units_found:
            unit = "W"
        elif "kcal/h" in units_found or "kcal/h" in cell_units:
            unit = "kcal/h"

        # 단위를 생략한 열은 냉방이나 능력, 용량이라고 적혔을 때만 kW로 본다. 모르는 단위가 적힌 열은 읽지 않는다
        if unit is None and not has_cool_word and not any(w in own_joined for w in ("능력", "용량")):
            continue
        if unit is None and (_OTHER_CAP_UNIT.search(all_joined) or _PAREN_UNIT.search(own_upper)):
            cap_unread = cap_unread or has_cool_word
            continue

        # 냉방과 난방 가운데 먼저 적힌 쪽이 앞 숫자다. HEAT PUMP는 난방이 아니다
        first = re.search(r"냉방|냉/난|COOL|난방|난/냉|HEAT(?!\s*PUMP)", stripped_pair)
        heating_first = has_cool_word and first is not None and first[0] in ("난방", "난/냉", "HEAT")

        parsed = [v for cell in col_vals[j] if (v := _parse_cooling_cell(cell, unit, heating_first)) is not None]
        if not parsed:
            continue
        score = 0
        if has_cool_word:
            score += 45
        if unit in ("kW", "DUAL_KCAL_KW"):
            score += 30
        elif unit == "W":
            score += 25
        elif unit == "kcal/h":
            score += 20
        score += min(len(parsed) * 2, 20)
        cap_candidates.append((score, j, unit, heating_first))

    cap_candidates.sort(key=lambda x: (-x[0], x[1]))
    cap_cols: list[tuple[int, str | None, bool]] = []
    for _score, j, u, hf in cap_candidates:
        if not cap_cols:
            cap_cols.append((j, u, hf))
        elif len(cap_cols) == 1 and u is not None:
            cap_cols.append((j, u, hf))
            break
    used_cols = {j for j, _, _ in cap_cols}

    # 2. 모델 열 찾기
    model_col: int | None = None
    best_model_score = 0
    for j in range(n_cols):
        if j in used_cols or is_under_component(j):
            continue
        own_joined = " ".join(hdr_texts(j))
        if any(w in own_joined for w in ("조합", "비고", "위치", "전원", "냉매", "판넬", "패널")):
            continue
        has_model_hdr = any(w in own_joined.upper() for w in ("모델", "MODEL", "형번"))
        non_empty = [cell for cell in col_vals[j] if cell]
        if not non_empty:
            continue
        single_matches = sum(
            1 for cell in non_empty
            if len(cell) == 1 and "," not in cell[0] and _looks_like_model(cell[0]) is not None
        )
        ratio = single_matches / len(non_empty)
        if not has_model_hdr and (single_matches == 0 or ratio < 0.5):
            continue
        score = (50 if has_model_hdr else 0) + int(ratio * 40) - j
        if score > best_model_score:
            best_model_score = score
            model_col = j
    if model_col is not None:
        used_cols.add(model_col)

    # 3. 수량 열 찾기
    qty_col: int | None = None
    best_qty_score = 0
    for j in range(n_cols):
        if j in used_cols or is_under_component(j):
            continue
        own = hdr_texts(j)
        own_joined = " ".join(own)
        if _NON_QTY_UNIT.search(own_joined) or any(
            w in own_joined.upper()
            for w in ("호칭", "마력", "중량", "소음", "정압", "냉동톤", "조합", "기호", "장비번호", "기기번호", "MARK", "TAG", "냉방", "난방", "능력", "용량")
        ):
            continue
        non_empty = [cell for cell in col_vals[j] if cell]
        has_qty_unit = any(_is_unit_label(t) == "QTY" or "(대)" in t or "(EA)" in t.upper() for t in own) or any(
            re.search(r"\d(?:대|EA|SET)$", _compact(t), re.I) for cell in non_empty for t in cell)
        has_qty_hdr = any(w in own_joined.upper() for w in _QTY_WORDS)
        if not (has_qty_unit or has_qty_hdr):       # 층이나 번호도 정수라 값 모양만으로는 수량으로 보지 않는다
            continue
        if not non_empty:
            continue
        int_matches = sum(1 for cell in non_empty if len(cell) == 1 and _parse_quantity_cell(cell) is not None)
        ratio = int_matches / len(non_empty)
        if int_matches == 0 or ratio < 0.6:
            continue
        score = (40 if has_qty_unit else 0) + (40 if has_qty_hdr else 0) + int(ratio * 20)
        if score > best_qty_score:
            best_qty_score = score
            qty_col = j
    if qty_col is not None:
        used_cols.add(qty_col)

    # 4. 기호 열 찾기
    mark_col: int | None = None
    best_mark_score = 0
    for j in range(n_cols):
        own_joined = " ".join(hdr_texts(j)).upper()
        has_mark_hdr = any(w in own_joined for w in ("기호", "장비번호", "기기번호", "MARK", "TAG"))
        non_empty = [cell for cell in col_vals[j] if cell]
        if not non_empty:
            continue
        ehp_marks = sum(bool(re.fullmatch(r"(?:\d+(?:\.\d+)?HPEHP|EHP\d+(?:\.\d+)?HP)",
                                         _compact("".join(cell)).upper())) for cell in non_empty)
        repeated_ehp = ehp_marks >= 2 and ehp_marks * 2 >= len(non_empty)
        if j in used_cols or (not repeated_ehp and (j >= 4 or is_under_component(j))):
            continue
        short_codes = sum(
            1 for cell in non_empty
            if len(" ".join(cell)) <= 22 and not all(_PURE_NUM.match(_compact(t)) for t in cell)
        )
        ratio = short_codes / len(non_empty)
        if not repeated_ehp and not has_mark_hdr and (j > 0 or ratio < 0.7):
            continue
        ko_words = sum(1 for cell in non_empty if sum(1 for ch in " ".join(cell) if "\uac00" <= ch <= "\ud7a3") >= 3)
        if not has_mark_hdr and ko_words > len(non_empty) * 0.5:
            continue
        score = (100 if repeated_ehp else 50 if has_mark_hdr else 10) + int(ratio * 20) - j * 3
        if score > best_mark_score:
            best_mark_score = score
            mark_col = j
    if mark_col is not None:
        used_cols.add(mark_col)

    # 5. 형식 열 찾기
    type_col: int | None = None
    best_type_score = 0
    for j in range(n_cols):
        if j in used_cols or is_under_component(j):
            continue
        own_joined = " ".join(hdr_texts(j)).upper()
        if any(w in own_joined for w in ("비고", "위치", "냉매", "전원", "조합")):
            continue
        has_type_hdr = any(w in own_joined for w in ("형식", "분류", "명칭", "기종", "종류", "TYPE"))
        non_empty = [cell for cell in col_vals[j] if cell]
        if not non_empty:
            continue
        desc_matches = sum(
            1 for cell in non_empty
            if (
                not all(_PURE_NUM.match(_compact(t)) for t in cell)
                and not _DIM_TEXT.search(" ".join(cell))
                and not _REFRIGERANT.match(_compact(" ".join(cell)))
                and not _ELEC_TEXT.search(" ".join(cell))
                and len(" ".join(cell)) <= 40
            )
        )
        ratio = desc_matches / len(non_empty)
        if desc_matches == 0 or ratio < 0.6:
            continue
        if not has_type_hdr:
            if j > min(4, n_cols - 1):
                continue
            has_text_word = any(
                any("\uac00" <= ch <= "\ud7a3" for ch in " ".join(cell))
                or sum(1 for ch in " ".join(cell) if ch.isalpha()) >= 3
                for cell in non_empty
            )
            if not has_text_word:
                continue
        score = (50 if has_type_hdr else 15) + int(ratio * 20) - j
        if score > best_type_score:
            best_type_score = score
            type_col = j

    hdr_col_count = sum(1 for ch in col_headers if ch)
    specs = defaultdict(list)
    for j in range(n_cols):
        own = hdr_texts(j)
        heading = _compact("".join(own + col_super[j]))
        if (any(t in ("난방", "난방능력", "난방용량") for t in own)
                and ("능력" in heading or "용량" in heading)
                and not any(w in heading for w in (*_CAP_BAD_HEAD, "한냉", "한랭", "저온"))
                and any(_is_unit_label(s) == "kW" for s in own)):
            specs["heat"].append(j)
        if "전원" in own:
            specs["power"].append(j)
        if "냉매" in own:
            specs["ref"].append(j)
    return {
        "specs": specs,
        "cap_cols": cap_cols,
        "cap_unread": cap_unread,
        "model_col": model_col,
        "qty_col": qty_col,
        "mark_col": mark_col,
        "type_col": type_col,
        "hdr_col_count": hdr_col_count,
        "all_headers": " ".join(_compact(lb.text) for lb in header_labels),
    }


def _resolve_merged_column(
    body_labels: list[Label],
    anchor_ys: list[float],
    col_idx: int | None,
    col_bounds: list[tuple[float, float]],
    h: float,
) -> dict[int, str]:
    """세로 중앙 배치 근거가 뚜렷한 병합 형식 칸만 해당 행들에 채운다. 위 행을 무조건 내려 채우지 않는다."""
    if col_idx is None or len(anchor_ys) < 2:
        return {}
    col_lbs = [
        lb for lb in body_labels
        if _find_col(lb.x, col_bounds) == col_idx
        and lb.text.strip()
        and lb.text.strip() != "-"
        and not _SUMMARY_WORD.match(_compact(lb.text))
    ]
    if not col_lbs:
        return {}
    pitches = [anchor_ys[i] - anchor_ys[i + 1] for i in range(len(anchor_ys) - 1) if anchor_ys[i] > anchor_ys[i + 1]]
    if not pitches:
        return {}
    pitch = sorted(pitches)[len(pitches) // 2]
    if pitch <= 0:
        return {}

    # 같은 셀 안의 여러 줄 글자를 하나로 묶어 셀 세로 중심을 구한다
    col_lbs.sort(key=lambda lb: (-lb.y, lb.x))
    cell_gap = min(1.2 * h, 0.45 * pitch)
    raw_clusters: list[list[Label]] = []
    for lb in col_lbs:
        if raw_clusters and abs(raw_clusters[-1][-1].y - lb.y) <= cell_gap:
            raw_clusters[-1].append(lb)
        else:
            raw_clusters.append([lb])
    clusters = [
        (
            sum(lb.y for lb in cl) / len(cl),
            " ".join(lb.text.strip() for lb in sorted(cl, key=lambda x: (-x.y, x.x))),
        )
        for cl in raw_clusters
    ]
    n_rows = len(anchor_ys)

    # 열 전체에 글자 덩어리가 하나뿐이면 표 전체 세로 중앙에 놓인 병합 칸인지 확인한다
    if len(clusters) == 1:
        y_c, text_c = clusters[0]
        y_mid = 0.5 * (anchor_ys[0] + anchor_ys[-1])
        if n_rows == 2:
            if (
                abs(y_c - y_mid) <= max(0.30 * pitch, 0.8 * h)
                and abs(y_c - anchor_ys[0]) >= 0.22 * pitch
                and abs(y_c - anchor_ys[1]) >= 0.22 * pitch
            ):
                return {0: text_c, 1: text_c}
        else:
            if (
                # 어느 행 기준선에 맞으면 그 행의 값이다
                min(abs(y_c - y) for y in anchor_ys) >= max(0.12 * pitch, 0.3 * h)
                and abs(y_c - y_mid) <= max(0.35 * pitch, 0.9 * h)
                and abs(y_c - anchor_ys[0]) >= 0.65 * pitch
                and abs(y_c - anchor_ys[-1]) >= 0.65 * pitch
            ):
                return {r: text_c for r in range(n_rows)}
        return {}

    # 여러 덩어리가 있을 때는 행 기준선에서 벗어나 두 행 사이에 정확히 놓인 병합 칸만 확장한다
    claimed: set[int] = set()
    off_baseline: list[tuple[float, str]] = []
    for y_c, text_c in clusters:
        best_r = min(range(n_rows), key=lambda r: abs(y_c - anchor_ys[r]))
        if abs(y_c - anchor_ys[best_r]) < 0.25 * pitch:
            claimed.add(best_r)
        else:
            off_baseline.append((y_c, text_c))

    merged: dict[int, str] = {}
    all_ys = [y for y, _ in clusters]
    for y_c, text_c in off_baseline:
        pair = None
        for r in range(n_rows - 1):
            if anchor_ys[r + 1] < y_c < anchor_ys[r]:
                if abs(y_c - 0.5 * (anchor_ys[r] + anchor_ys[r + 1])) <= 0.28 * pitch:
                    pair = (r, r + 1)
                break
        if pair is None:
            continue
        lo, hi = pair
        if lo in claimed or hi in claimed:
            continue
        while lo - 1 >= 0 and hi + 1 < n_rows:
            if (lo - 1) in claimed or (hi + 1) in claimed:
                break
            d_lo = abs(anchor_ys[lo - 1] - y_c)
            d_hi = abs(anchor_ys[hi + 1] - y_c)
            if any(y != y_c and abs(anchor_ys[lo - 1] - y) <= d_lo for y in all_ys):
                break
            if any(y != y_c and abs(anchor_ys[hi + 1] - y) <= d_hi for y in all_ys):
                break
            lo -= 1
            hi += 1
        for r in range(lo, hi + 1):
            if r not in merged and r not in claimed:
                merged[r] = text_c
    return merged


def _parse_data_table(tbl: dict, items: list[Label], upper_bound_y: float) -> list[ScheduleRow]:
    """찾아낸 데이터 표 덩어리 하나에서 머리글과 행, 열을 복원해 ScheduleRow 목록을 만든다."""
    h = tbl["h"]
    header_labels, title_text = _extract_headers_and_title(tbl, items, upper_bound_y)
    if not header_labels:
        return []

    title_c = _compact(title_text).upper()
    if any(w in title_c for w in _NON_EQUIP_TITLE):
        return []
    if "배관" in title_c and not any(w in title_c for w in ("실외기", "실내기", "장비", "일람")):
        return []

    # 앵커 행 y 목록 정리: 같은 행 안의 2줄(1.5h 이내)은 칸 수가 가장 많은 주 행을 대표로 고른다
    anchor_pairs = sorted(zip(tbl["ys"], tbl["anchors"]), key=lambda p: -p[0])
    anchor_clusters: list[list[tuple[float, int]]] = []
    for ay, st in anchor_pairs:
        if anchor_clusters and abs(anchor_clusters[-1][0][0] - ay) <= 1.5 * h:
            anchor_clusters[-1].append((ay, len(st)))
        else:
            anchor_clusters.append([(ay, len(st))])
    anchor_ys = [max(cl, key=lambda p: p[1])[0] for cl in anchor_clusters]
    if not anchor_ys:
        return []

    # 표 가로 범위 안에서 본문에 속하는 모든 글자(여러 줄 셀 포함)를 모은다
    hdr_bot = min(lb.y for lb in header_labels)
    hdr_x_min = min(lb.x - 0.5 * _text_width(lb.text, lb.height) for lb in header_labels)
    y_min = anchor_ys[-1] - 2.2 * h
    y_max = min(hdr_bot - 0.3 * h, anchor_ys[0] + 2.2 * h)
    x_min = min(tbl["x0"], hdr_x_min) - 2.5 * h
    x_max = tbl["x1"] + 2.5 * h
    summary_ys = [
        lb.y for lb in items
        if x_min <= lb.x <= x_max and y_min <= lb.y <= y_max
        and _SUMMARY_WORD.match(_compact(lb.text))
    ]
    if summary_ys:
        anchor_ys = [ay for ay in anchor_ys if all(abs(ay - sy) > 0.6 * h for sy in summary_ys)]
        if not anchor_ys:
            return []
        y_min = anchor_ys[-1] - 2.2 * h
        y_max = min(hdr_bot - 0.3 * h, anchor_ys[0] + 2.2 * h)
    body_labels = [
        lb for lb in items
        if x_min <= lb.x <= x_max and y_min <= lb.y <= y_max
        and lb.height >= 0.55 * h
        and not _SUMMARY_WORD.match(_compact(lb.text))
    ]
    if not body_labels:
        return []

    # 본문 전체(여러 줄 셀 포함) x로 열 중심을 잡아 2줄 전용 열도 빠뜨리지 않는다
    col_centers = _cluster_x([lb.x for lb in body_labels], max(1.2 * h, 1e-3))
    if len(col_centers) < 2:
        return []
    col_bounds = _col_bounds(col_centers)

    row_buckets: list[dict[int, list[Label]]] = [defaultdict(list) for _ in anchor_ys]
    for lb in body_labels:
        best_r = min(range(len(anchor_ys)), key=lambda i: abs(lb.y - anchor_ys[i]))
        dy = abs(lb.y - anchor_ys[best_r])
        upper_lim = math.inf if best_r == 0 else 0.5 * (anchor_ys[best_r - 1] - anchor_ys[best_r])
        lower_lim = math.inf if best_r == len(anchor_ys) - 1 else 0.5 * (anchor_ys[best_r] - anchor_ys[best_r + 1])
        half_lim = upper_lim if lb.y >= anchor_ys[best_r] else lower_lim
        in_row_span = anchor_ys[-1] <= lb.y <= anchor_ys[0]
        max_dy = (half_lim + 1e-6) if in_row_span else min(half_lim + 1e-6, 2.2 * h)
        if dy <= max_dy:
            ci = _find_col(lb.x, col_bounds)
            row_buckets[best_r][ci].append(lb)

    for bucket in row_buckets:
        for ci in bucket:
            bucket[ci].sort(key=lambda lb: (-lb.y, lb.x))

    cols = _infer_columns(header_labels, row_buckets, col_centers, col_bounds, h)
    if cols["hdr_col_count"] < 2:
        return []

    cap_cols = cols["cap_cols"]
    model_col = cols["model_col"]
    qty_col = cols["qty_col"]
    mark_col = cols["mark_col"]
    type_col = cols["type_col"]

    table_kind = _title_kind(title_text)
    if table_kind is None:
        all_h = cols["all_headers"]
        if "실외기" in all_h and "실내기" not in all_h:
            table_kind = "OUTDOOR_UNIT"
        elif any(w in all_h for w in ("판넬", "패널", "드레인")):
            table_kind = "INDOOR_UNIT"

    # 장비일람표 판별: 냉방 용량 열과 핵심 열이 있거나 장비 제목과 모델, 형식, 수량 열이 모두 채워진 표.
    # 단위를 몰라 읽지 않은 냉방 용량 열이 있으면 제목과 형식이 없어도 된다
    other_count = sum(x is not None for x in (model_col, qty_col, mark_col, type_col))
    has_cap_table = bool(cap_cols) and other_count >= 1
    has_no_cap_table = False
    if (
        not has_cap_table
        and (cols["cap_unread"] or (table_kind is not None and type_col is not None))
        and len(row_buckets) >= 2
        and model_col is not None
        and qty_col is not None
    ):
        need = [model_col] if cols["cap_unread"] else [model_col, type_col]
        has_no_cap_table = all(sum(1 for b in row_buckets if j in b) >= 0.5 * len(row_buckets) for j in need)
    if not (has_cap_table or has_no_cap_table):
        return []

    merged_types = _resolve_merged_column(body_labels, anchor_ys, type_col, col_bounds, h)

    out: list[ScheduleRow] = []
    for row_idx, bucket in enumerate(row_buckets):
        def cell_labels(ci: int | None) -> list[Label]:
            if ci is None or ci not in bucket:
                return []
            return [lb for lb in bucket[ci] if lb.text.strip() and lb.text.strip() != "-"]

        def cell_texts(ci: int | None) -> list[str]:
            return [lb.text.strip() for lb in cell_labels(ci)]

        mark_parts = cell_texts(mark_col)
        model_parts = cell_texts(model_col)
        type_parts = cell_texts(type_col)

        mark = " ".join(mark_parts) if mark_parts else None
        if mark and _SUMMARY_WORD.match(_compact(mark)):
            continue
        type_text = merged_types.get(row_idx) if row_idx in merged_types else (" ".join(type_parts) if type_parts else None)
        if type_text and _SUMMARY_WORD.match(_compact(type_text)):
            continue

        model: str | None = None
        if model_parts:
            cand = model_parts[0].strip()
            if cand and cand != "-":
                model = cand
        elif mark_parts:
            for part in mark_parts:
                m = _looks_like_model(part)
                if m is not None:
                    model = m
                    break

        cooling_kw: float | None = None
        used_cap_handles: set[str] = set()
        for ci, unit, heating_first in cap_cols:
            c_lbs = cell_labels(ci)
            cooling_kw = _parse_cooling_cell([lb.text.strip() for lb in c_lbs], unit, heating_first)
            if cooling_kw is not None:
                used_cap_handles.update(lb.handle for lb in c_lbs)
                break

        qty_lbs = [lb for lb in cell_labels(qty_col) if lb.handle not in used_cap_handles]
        quantity = _parse_quantity_cell([lb.text.strip() for lb in qty_lbs])
        if model is None and cooling_kw is None and quantity is None:
            continue
        if model is None and mark is None and type_text is None and cooling_kw is None:
            continue
        if model is None and mark is None and quantity is None and type_text in ("실내기", "실외기"):
            continue
        values = {}
        ambiguous = False
        for name, indices in cols["specs"].items():
            cells = [s for ci in indices for s in cell_texts(ci)]
            if len(indices) != 1 or len(cells) > 1:
                ambiguous = True
            elif cells:
                values[name] = _compact(cells[0]).upper()
        heat = _parse_cooling_cell([values["heat"]], "kW", False) if "heat" in values else None
        power = re.sub(r"[,，]", "/", values.get("power", ""))
        ref = values.get("ref", "").replace("-", "")
        if (("heat" in values and not heat) or (power and not re.fullmatch(r"\d/\d/\d{3}/\d{2}", power))
                or (ref and not re.fullmatch(r"R\d{2,4}[A-Z]?", ref))):
            ambiguous = True
        out.append(ScheduleRow(table_kind, mark, model, type_text, cooling_kw, quantity,
                               heat, power or None, ref or None, ambiguous))
    return out


def equipment_schedule(found: list[Label]) -> list[ScheduleRow]:
    """도면 글자 좌표로 장비일람표의 행과 열을 묶어 읽는다."""
    clean = _dedup_labels(found)
    if not clean:
        return []
    tables = _find_data_tables(clean)
    if not tables:
        return []
    # 위에서 아래 순서로 정렬하고 실제로 읽힌 위쪽 표의 하단만 상한으로 쓴다
    tables.sort(key=lambda t: (-t["y_top"], t["x0"]))
    rows: list[ScheduleRow] = []
    accepted: list[dict] = []
    for tbl in tables:
        upper_y = math.inf
        for prev in accepted:
            overlap = min(tbl["x1"], prev["x1"]) - max(tbl["x0"], prev["x0"])
            if overlap > 0 and prev["y_bot"] > tbl["y_top"] + 1.5 * tbl["h"]:
                upper_y = min(upper_y, prev["y_bot"] - 0.5 * prev["h"])
        parsed = _parse_data_table(tbl, clean, upper_y)
        if parsed:
            accepted.append(tbl)
            rows.extend(parsed)
    return rows
