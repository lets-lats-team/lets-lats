"""LATS `.shdx` JSON 읽기와 쓰기, `.shd` 이진 쓰기와 역읽기 (역설계 가이드 8장, 9장, 부록 A. 멀티에이전트 8.1 S8).

중간 트리   `.shdx`와 같은 모양의 dict다. 최상위에 "ProjectInfo"와 계통 키("000_<계통 이름>")가 있다.
            계통 아래 "UnitObject"가 실외기이고 유닛마다 "Pipe", "Accessories"(실외기와 실내기만), "Child"를 둔다.
            "Child" 키는 "<순번>_<m_strUnitID>"이며 `.shd`에는 순번 숫자 순서로 쓴다.
`.shdx`     JsonCpp StyledStreamWriter 모양(탭 들여쓰기, " : ", CRLF, %.17g 실수, 비ASCII는 \\uXXXX)으로 쓴다.
            LATS 원본을 읽어 다시 쓰면 바이트 단위로 같아야 한다.
`.shd`      MFC CArchive 규칙으로 쓴다. 이 모듈은 입력 값을 바꾸지 않는다. 중립 경로나 부속 0개 같은 고정값은
            shd_tree가 적용한다. 역읽기는 같은 규칙으로 트리를 복원하고 마지막 바이트까지 소비했는지 본다.
"""
from __future__ import annotations

import json
import math
import struct
from typing import Any


class ShdFormatError(ValueError):
    """역읽기 실패. 출력 작업은 형식 확인 단계에서 FAILED로 끝난다."""


# ---------- .shdx (JSON) ----------

def read_shdx(data: bytes) -> dict:
    """`.shdx` 바이트 → 중간 트리. 정수와 실수 구분은 json 모듈이 원문대로 지킨다 ("0.0"은 float, "0"은 int)."""
    return json.loads(data.decode("utf-8"))


def write_shdx(tree: dict) -> bytes:
    """중간 트리 → `.shdx` 바이트 (JsonCpp 1.x StyledStreamWriter와 같은 모양)."""
    return _StyledWriter().write(tree)


def _json_number(v: float) -> str:
    if math.isnan(v):
        return "null"
    if math.isinf(v):
        return "1e+9999" if v > 0 else "-1e+9999"
    s = "%.17g" % v
    return s if ("." in s or "e" in s) else s + ".0"


def _json_quote(s: str) -> str:
    out = ['"']
    for ch in s:
        cp = ord(ch)
        if ch in '"\\':
            out.append("\\" + ch)
        elif ch in "\b\f\n\r\t":
            out.append({"\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}[ch])
        elif 0x20 <= cp < 0x80:
            out.append(ch)
        elif 0xD800 <= cp < 0xE000:
            out.append("\\ufffd")              # JsonCpp 1.9.5는 짝 없는 서로게이트를 U+FFFD로 바꾼다
        elif cp < 0x10000:
            out.append("\\u%04x" % cp)
        else:
            cp -= 0x10000
            out.append("\\u%04x\\u%04x" % (0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)))
    out.append('"')
    return "".join(out)


def _key_order(k: str) -> bytes:
    # JsonCpp 객체는 키를 바이트 순서(std::map)로 쓴다
    return k.encode("utf-8", "surrogatepass")


class _StyledWriter:
    RIGHT_MARGIN = 74

    def __init__(self) -> None:
        self.doc: list[str] = []
        self.indent = ""
        self.indented = True
        self.child_values: list[str] = []
        self.add_child = False

    def write(self, root: Any) -> bytes:
        self.value(root)
        self.doc.append("\n")
        return "".join(self.doc).replace("\n", "\r\n").encode("ascii")

    def push(self, s: str) -> None:
        if self.add_child:
            self.child_values.append(s)
        else:
            self.doc.append(s)

    def write_indent(self) -> None:
        self.doc.append("\n" + self.indent)

    def with_indent(self, s: str) -> None:
        if not self.indented:
            self.write_indent()
        self.doc.append(s)
        self.indented = False

    def value(self, v: Any) -> None:
        if v is None:
            self.push("null")
        elif isinstance(v, bool):
            self.push("true" if v else "false")
        elif isinstance(v, int):
            self.push(str(v))
        elif isinstance(v, float):
            self.push(_json_number(v))
        elif isinstance(v, str):
            self.push(_json_quote(v))
        elif isinstance(v, list):
            self.array(v)
        elif isinstance(v, dict):
            if not v:
                self.push("{}")
                return
            self.with_indent("{")
            self.indent += "\t"
            keys = sorted(v, key=_key_order)
            for i, k in enumerate(keys):
                self.with_indent(_json_quote(k))
                self.doc.append(" : ")
                self.value(v[k])
                if i + 1 < len(keys):
                    self.doc.append(",")
            self.indent = self.indent[:-1]
            self.with_indent("}")
        else:
            raise TypeError(f"JSON으로 쓸 수 없는 값: {type(v).__name__}")

    def array(self, v: list) -> None:
        if not v:
            self.push("[]")
            return
        if self.multiline(v):
            self.with_indent("[")
            self.indent += "\t"
            has_child = bool(self.child_values)
            for i, c in enumerate(v):
                if has_child:
                    self.with_indent(self.child_values[i])
                else:
                    if not self.indented:
                        self.write_indent()
                    self.indented = True
                    self.value(c)
                    self.indented = False
                if i + 1 < len(v):
                    self.doc.append(",")
            self.indent = self.indent[:-1]
            self.with_indent("]")
        else:
            self.doc.append("[ " + ", ".join(self.child_values) + " ]")

    def multiline(self, v: list) -> bool:
        multi = len(v) * 3 >= self.RIGHT_MARGIN
        self.child_values = []
        for c in v:
            if multi:
                break
            multi = isinstance(c, (list, dict)) and bool(c)
        if not multi:
            self.add_child = True
            length = 4 + (len(v) - 1) * 2
            for c in v:
                self.value(c)
                length += len(self.child_values[-1])
            self.add_child = False
            multi = length >= self.RIGHT_MARGIN
        return multi


# ---------- .shd 필드 순서 (부록 A) ----------
# (이름, 형식, 기본값). 형식: s = CString, i = int32, f = float32, b = BYTE. "_"로 시작하는 이름은 `.shdx`에 없는 칸이다.

def _fields(kind: str, names: str, default: Any = None) -> list[tuple[str, str, Any]]:
    d = {"s": "", "i": 0, "f": 0.0, "b": 0}[kind] if default is None else default
    return [(n, kind, d) for n in names.split()]


PROJECT_FIELDS = (
    _fields("s", "m_strPreparedOn m_strPJTPath m_strPJTName m_strComment")
    + _fields("i", "m_iLocationID")
    + _fields("s", "m_strContractorAddr m_strContractorCity m_strContractorCountry m_strContractorEmail "
                   "m_strContractorName m_strContractorPhone m_strContractorFax m_strContractorState")
    + _fields("s", "m_strCustomerAddr m_strCustomerCity m_strCustomerCountry m_strCustomerEmail "
                   "m_strCustomerFax m_strCustomerName m_strCustomerPhone m_strCustomerState")
    + _fields("f", "m_fCoolInDbt m_fCoolInRh m_fCoolInWbt m_fCoolOutDbt m_fCoolOutRh m_fCoolOutWbt "
                   "m_fHeatInDbt m_fHeatInRh m_fHeatInWbt m_fHeatOutDbt m_fHeatOutRh m_fHeatOutWbt m_fElevation")
    + _fields("i", "m_bDiversity m_bHydroKitOperationModeLock m_bIncludeFutureIDU m_bAltitudeFactor")
)

SYSTEM_FIELDS = (
    _fields("s", "m_sSystemName") + _fields("f", "m_fPipeLen") + _fields("i", "m_iLoadType m_iODUType")
    + _fields("f", "m_fInCoolRH m_fInCoolWB m_fInCoolDB m_fInHeatRH m_fInHeatWB m_fInHeatDB")
    + _fields("i", "m_bConditional_SUPER_II m_iDiameterID_MainBR")
    + _fields("f", "m_fLongestLengthFromBR m_fTotLength m_fRealLongestLength m_fLongestLength "
                   "m_fTotalIndoorPower m_fTotalFLA")
    + _fields("i", "m_iPlus m_iRegion")
    + _fields("f", "m_fODUMultiFrame_BBLA m_fODUMultiFrame_BBLB m_fODUMultiFrame_OBLA m_fODUMultiFrame_OBLB "
                   "m_fODUMultiFrame_OBLC m_fODUMultiFrame_OBLD m_fODUMultiFrame_HB m_fODUMultiFrame_HC "
                   "m_fODUMultiFrame_HD")
    + _fields("i", "m_dODUMultiFrameDiaID_BBLA m_dODUMultiFrameDiaID_BBLB m_dODUMultiFrameDiaID_OBLA "
                   "m_dODUMultiFrameDiaID_OBLB m_dODUMultiFrameDiaID_OBLC m_dODUMultiFrameDiaID_OBLD")
    + _fields("i", "m_bSLC SystemType")
)

UNIT_A_FIELDS = (
    _fields("s", "m_strSubstitute") + _fields("f", "m_fMaxPipeLen")
    + _fields("i", "m_iHeaderNumber m_iRefType m_iHzType m_iHeightDiv") + _fields("f", "m_fAddRef m_fHeightDiff")
    + _fields("s", "m_strIDUCapas") + _fields("i", "m_iBranchType") + _fields("s", "m_strPower")
    + _fields("i", "m_iNumIDU m_iIDUType m_iUnitID") + _fields("s", "m_strUnitModelName")
    + _fields("i", "m_dChildNum m_dDepth m_dChildCount m_dUnitType") + _fields("s", "m_strUnitID")
    + _fields("f", "m_fNominalCapa m_fTotalCoolingCapacity m_fSensibleCoolingCapacity m_fTotalHeatingCapacity "
                   "m_fTotalCoolingLoad m_fSensibleCoolingLoad m_fTotalHeatingLoad m_fCoolPower m_fHeatPower")
    + _fields("i", "m_iLoadType m_iRunType") + _fields("s", "m_strGasDiameter m_strLiquidDiameter")
)

UNIT_B_FIELDS = (
    _fields("i", "m_iDiameterID m_bDefrostingF") + _fields("f", "m_fHeightFromFloor")
    + _fields("i", "m_uniqueId m_iCheckCode m_bIncreaseDia m_bHide")
    + _fields("f", "m_fRatedPower m_fFLA m_fWaterInletTemp m_fWaterInletTempHeating m_fWaterFlowRate "
                   "m_fWaterOutletTemp m_fWaterOutletTempHeating m_fNominalCapaForBTU")
    + _fields("s", "m_sSystemName") + _fields("i", "m_dEEVCAPAIndex") + _fields("f", "m_fHeatExVolume")
    + _fields("f", "m_fWaterConcentration") + _fields("i", "m_dWaterFluid")
    + _fields("f", "m_fRoomTempCoolDBT m_fRoomTempCoolWBT m_fRoomTempHeatDBT m_fRoomTempHeatWBT m_fRoomTempCoolRH")
    + _fields("b", "bIs76kOr96k") + _fields("i", "m_iPlus") + _fields("f", "m_fESP m_fESPSettingValue")
    + _fields("i", "m_dGENERATION m_dAIRFLOW_RATED") + _fields("f", "m_fTotalReheatCapacity")
    + _fields("i", "_i352") + _fields("f", "m_fAIRFLOW_RATED") + _fields("i", "m_dAirCurtainType")
    + _fields("s", "m_sUserTag") + _fields("i", "m_bFutureIDU") + _fields("f", "m_fPercentEASA")
    + _fields("f", "m_fOnCoilCoolDBT m_fOnCoilCoolWBT m_fOnCoilHeatDBT") + _fields("s", "m_sCOMBINATION")
    + _fields("f", "_f536") + _fields("i", "_i540") + _fields("f", "m_fEEVCAPACapa")
    + _fields("f", "_f544", 2.2) + _fields("i", "_i548", 1)
    + _fields("f", "_f552 _f556 _f560 _f564 _f568 _f572")
)

PIPE_FIELDS = (
    _fields("f", "m_fPipeLength") + _fields("i", "m_dPipeModelID") + _fields("f", "m_fRealPipeLength")
    + _fields("i", "m_dElbowCount _i16 m_bendingNum") + _fields("s", "m_gasDia")
)

# 부록 A.6. 프로젝트용 부속을 쓰면 LATS가 수량을 잘못 읽는다.
ACCESSORY_FIELDS = (
    _fields("i", "m_bSelect m_iBasicCount _i8") + _fields("s", "_s0 m_strDescription m_strModelName _s3 _s4")
    + _fields("s", "m_strAccType _s6 _s7 _s8") + _fields("i", "_i_end")
)

VER_MAIN, VER_PROJECT, VER_SYSTEM, VER_SYSTEM_MV, VER_UNIT, VER_PIPE = (
    "1.0.0.0", "1.0.0.2", "1.0.0.0", "1.0.0.1", "1.0.0.9", "1.0.0.0")
CLS_UNIT, CLS_PIPE = "CShareData_UnitObjectMultiV", "CShareData_PipeObject"
CLS_ACC, VER_ACC = "CShareData_AccessaryModelData", "1.0.0.0"
LEGACY_ACC = "CAccessaryModelData"
MULTI_V = 0                            # SystemType. 이 모듈은 Multi V 본문만 안다
ACCESSORY_UNIT_TYPES = (0, 3)          # 실외기, 실내기만 부속 목록을 쓴다
MAX_DEPTH = 64                         # 역읽기 재귀 한도. 실제 계통 깊이는 10 안팎이다
MAX_MAP_INDEX = 0x7FFE                 # MFC 짧은 태그 범위. 넘으면 큰 태그 규칙이 필요하다 (계통 하나는 수십 개)
FILE_MAGIC = b"\xff\xfe\xff\x07"       # 유니코드 CString 표시와 길이 7 ("1.0.0.0")


# ---------- .shd 쓰기 ----------

def write_shd(tree: dict) -> bytes:
    """중간 트리 → `.shd` 바이트. 트리에 없는 필드는 생성자 기본값을 쓴다."""
    return _ShdWriter().write(tree)


def _by_prefix(items: list[tuple[str, Any]], what: str) -> list[tuple[str, Any]]:
    """키 앞 숫자 순서 ("10_x"가 "9_x" 뒤). 계통 키와 Child 키가 같은 규칙이다."""
    def _prefix_num(kv: tuple[Any, Any]) -> int:
        key = kv[0]
        if not isinstance(key, str):
            raise ValueError(f"{what} 키는 문자열이어야 함 ({key!r})")
        return int(key.split("_", 1)[0])

    try:
        return sorted(items, key=_prefix_num)
    except ValueError as e:
        raise ValueError(f"{what} 키는 '<순번>_<이름>' 모양이어야 함: {e}") from None


def _system_items(tree: dict) -> list[tuple[str, dict]]:
    return _by_prefix([(k, v) for k, v in tree.items() if k != "ProjectInfo"], "계통")


def _child_items(node: dict) -> list[tuple[str, dict]]:
    return _by_prefix(list((node.get("Child") or {}).items()), "Child")


class _ShdWriter:
    def __init__(self) -> None:
        self.out = bytearray()
        self.next_index = 1
        self.classes: dict[str, int] = {}

    def write(self, tree: dict) -> bytes:
        self.cstr(VER_MAIN)
        self.cstr(VER_PROJECT)
        self.fields(PROJECT_FIELDS, tree.get("ProjectInfo") or {})
        systems = _system_items(tree)
        self.out += struct.pack("<i", len(systems))
        for key, sysd in systems:
            if sysd.get("SystemType", 0) != MULTI_V:      # 0.5 같은 값을 int로 잘라 받지 않는다
                raise ValueError(f"{key}: Multi V(SystemType 0) 계통만 쓸 수 있음")
            self.cstr(VER_SYSTEM)
            self.out += struct.pack("<i", MULTI_V)
            self.cstr(VER_SYSTEM_MV)
            self.fields(SYSTEM_FIELDS, sysd)
            self.object_tag(CLS_UNIT)
            self.unit(sysd.get("UnitObject") or {}, 0)
        return bytes(self.out)

    def cstr(self, s: str) -> None:
        u = s.encode("utf-16-le")                      # 짝 없는 서로게이트는 UnicodeEncodeError(ValueError)
        n = len(u) // 2
        if n >= 0xFFFE:
            raise ValueError(f"문자열이 너무 김 ({n}자). MFC 확장 길이 규칙은 지원하지 않음")
        self.out += b"\xff\xfe\xff" + (bytes([n]) if n < 255 else b"\xff" + struct.pack("<H", n)) + u

    def fields(self, spec, data: dict) -> None:
        for name, kind, default in spec:
            v = data.get(name, default)
            if kind == "s":
                self.cstr(str(v))
            elif kind == "f":
                self.out += struct.pack("<f", float(v))   # .shdx는 일부 실수를 "3.84"처럼 글자로 둔다
            elif kind == "i":
                self.out += struct.pack("<i", int(v))
            else:
                self.out += struct.pack("<B", int(v))

    def object_tag(self, cls: str) -> None:
        if cls in self.classes:
            self.out += struct.pack("<H", 0x8000 | self.classes[cls])
        else:
            self.out += struct.pack("<HHH", 0xFFFF, 1, len(cls)) + cls.encode("ascii")
            self.classes[cls] = self.bump()
        self.bump()                                     # 객체도 클래스와 같은 번호 칸을 하나 쓴다

    def bump(self) -> int:
        i = self.next_index
        if i > MAX_MAP_INDEX:
            raise ValueError("객체 수가 MFC 짧은 태그 범위를 넘음")
        self.next_index += 1
        return i

    def unit(self, node: dict, depth: int) -> None:
        if depth > MAX_DEPTH:                           # 역읽기와 같은 한도. 넘으면 자기 출력을 다시 읽지 못한다
            raise ValueError(f"유닛 트리 깊이가 {MAX_DEPTH}를 넘음")
        self.cstr(VER_UNIT)
        self.fields(UNIT_A_FIELDS, node)
        self.object_tag(CLS_PIPE)
        self.cstr(VER_PIPE)
        self.fields(PIPE_FIELDS, node.get("Pipe") or {})
        self.fields(UNIT_B_FIELDS, node)
        if int(node.get("m_dUnitType", 0)) in ACCESSORY_UNIT_TYPES:
            accs = node.get("Accessories") or []
            if len(accs) >= 0xFFFF:
                raise ValueError(f"부속이 너무 많음 ({len(accs)}개). MFC 확장 개수 규칙은 지원하지 않음")
            self.out += struct.pack("<H", len(accs))
            for acc in accs:
                count = acc.get("m_iBasicCount", 0)
                if type(count) is not int or not 0 <= count <= 0x7FFFFFFF:
                    raise ValueError("부속 수량은 0 이상의 32비트 정수여야 합니다.")
                self.object_tag(CLS_ACC)
                self.cstr(VER_ACC)
                self.fields(ACCESSORY_FIELDS, acc)
        children = _child_items(node)
        self.out += struct.pack("<i", len(children))
        for _, child in children:
            self.unit(child, depth + 1)                 # 자식 유닛은 클래스 태그 없이 바로 쓴다


# ---------- .shd 역읽기 ----------

def read_shd(data: bytes) -> dict:
    """`.shd` 바이트 → 중간 트리. 형식이 어긋나거나 바이트가 남거나 모자라면 ShdFormatError.

    Child 키의 순번은 파일 안 순서다. `_`로 시작하는 키는 `.shdx`에 없는 칸의 값이다."""
    if not isinstance(data, (bytes, bytearray)):
        raise ShdFormatError("바이트 데이터가 아님")
    trimmed = bytes(data).removeprefix(b"\xef\xbb\xbf").lstrip()
    if trimmed[:1] in (b"{", b"["):
        raise ShdFormatError("JSON 내용이다 (.shdx나 중간 JSON을 .shd 이름으로 저장한 파일)")
    if data[:4] != FILE_MAGIC:
        raise ShdFormatError(f"첫 4바이트가 {FILE_MAGIC.hex(' ')}가 아님 ({data[:4].hex(' ')})")
    return _ShdReader(data).read()


class _ShdReader:
    def __init__(self, data: bytes) -> None:
        self.b = data
        self.pos = 0
        self.next_index = 1
        self.by_index: dict[int, str] = {}

    def read(self) -> dict:
        self.version(VER_MAIN)
        self.version(VER_PROJECT)
        tree: dict[str, Any] = {"ProjectInfo": self.fields(PROJECT_FIELDS)}
        count = self.take("<i")
        if count < 0:
            raise ShdFormatError(f"계통 수가 음수 ({count})")
        for i in range(count):
            self.version(VER_SYSTEM)
            wrapper_type = self.take("<i")
            if wrapper_type != MULTI_V:
                raise ShdFormatError(f"계통 {i}의 SystemType이 Multi V(0)가 아님 ({wrapper_type})")
            self.version(VER_SYSTEM_MV)
            sysd = self.fields(SYSTEM_FIELDS)
            if sysd["SystemType"] != wrapper_type:
                raise ShdFormatError(f"계통 {i}의 SystemType이 앞뒤로 다름 ({wrapper_type}, {sysd['SystemType']})")
            self.object_tag(CLS_UNIT)
            sysd["UnitObject"] = self.unit(0)
            tree[f"{i:03d}_{sysd['m_sSystemName']}"] = sysd
        if self.pos != len(self.b):
            raise ShdFormatError(f"끝에 {len(self.b) - self.pos}바이트가 남음 (위치 {self.pos})")
        return tree

    def need(self, n: int) -> bytes:
        if self.pos + n > len(self.b):
            raise ShdFormatError(f"파일이 잘림 (위치 {self.pos}에서 {n}바이트 필요, 남은 {len(self.b) - self.pos})")
        chunk = self.b[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def take(self, fmt: str) -> Any:
        return struct.unpack(fmt, self.need(struct.calcsize(fmt)))[0]

    def cstr(self) -> str:
        at = self.pos
        if self.need(3) != b"\xff\xfe\xff":
            raise ShdFormatError(f"위치 {at}에 유니코드 CString 표시(FF FE FF)가 없음")
        n = self.take("<B")
        if n == 0xFF:
            n = self.take("<H")
            if n >= 0xFFFE:
                raise ShdFormatError(f"위치 {at}의 문자열 길이가 지원 범위 밖 (MFC 확장 길이)")
        try:
            return self.need(2 * n).decode("utf-16-le")
        except UnicodeDecodeError as e:
            raise ShdFormatError(f"위치 {at}의 문자열이 UTF-16이 아님: {e}") from None

    def version(self, expected: str) -> None:
        at = self.pos
        got = self.cstr()
        if got != expected:
            raise ShdFormatError(f"위치 {at}의 객체 버전이 '{expected}'가 아님 ('{got}')")

    def fields(self, spec) -> dict:
        out: dict[str, Any] = {}
        for name, kind, _ in spec:
            if kind == "s":
                out[name] = self.cstr()
            elif kind == "f":
                out[name] = self.take("<f")
            elif kind == "i":
                out[name] = self.take("<i")
            else:
                out[name] = self.take("<B")
        return out

    def object_tag(self, expected: str, *alternatives: str) -> str:
        at = self.pos
        tag = self.take("<H")
        if tag == 0xFFFF:
            schema, n = self.take("<H"), self.take("<H")
            name = self.need(n).decode("ascii", "replace")
            if name not in (expected, *alternatives) or schema != 1:
                raise ShdFormatError(f"위치 {at}의 새 클래스가 {expected}(스키마 1)가 아님 ({name}, 스키마 {schema})")
            if name in self.by_index.values():
                raise ShdFormatError(f"위치 {at}에서 이미 나온 클래스 {name}를 새 클래스로 다시 씀")
            self.by_index[self.bump()] = name
        elif tag & 0x8000 and tag != 0xFFFF:
            name = self.by_index.get(tag & 0x7FFF)
            if name not in (expected, *alternatives):
                raise ShdFormatError(f"위치 {at}의 클래스 태그 {tag:#06x}가 {expected}가 아님 ({name})")
        else:
            raise ShdFormatError(f"위치 {at}의 클래스 태그 {tag:#06x}를 알 수 없음")
        self.bump()
        return name

    def bump(self) -> int:
        i = self.next_index
        self.next_index += 1
        return i

    def unit(self, depth: int) -> dict:
        if depth > MAX_DEPTH:
            raise ShdFormatError(f"유닛 트리 깊이가 {MAX_DEPTH}를 넘음")
        self.version(VER_UNIT)
        node = self.fields(UNIT_A_FIELDS)
        self.object_tag(CLS_PIPE)
        self.version(VER_PIPE)
        node["Pipe"] = self.fields(PIPE_FIELDS)
        if node["Pipe"]["_i16"] != 0:
            raise ShdFormatError(f"위치 {self.pos} 앞 배관의 상수 칸(부록 A.5)이 0이 아님 ({node['Pipe']['_i16']})")
        node.update(self.fields(UNIT_B_FIELDS))
        if node["m_dUnitType"] in ACCESSORY_UNIT_TYPES:
            accs = []
            n_acc = self.take("<H")
            if n_acc == 0xFFFF:
                raise ShdFormatError(f"위치 {self.pos - 2}의 부속 수가 지원 범위 밖 (MFC 확장 개수)")
            for _ in range(n_acc):
                cls = self.object_tag(CLS_ACC, LEGACY_ACC)
                if cls == CLS_ACC:
                    self.version(VER_ACC)
                acc = self.fields(ACCESSORY_FIELDS)
                # 구형 변환본 중에는 종류 칸에 모델명만 기록한 파일도 있다.
                if cls == LEGACY_ACC and not acc["m_strModelName"] and any(c.isalpha() for c in acc["m_strAccType"]):
                    acc["m_strModelName"], acc["m_strAccType"] = acc["m_strAccType"], ""
                accs.append(acc)
            node["Accessories"] = accs
        count = self.take("<i")
        if count < 0:
            raise ShdFormatError(f"자식 수가 음수 ({count})")
        children = {}
        for i in range(count):
            child = self.unit(depth + 1)
            children[f"{i}_{child['m_strUnitID']}"] = child
        node["Child"] = children
        if node["m_dUnitType"] != 0 and node["m_dChildCount"] != count:
            # 실외기만 예외다 (가이드 9장: 자식 1개에도 2로 나옴)
            raise ShdFormatError(f"{node['m_strUnitID'] or node['m_strUnitModelName']}의 m_dChildCount"
                                 f"({node['m_dChildCount']})가 실제 자식 수({count})와 다름")
        return node


# ---------- 역읽기 값 대조 (T13 워커 부분) ----------

def _verify_fields(spec, expected: dict, got: dict, path: str) -> None:
    """기대값은 writer와 같게 기본값과 형식을 적용하고 복원값은 키 실제 존재와 형식을 엄격하게 대조한다."""
    for name, kind, default in spec:
        if name not in got:
            raise ShdFormatError(f"{path}.{name}: 복원 트리에 필드가 없음")
        ev = expected.get(name, default)
        gv = got[name]
        if kind == "s":
            exp_val = str(ev)
            if not isinstance(gv, str) or gv != exp_val:
                raise ShdFormatError(f"{path}.{name}: 문자열 불일치 (기대 {exp_val!r}, 복원 {gv!r})")
        elif kind == "f":
            try:
                exp_val = struct.unpack("<f", struct.pack("<f", float(ev)))[0]
            except (TypeError, ValueError, OverflowError) as e:
                raise ShdFormatError(f"{path}.{name}: 기대 실수 변환 실패 ({e})") from None
            if not isinstance(gv, float) or not math.isfinite(gv) or not math.isfinite(exp_val) or gv != exp_val:
                raise ShdFormatError(f"{path}.{name}: 실수 불일치 (기대 {exp_val!r}, 복원 {gv!r})")
        else:
            try:
                exp_val = int(ev)
            except (TypeError, ValueError) as e:
                raise ShdFormatError(f"{path}.{name}: 기대 정수 변환 실패 ({e})") from None
            if isinstance(gv, bool) or not isinstance(gv, int) or gv != exp_val:
                raise ShdFormatError(f"{path}.{name}: 정수 불일치 (기대 {exp_val!r}, 복원 {gv!r})")


def _verify_unit(expected: dict, got: Any, path: str, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise ShdFormatError(f"{path}: 유닛 트리 깊이가 {MAX_DEPTH}를 넘음")
    if not isinstance(got, dict):
        raise ShdFormatError(f"{path}: 복원 유닛이 객체가 아님")
    _verify_fields(UNIT_A_FIELDS, expected, got, path)
    if "Pipe" not in got or not isinstance(got["Pipe"], dict):
        raise ShdFormatError(f"{path}.Pipe: 복원 배관이 없거나 객체가 아님")
    _verify_fields(PIPE_FIELDS, expected.get("Pipe") or {}, got["Pipe"], f"{path}.Pipe")
    _verify_fields(UNIT_B_FIELDS, expected, got, path)
    if int(expected.get("m_dUnitType", 0)) in ACCESSORY_UNIT_TYPES:
        if "Accessories" not in got or not isinstance(got["Accessories"], list):
            raise ShdFormatError(f"{path}.Accessories: 복원 부속 목록이 없거나 목록이 아님")
        exp_accs = expected.get("Accessories") or []
        got_accs = got["Accessories"]
        if len(exp_accs) != len(got_accs):
            raise ShdFormatError(f"{path}.Accessories: 부속 수 불일치 (기대 {len(exp_accs)}, 복원 {len(got_accs)})")
        for i, (ea, ga) in enumerate(zip(exp_accs, got_accs)):
            if not isinstance(ga, dict):
                raise ShdFormatError(f"{path}.Accessories[{i}]: 복원 부속이 객체가 아님")
            _verify_fields(ACCESSORY_FIELDS, ea, ga, f"{path}.Accessories[{i}]")
    # 원본 말단 ROOM은 Child 키를 생략할 수 있고 복원 트리에는 모든 유닛에 Child 객체가 있어야 한다
    if "Child" not in got or not isinstance(got["Child"], dict):
        raise ShdFormatError(f"{path}.Child: 복원 자식 맵이 없거나 객체가 아님")
    exp_children = _child_items(expected)
    try:
        got_children = _child_items(got)
    except ValueError as e:
        raise ShdFormatError(f"{path}.Child: {e}") from None
    if len(exp_children) != len(got_children):
        raise ShdFormatError(f"{path}.Child: 자식 수 불일치 (기대 {len(exp_children)}, 복원 {len(got_children)})")
    for (ek, ec), (gk, gc) in zip(exp_children, got_children):
        if gk != ek:
            raise ShdFormatError(f"{path}.Child: 자식 키 불일치 (기대 {ek!r}, 복원 {gk!r})")
        _verify_unit(ec, gc, f"{path}.Child[{gk}]", depth + 1)


def verify_tree(expected: dict, got: Any) -> None:
    """역읽기 트리(got)의 모든 저장 필드와 구조가 원본 중간 트리(expected)와 같은지 확인한다."""
    if not isinstance(got, dict):
        raise ShdFormatError("역읽기 결과가 객체가 아님")
    if "ProjectInfo" not in got or not isinstance(got["ProjectInfo"], dict):
        raise ShdFormatError("ProjectInfo가 없거나 객체가 아님")
    _verify_fields(PROJECT_FIELDS, expected.get("ProjectInfo") or {}, got["ProjectInfo"], "ProjectInfo")

    exp_systems = _system_items(expected)
    try:
        got_systems = _system_items(got)
    except ValueError as e:
        raise ShdFormatError(f"계통 키 오류: {e}") from None
    if len(exp_systems) != len(got_systems):
        raise ShdFormatError(f"계통 수 불일치 (기대 {len(exp_systems)}, 복원 {len(got_systems)})")
    for (ek, esys), (gk, gsys) in zip(exp_systems, got_systems):
        if gk != ek:
            raise ShdFormatError(f"계통 키 불일치 (기대 {ek!r}, 복원 {gk!r})")
        if not isinstance(gsys, dict):
            raise ShdFormatError(f"{gk}: 복원 계통이 객체가 아님")
        _verify_fields(SYSTEM_FIELDS, esys, gsys, gk)
        if "UnitObject" not in gsys or not isinstance(gsys["UnitObject"], dict):
            raise ShdFormatError(f"{gk}.UnitObject: 복원 실외기가 없거나 객체가 아님")
        _verify_unit(esys.get("UnitObject") or {}, gsys["UnitObject"], f"{gk}.UnitObject", 0)
