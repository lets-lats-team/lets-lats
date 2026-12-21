"""냉매 배관의 접속과 장비 근거로 계통 초안과 검토 항목을 만든다."""
from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from ezdxf import bbox
from ezdxf.math import Matrix44, Vec3

from . import cad
from . import cad_geometry as geo
from . import cad_mark_roles
from . import cad_connections
from . import cad_equipment
from . import cad_floor_view
from . import cad_pipe_notes
from . import cad_plan_links
from . import cad_sheets
from . import cad_system_marks
from . import cad_terminals
from . import cad_text

from .export.shd_archive import MAX_DEPTH
from .export.shd_tree import F32_MAX
from .roles.contract import LAYER_ROLES

log = logging.getLogger("worker")

INSUNITS_M = {1: 0.0254, 4: 0.001, 5: 0.01, 6: 1.0}     # $INSUNITS → m (인치, mm, cm, m)
INPUT_UNIT = {"MM": "4", "M": "6"}                       # A03 unit(DrawingUnit) → $INSUNITS
UNIT_TEXT = {1: "inch", 4: "mm", 5: "cm", 6: "m"}        # 근거 좌표의 단위 표기
UNIT_NAME = {4: "MM", 6: "M"}                            # 계약 DrawingUnit은 MM, M뿐이다. 인치, cm는 길이를 환산해 두고 단위와 길이 항목을 보류
PORT_MM = 1.0                  # 배관 끝점과 접속점이 이만큼 안이면 맞물린 것
TIE_MM = 0.01                  # 접속점 거리 차가 이보다 작으면 같은 거리로 본다
LEADER_TAG_MM = 500.0          # 관경 기호 블록과 인출선 끝
LEADER_PIPE_MM = 10.0          # 인출선 반대쪽 끝과 배관
TAG_PIPE_MM = 1500.0           # 인출선이 없을 때 기호와 배관
MARK_MM = 6000.0               # 장비와 장비 표기. 대상 도면 지붕층은 4~5 m 떨어져 있다
MARK_MARGIN = 1.3              # 가장 가까운 상대가 두 번째보다 이만큼 가까워야 짝짓는다
BEND_DEG = 30.0                # 이보다 작게 꺾이면 엘보로 세지 않는다
RISER_ELBOWS = 2               # 입상 묶음 하나: 아래로 꺾이는 곳과 다시 수평으로 꺾이는 곳 (D-074)
MAX_NEST = 8                   # 블록 중첩을 이 깊이까지 편다
LENGTH_TEXT = re.compile(r"^\d+\.\d+$")
SYMBOL = re.compile(r"^[A-Z]$")
DIAMETER = re.compile(r"^(?:ø|Ø|⌀|%%[cC])\s*(\d+(?:\.\d+)?)$")
NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
FORM_NAME = re.compile(r"[124][\s_-]*WAY", re.I)          # 모델이 아닌 실내기 형식 이름
# DVM CAD 장비 표기 블록 속성: 모델(용량 자리가 `.`), 용량 코드, 이름, 번호. 관경 기호 블록: 액관 기호, 가스관 기호
MARK_MODEL, MARK_CAP, MARK_NAME, MARK_NO = "MNAME", "CAP", "INAME", "NO"
TAG_LIQUID, TAG_GAS = "L", "G"
NODE_ROLES = ("UNIT_LABEL", "BRANCH_FITTING", "PIPE_TAG")


@dataclass
class Pipe:
    handle: str
    group: str
    points: list            # [(x, y, bulge)] 세계 좌표. 볼록 값은 길이와 엘보에 절댓값만 쓴다
    tags: list = field(default_factory=list)
    bad: bool = False       # 비균일 축척 블록 안 원호라 길이를 잴 수 없다
    diameters: set = field(default_factory=set)
    source: int | None = None
    layer: str = ""
    lats_mm: tuple | None = None    # LATS_PIPEINDEX의 (액관, 가스관) mm
    stroke: tuple | None = None
    duplicates: list = field(default_factory=list)


@dataclass
class Node:
    handle: str
    group: str
    layer: str
    role: str | None
    at: tuple
    xdata: dict
    attribs: dict
    ports: list = field(default_factory=list)

    bounds: tuple | None = None
    clues: set = field(default_factory=set)
    hint: str | None = None
    label_group: str = ""
    physical: bool = False
    fitting_ports: tuple = ()
    branch_models: tuple = ()
    form_indoor: bool = False       # 이름에 실내기 형식만 있음. 다른 종류 단서가 없고 접속점이 있거나 표기 글자 없는 형상일 때만 쓴다
    owner_invalid: bool = False
    owner_ambiguous: bool = False
    support: bool = False
    record_placement: tuple | None = None

    @property
    def kind(self) -> str:
        if self.hint:
            return self.hint
        if "PIT_ID" in self.xdata:
            return "PASS"
        if self.role == "BRANCH_FITTING":
            return "BRANCH"
        if self.role == "PIPE_TAG":
            return "TAG"
        marked = MARK_MODEL in self.attribs or MARK_NAME in self.attribs
        if not self.clues and self.form_indoor and (self.physical or (self.bounds and not marked)):
            return "INDOOR"
        if self.physical and not self.clues:
            return "UNIT"
        if self.clues:
            return next(iter(self.clues)) if len(self.clues) == 1 else "UNIT"
        return "MARK" if marked else "UNIT"

    @property
    def own_mark(self) -> bool:
        return self.kind in ("OUTDOOR", "INDOOR", "UNIT") and bool(self.attribs.get("model") or self.attribs.get(MARK_MODEL) or self.attribs.get(MARK_NAME))


VERLOC_KEY = ("LATS", "VERLOC")     # DVM 속성 이름(문자열)과 겹치지 않는 키


def _xdata(e) -> dict:
    vals = [v for code, v in e.get_xdata("DVM") if code != 1001] if e.has_xdata("DVM") else []
    aliases = {"objectId": "OBJECT_ID", "markHandle": "MARK_HANDLE", "objectidOD": "OWNER_ID"}
    data = {aliases.get(k, k): vals[i + 1] for i in range(0, len(vals) - 1, 2) for k in [str(vals[i])]}
    for key in ("OWNER_ID", "OBJECT_ID"):
        if key in data and str(data[key]).strip() in ("", "0", "-1"):
            del data[key]
    if e.xdata:
        for app, tags in e.xdata.data.items():
            if app in ("LATS_IDUEXDATA", "LATS_ODUTEMPERATURE"):
                data[app] = True
            elif app == "LATS_MODELDATA":
                # 조합 실외기는 문자열이 둘이다. 앞이 LATS가 고른 모델이고 뒤는 모듈 목록이다
                # 첫 문자열이 비어 있으면 모델을 정하지 않는다(뒤 문자열로 넘어가지 않는다)
                first = next((v for code, v in tags if code == 1000), "").strip()
                if first:
                    data["MODEL"] = first
            elif app == "LATS_VERLOC":
                # 1002 {, 1070 4, 1070 종류, 1040 바닥 위 설치 높이, 1040 실외기 기준 높이, 1040 0.0, 1002 }
                # 첫 1040을 설치 높이(m), 둘째 1040을 실외기 기준 높이(m)로 읽는다. 샘플 도면의 값에서 추정한 뜻이다
                # 실외기는 (설치 0, 높이 0)이고, 실내기와 분기관은 "높이 - 설치 높이"가 층마다 같다(층 기준)
                body = [(code, v) for code, v in tags if code != 1001]
                if ([c for c, _ in body] == [1002, 1070, 1070, 1040, 1040, 1040, 1002] and body[0][1] == "{" and body[-1][1] == "}"
                        and body[1][1] == 4 and all(math.isfinite(v) for c, v in body if c == 1040)):
                    data[VERLOC_KEY] = (body[2][1], float(body[4][1]), float(body[3][1]))
            elif app in ("LATS_RELATIONOBJECT", "LATS_PARENT"):
                handles = [v for code, v in tags if code == 1005]
                if handles and handles[0] and handles[0] != "0":
                    data[app] = str(handles[0]).upper()
    return data


def _pipe_index(e) -> tuple | None:
    """LATS_PIPEINDEX의 문자열 둘(액관, 가스관 mm). 형태가 다르거나 값이 이상하면 None"""
    if not e.has_xdata("LATS_PIPEINDEX"):
        return None
    try:
        mm = [float(v) for code, v in e.get_xdata("LATS_PIPEINDEX") if code == 1000]
    except ValueError:
        return None
    # 소수 둘째 자리에서 0이 되는 값은 출력기가 거부한다(shd_tree)
    # 출력기는 float32에 들어가지 않는 크기도 거부한다(shd_tree._number)
    return (tuple(mm) if len(mm) == 2 and all(math.isfinite(v) and round(v, 2) > 0 and v <= F32_MAX / 2 for v in mm)
            and mm[0] <= mm[1] else None)


def _xy(v) -> tuple:
    p = float(v[0]), float(v[1])
    if not all(map(math.isfinite, p)):
        raise ValueError("좌표 범위 밖")
    return p


def _dist_to_polyline(p, pts) -> float:
    return min((geo.project(p, a, b)[0] for a, b in zip(pts, pts[1:])), default=math.inf)


def length_units(points) -> float:
    """원호(볼록 값)를 반영한 길이(도면 단위). 원호 길이 = 현 × θ / (2 sin(θ/2)), θ = 4 atan|볼록|"""
    total = 0.0
    for (ax, ay, b), (bx, by, _) in zip(points, points[1:]):
        chord = math.dist((ax, ay), (bx, by))
        theta = 4 * math.atan(abs(b))
        total += chord * theta / (2 * math.sin(theta / 2)) if theta > 1e-9 else chord
    return total


def elbows(points) -> int:
    """원호 하나(휨 30도 이상)에 1, 직선 사이 꺾임(30도 이상) 하나에 1. 길이 0인 변은 건너뛴다"""
    count, prev = 0, None
    bend = BEND_DEG - 1e-6                      # 정확히 30도가 부동소수 오차로 29.999…가 된다
    for (ax, ay, b), (bx, by, _) in zip(points, points[1:]):
        if (ax, ay) == (bx, by):
            continue
        if abs(b) > 1e-9:
            count += math.degrees(4 * math.atan(abs(b))) >= bend
            prev = None
            continue
        angle = math.degrees(math.atan2(by - ay, bx - ax))
        if prev is not None and abs((angle - prev + 180) % 360 - 180) >= bend:
            count += 1
        prev = angle
    return count


def role_map(doc, roles: dict) -> dict:
    """레이어 이름(소문자, 깨진 인코딩 이름 포함) → 역할"""
    role = {name.casefold(): r for name, r in roles.items() if r in LAYER_ROLES}
    for layer in doc.layers:
        raw = layer.dxf.name.casefold()
        decoded = geo.display_name(layer.dxf.name).casefold()
        if raw not in role and decoded in role:
            role[raw] = role[decoded]
    return role


class _Reader:
    """모델 공간을 블록 안까지 세계 좌표로 편다. 변환은 INSERT 행렬을 곱해 쌓는다. 층 묶음(group)은 가장 바깥 INSERT 핸들이다"""

    def __init__(self, doc, roles: dict, frames=(), borders=(), *, protect_units=False, bounds_cache=None,
                 entity_roles=None, context_marks=None, deadline_check=None):
        self.doc = doc
        self.frames = frames
        self.borders = borders
        self.block_bounds = {}
        self.bounds_cache = bounds_cache
        self.deadline_check = deadline_check
        self.role = role_map(doc, roles)
        self.entity_roles = entity_roles or {}
        self.context_marks = context_marks or {}
        self.context_fittings = []
        self._same_dvm_units = set()
        self.unconfirmed_plan = False
        self.sheet_kinds = {}
        self.protect_units = protect_units
        self.pending_ports = []
        self.forms = defaultdict(set)
        self.plan_forms = defaultdict(set)
        self.capacities = defaultdict(set)
        self.pipes: list[Pipe] = []
        self.nodes: list[Node] = []
        self.leaders: list[tuple] = []          # (group, points)
        self.legend: list[tuple] = []           # (group, x, y, height, text)
        self.shapes = []
        self.y_shapes = []
        self.junctions = {}
        self.shafts = set()
        self.hp_units = {}
        self.ehp_symbols = None
        self.manual_points = ()
        self.manual_link_points = ()
        self.pipe_blocks = []
        self.pipe_text = []
        self.pipe_owners = {}
        self.pipe_ends = {}
        self.riser_floors: dict[str, tuple[int, int]] = {}      # 입상 구멍 핸들 → (위층, 아래층)
        self.floor_bounds: list[tuple[int, list]] = []          # LATS 층 경계 (층 번호, 닫힌 외곽 좌표)
        self.floor_names = defaultdict(set)
        self.pipe_orig: dict[int, tuple] = {}                   # 배관 순번(source) → 분할 전 (시작, 끝) 좌표
        self.floor_unusable = False                             # 믿을 수 없는 층 경계가 하나라도 있으면 층 판정 전체를 보류
        self._bound_seen: set[str] = set()
        self._multi = 0                                         # 여러 번 놓이는 MINSERT 블록 안 깊이
        self.bounds = {}
        self.skipped = 0
        self._useful: dict[str, bool] = {}
        self._has_bound: dict[str, bool] = {}
        self._visit(doc.modelspace(), Matrix44(), "", 0)

    def role_of(self, e) -> str | None:
        return self.entity_roles.get(e.dxf.handle, self.role.get(e.dxf.layer.casefold()))

    def _block_any(self, name: str, cache: dict, test) -> bool:
        """test를 만족하는 개체가 블록 안 어디든(중첩 포함) 있는지. 건축 배경 블록을 펴지 않으려고 이름별로 기억한다.
        깊이와 상관없는 값만 기억한다. 깊이 한도는 _visit이 따로 지킨다"""
        if name not in cache:
            seen, stack, found = set(), [name], False
            while stack and not found:
                if self.deadline_check:
                    self.deadline_check()
                block = self.doc.blocks.get(stack.pop())
                if block is None or block.name in seen:
                    continue
                seen.add(block.name)
                for e in block:
                    if test(e):
                        found = True
                        break
                    if e.dxftype() == "INSERT":
                        stack.append(e.dxf.name)
            cache[name] = found
        return cache[name]

    def _block_useful(self, name: str) -> bool:
        return self._block_any(name, self._useful, lambda e: self.role_of(e) in (
            "REFRIGERANT_PIPE", "LEGEND_TABLE", *NODE_ROLES) or (e.dxftype() == "INSERT" and (
                "PIT_ID" in _xdata(e) or self.protect_units and self._indoor_data(_xdata(e)))) or (
            e.has_xdata("LATS_RISERHOLE") or e.has_xdata("LATS_BOUNDARY")))

    @staticmethod
    def _indoor_data(data):
        return (data.get("OBJECT_TYPE") == "INDOOR" or "LATS_IDUEXDATA" in data and "OBJECT_TYPE" not in data) and not (
            data.keys() & {"INDOOR_HANDLE", "OUTDOOR_HANDLE", "LATS_PARENT", "LATS_ODUTEMPERATURE", "PIT_ID"})

    def _equipment_clue(self, e, matrix, layer):
        name = geo.display_name(e.dxf.name)
        form, hp = geo.indoor_form(name), cad._HP_BLOCK.search(name)
        if not (form or hp) or cad._excluded(name) or cad._excluded(layer) or not e.block():
            return
        key = e.dxf.name.casefold()
        if form:
            self.forms[layer].add(key)
        try:
            if not cad_sheets.includes(self.frames, self.borders, e, matrix, self.block_bounds, self.bounds_cache):
                return
        except ValueError:
            return
        if form:
            self.plan_forms[layer].add(key)
        if hp:
            self.capacities[layer].add(key)

    def _equipment_layers(self):
        for layer, hp in self.capacities.items():
            # 형식이 다른 시트에만 있으면 평면도 안에서 독립된 용량 블록 두 종류가 필요하다.
            forms = self.forms[layer] if len(hp) >= 2 else self.plan_forms[layer]
            if forms and len(forms | hp) >= 2:
                yield layer

    def _lost_boundary(self, e) -> bool:
        """읽지 못한 INSERT 안에 층 경계가 있으면 조용히 빠지지 않게 층 판정 전체를 보류한다"""
        return e.dxftype() == "INSERT" and self._block_any(e.dxf.name, self._has_bound, lambda b: b.has_xdata("LATS_BOUNDARY"))

    def _visit(self, entities, matrix, group, depth, inherited="0"):
        for e in entities:
            if self.deadline_check:
                self.deadline_check()
            try:
                self._entity(e, matrix, group, depth, inherited)
            except TimeoutError:
                raise
            except Exception:
                if self.frames:
                    raise
                self.skipped += 1
                try:
                    self.floor_unusable |= e.has_xdata("LATS_BOUNDARY") or self._lost_boundary(e)
                except Exception:                    # 경계 검사마저 못 하면 경계가 있을 수 있다고 본다
                    self.floor_unusable = True

    def _entity(self, e, matrix, group, depth, inherited):
        kind = e.dxftype()
        layer = inherited if e.dxf.layer == "0" else e.dxf.layer
        role = self.role.get(layer.casefold())
        if not group:
            role = self.entity_roles.get(e.dxf.handle, role)
        if self.frames and role in (*NODE_ROLES, "REFRIGERANT_PIPE"):
            shape = kind in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "SPLINE")
            node = kind == "INSERT" and role in NODE_ROLES
            if (shape or node) and not cad_sheets.includes(
                    self.frames, self.borders, e, matrix, self.block_bounds, self.bounds_cache):
                return
        if e.has_xdata("LATS_RISERHOLE"):
            ints = [v for code, v in e.get_xdata("LATS_RISERHOLE") if code == 1070]
            if len(ints) == 3 and ints[1] > ints[2] > 0:       # 지하층 번호 체계를 확인하기 전까지 0 이하는 쓰지 않는다
                h, v = e.dxf.handle.upper(), (ints[1], ints[2])
                self.riser_floors[h] = v if self.riser_floors.get(h, v) == v else None      # 같은 핸들에 다른 값이 오면 버린다
        if e.has_xdata("LATS_BOUNDARY"):
            ints = [v for code, v in e.get_xdata("LATS_BOUNDARY") if code == 1070]
            if ints[:1] == [1]:     # 첫 값 1이 층 경계다(층 바닥 삽입은 3)
                # 경계 하나라도 믿을 수 없으면 층 판정 전체를 보류
                ok = kind in ("LWPOLYLINE", "POLYLINE") and e.is_closed and len(ints) == 2 and ints[1] > 0 and not self._multi and e.dxf.handle not in self._bound_seen
                self._bound_seen.add(e.dxf.handle)
                points, bad = _polyline_points(e, matrix) if ok else ([], True)
                ok = ok and not bad and len(points) >= 4 and not any(p[2] for p in points[:-1])
                if ok:
                    x0, y0 = points[0][:2]      # 큰 좌표에서 자리소실이 나지 않게 첫 꼭짓점 기준으로 잰다
                    area = abs(sum((a[0] - x0) * (b[1] - y0) - (b[0] - x0) * (a[1] - y0) for a, b in zip(points, points[1:]))) / 2
                    span = max(max(p[k] for p in points) - min(p[k] for p in points) for k in (0, 1))
                    ok = area > 1e-9 * span ** 2
                if ok:
                    self.floor_bounds.append((ints[1], [p[:2] for p in points]))
                    self.floor_names[ints[1]].update(v.strip() for code, v in e.get_xdata("LATS_BOUNDARY")
                                                     if code == 1000 and v.strip())
                else:
                    self.floor_unusable = True
        if kind == "INSERT":
            if not group and self.entity_roles.get(e.dxf.handle) == "BRANCH_FITTING":
                self.context_fittings.append(e)
                return
            xdata = _xdata(e)
            if self.protect_units and role in (None, "UNKNOWN") and not self._multi and e.mcount == 1:
                if self.frames and not group:
                    self._equipment_clue(e, matrix, layer.casefold())
                if (self._indoor_data(xdata)
                        and "OUTDOOR" not in geo.unit_kinds(layer + " " + e.dxf.name)):
                    self.pending_ports.extend((group, p) for p in self._points(e, matrix)
                                              if not self.frames or cad_sheets.contains(self.frames, *p))
            descended = False
            if role in NODE_ROLES or "PIT_ID" in xdata:
                if "LATS_PARENT" not in xdata:
                    self._node(e, matrix, layer, role, xdata, group)
            elif depth < MAX_NEST and (role == "REFRIGERANT_PIPE" or self._block_useful(e.dxf.name)):
                block = self.doc.blocks.get(e.dxf.name)
                if block is not None:
                    start = len(self.pipes)
                    first_text = len(self.pipe_text)
                    transform = e.matrix44() @ matrix
                    many = e.dxf.row_count > 1 or e.dxf.column_count > 1
                    descended = True
                    self._multi += many
                    try:
                        self._visit(block, transform, group or e.dxf.handle, depth + 1, layer)
                    finally:
                        self._multi -= many
                    if role == "REFRIGERANT_PIPE" and len(self.pipes) - start >= 3:
                        self.pipe_blocks.append((e.dxf.handle, group, layer, start, len(self.pipes),
                                                 (block.block_record_handle, layer), transform, len(self.pipe_text) > first_text))
            if not descended:
                self.floor_unusable |= self._lost_boundary(e)
        elif (self.frames and role == "BRANCH_FITTING" and kind in ("POLYLINE", "LWPOLYLINE")
              and e.is_closed and not self._multi):
            points, bad = _polyline_points(e, matrix)
            if not bad and not any(p[2] for p in points):
                self.y_shapes.append((e.dxf.handle, group, layer, points))
        elif role == "UNIT_LABEL" and kind in ("LINE", "POLYLINE", "LWPOLYLINE", "ARC", "CIRCLE"):
            self.shapes.append((e, matrix, group, layer))
        elif role in ("REFRIGERANT_PIPE", "PIPE_TAG") and kind in ("LINE", "ARC", "LWPOLYLINE", "POLYLINE", "SPLINE"):
            points, bad = _polyline_points(e, matrix)
            if len(points) >= 2 and any(a[:2] != b[:2] for a, b in zip(points, points[1:])):
                if role == "REFRIGERANT_PIPE":
                    pipe = Pipe(e.dxf.handle, group, points, bad=bad, layer=layer)
                    if kind == "LINE" and not e.xdata and not e.has_extension_dict and not e.dxf.thickness:
                        a, b = sorted(matrix.transform_vertices([e.dxf.start, e.dxf.end]))
                        dx, dy = b.x-a.x, b.y-a.y
                        length = math.hypot(dx, dy)
                        if length and a.z == b.z:
                            nx, ny = -dy/length, dx/length
                            pipe.stroke = (e.dxf.owner, group, layer, e.dxf.color, e.dxf.linetype, e.dxf.lineweight,
                                           e.dxf.get("true_color"), e.dxf.ltscale, a.z, nx, ny, nx*a.x + ny*a.y)
                    pipe.lats_mm = _pipe_index(e)
                    if e.has_xdata("LATS_NODELINK"):
                        ends = tuple(str(h).upper() for code, h in e.get_xdata("LATS_NODELINK") if code == 1005)
                        self.pipe_ends[pipe.handle] = ends if len(ends) == 2 else ("?", "?")
                    if e.has_xdata("LATS_LINKER"):
                        self.pipe_owners[pipe.handle] = {str(h).upper() for code, h in e.get_xdata("LATS_LINKER")
                                                        if code == 1005 and h and h != "0"}
                    self.pipes.append(pipe)
                else:
                    self.leaders.append((group, points))
        elif role == "REFRIGERANT_PIPE" and kind in ("TEXT", "MTEXT"):
            anchor = e.ocs().to_wcs(e.get_placement()[1]) if kind == "TEXT" else e.dxf.insert
            if self.frames and not cad_sheets.contains(self.frames, *_xy(matrix.transform(anchor))):
                return
            height = e.dxf.height if kind == "TEXT" else e.dxf.char_height
            self.pipe_text.append((group, layer, _xy(matrix.transform(anchor)), matrix.transform_direction((0, height, 0)).magnitude))
        elif kind == "TEXT" and role == "LEGEND_TABLE":
            at = matrix.transform(e.ocs().to_wcs(e.get_placement()[1]))
            height = matrix.transform_direction(Vec3(0, float(e.dxf.height), 0)).magnitude
            self.legend.append((group, *_xy(at), height, e.dxf.text.strip()))

    def add_junction(self, handle, group, layer, point, side, common):
        self.junctions[len(self.nodes)] = common
        self.nodes.append(Node(handle, group, layer, "BRANCH_FITTING", point, {}, {}, ports=[point, side]))

    def _node(self, insert, matrix, layer, role, xdata, group):
        attribs = {a.dxf.tag.upper(): a.dxf.text.strip() for a in insert.attribs}
        at = _xy(matrix.transform(insert.ocs().to_wcs(insert.dxf.insert)))
        node = Node(insert.dxf.handle, group, geo.display_name(layer), role, at, xdata, attribs)
        if role == "UNIT_LABEL" and ("OWNER_ID" in xdata or "LATS_IDUEXDATA" in xdata or xdata.get("OBJECT_TYPE") == "INDOOR"):
            transform = insert.matrix44() @ matrix
            node.record_placement = (layer, insert.dxf.name, tuple(transform), _raw_xdata_key(insert),
                                     tuple(sorted(attribs.items())))
        if (self.frames and role == "UNIT_LABEL" and "OBJECT_ID" in xdata and "OWNER_ID" in xdata
                and "OUTDOOR_HANDLE" not in xdata and "INDOOR_HANDLE" not in xdata):
            transform = insert.matrix44() @ matrix
            key = (group, layer, insert.dxf.name, tuple(round(value, 6) for value in transform),
                   tuple(sorted((str(k), repr(v)) for k, v in xdata.items())), tuple(sorted(attribs.items())))
            if key in self._same_dvm_units:
                return
            self._same_dvm_units.add(key)
        node.label_group = group or node.handle
        if self.frames and role == "UNIT_LABEL" and not xdata and geo.equipment_support(insert.dxf.name):
            node.support = True
            node.hint = "UNIT"
        if role == "BRANCH_FITTING":
            node.branch_models = tuple(a.dxf.text.strip() for a in insert.attribs
                                       if a.dxf.tag.upper() in (MARK_MODEL, "MODEL", "MODEL_NAME"))
        if role == "UNIT_LABEL":
            node.clues = geo.unit_kinds(layer) | geo.unit_kinds(insert.dxf.name)
            if not group and (mark := self.context_marks.get(node.handle)):
                node.clues.add(mark.kind)
            node.clues |= geo.unit_kinds(str(xdata.get("OBJECT_TYPE", "")))
            if "OWNER_ID" in xdata or "LATS_IDUEXDATA" in xdata:
                node.clues.add("INDOOR")
            if "LATS_ODUTEMPERATURE" in xdata:
                node.clues.add("OUTDOOR")
            # 표기 이름이 1WAY 같은 형식 글자면 LATS에 저장된 모델이 먼저다
            lats_model = str(xdata.get("MODEL", "")).strip()       # 확장 데이터 값은 숫자로 올 수도 있다
            if "MODEL" in xdata and (MARK_MODEL not in attribs
                                     or not _model(attribs) and _model({MARK_MODEL: lats_model})):
                attribs[MARK_MODEL] = lats_model
        explicit_mark = any(k in xdata for k in ("OUTDOOR_HANDLE", "INDOOR_HANDLE"))
        node.form_indoor = role == "UNIT_LABEL" and not explicit_mark and geo.indoor_form(layer, insert.dxf.name)
        if explicit_mark and node.attribs and "OBJECT_TYPE" not in xdata:
            node.clues.clear()
        if node.kind != "TAG" and not explicit_mark:
            depth = MAX_NEST if self.frames and node.kind == "OUTDOOR" and not xdata else 2
            points = self._points(insert, matrix, depth)
            if points:
                node.physical = True
            node.ports = [at, *points]
            if role == "BRANCH_FITTING":
                block = self.doc.blocks.get(insert.dxf.name)
                if block is not None:
                    node.fitting_ports = cad_terminals.fitting_ports(block, insert.matrix44() @ matrix)
            if len(node.ports) == 1 and role in ("UNIT_LABEL", "BRANCH_FITTING"):
                name = insert.dxf.name
                block = self.doc.blocks.get(name)
                if block is not None:
                    if name not in self.bounds:
                        extent = bbox.extents((v for v in block if v.dxftype() not in
                                               ("ATTDEF", "TEXT", "MTEXT", "ATTRIB")), fast=True)
                        self.bounds[name] = extent.rect_vertices() if extent.has_data else ()
                    if corners := self.bounds[name]:
                        node.bounds = geo.box([_xy(p) for p in (insert.matrix44() @ matrix).transform_vertices(corners)])
                        if geo.box_distance(at, node.bounds) > 0.01:
                            a, b, c, d = node.bounds
                            node.at = ((a + c) / 2, (b + d) / 2)
                            node.ports = [node.at]
            if node.kind == "MARK":
                node.ports = []
            if node.support:
                node.ports = []
            node.ports.extend(node.fitting_ports)
            if not group and (mark := self.context_marks.get(node.handle)) and mark.ports:
                node.ports.extend(mark.ports)
                node.physical = True
        if self.frames:
            cad_plan_links.classify(self, node, insert, insert.matrix44() @ matrix)
        self.nodes.append(node)

    def _points(self, insert, matrix: Matrix44, depth=2) -> list:
        """장비 블록 안 POINT를 지정된 깊이까지 실제 배치 좌표로 읽는다."""
        found, stack = [], [(insert, matrix)]
        for _ in range(depth):
            nested = []
            for ins, outer in stack:
                block = self.doc.blocks.get(ins.dxf.name)
                if block is None:
                    continue
                m = ins.matrix44() @ outer
                for v in block:
                    if v.dxftype() == "POINT":
                        found.append(_xy(m.transform(v.dxf.location)))
                    elif v.dxftype() == "INSERT":
                        nested.append((v, m))
            stack = nested
        return found


_polyline_points = geo.polyline_points


class _Grid:
    """거리 tol 안의 점 찾기. 칸 크기 tol이라 이웃 9칸만 본다"""

    def __init__(self, tol: float):
        self.tol, self.cells = tol, defaultdict(list)

    def _cell(self, p):
        return int(math.floor(p[0] / self.tol)), int(math.floor(p[1] / self.tol))

    def add(self, p, value) -> None:
        self.cells[self._cell(p)].append((p, value))

    def near(self, p) -> list:
        cx, cy = self._cell(p)
        return [(math.dist(p, q), v) for i in (-1, 0, 1) for j in (-1, 0, 1)
                for q, v in self.cells.get((cx + i, cy + j), ()) if math.dist(p, q) <= self.tol]


def _legend(rows: list) -> dict:
    """표(층 묶음)마다, 같은 행(y 차이가 글자 높이 절반 안)에서 영문 대문자 한 글자 바로 오른쪽의 `ø숫자`.
    → 기호 → (mm 또는 None(값 충돌), 설명). 설명은 관경 칸 바로 위 머리글(예: 냉매 관경). 표마다 다르면 None
    shortcut: 회전한 기호표는 행을 못 묶는다(D-075, 시연 뒤)"""
    found: dict[str, set] = defaultdict(set)
    heads: dict[str, set] = defaultdict(set)
    by_group = defaultdict(list)
    for r in rows:
        by_group[r[0]].append(r[1:])
    for table in by_group.values():
        lines: list[list] = []
        for r in sorted(table, key=lambda r: (-r[1], r[0])):
            if lines and abs(lines[-1][0][1] - r[1]) <= max(r[2], lines[-1][0][2]) / 2:
                lines[-1].append(r)
            else:
                lines.append([r])
        for line in lines:
            line.sort(key=lambda r: r[0])
            for left, right in zip(line, line[1:]):
                m = DIAMETER.match(right[3])
                if SYMBOL.match(left[3]) and m and round(float(m.group(1)), 2) > 0:     # 출력기 관경 조건과 같다
                    found[left[3]].add(float(m.group(1)))
                    above = [r for r in table if r[1] > right[1] and abs(r[0] - right[0]) <= right[2]
                             and not (DIAMETER.match(r[3]) or SYMBOL.match(r[3]) or NUMBER.match(r[3]))]
                    heads[left[3]].add(min(above, key=lambda r: r[1])[3] if above else None)
    return {s: (next(iter(v)) if len(v) == 1 else None, next(iter(heads[s])) if len(heads[s]) == 1 else None)
            for s, v in sorted(found.items())}


def _model(attribs: dict) -> str | None:
    """DVM 표기: `AM.BN4DBH1` + 용량 `072` = `AM072BN4DBH1`(장비일람표와 같음)"""
    if attribs.get("model"):
        return attribs["model"]
    name, cap = attribs.get(MARK_MODEL, ""), attribs.get(MARK_CAP, "")
    if name.count(".") == 1 and cap.isdigit():
        return name.replace(".", cap)
    return name if "." not in name and _model_like(name) else None


def _model_like(name: str) -> bool:
    """숫자가 없거나 1WAY 같은 형식 이름만이면 모델이 아니다 (LATS 실외기, 실내기 모델은 모두 숫자를 품는다)"""
    return bool(name) and any(c.isdigit() for c in name) and not FORM_NAME.fullmatch(name.strip())


def _mark_key(text: str) -> str:
    return re.sub(r"[\s\-_]", "", text).casefold()


def _model_key(text: str) -> str:
    # 모델은 밑줄, 하이픈도 글자로 본다 (기호 정규화와 다르다)
    return re.sub(r"\s", "", text).upper()


def _schedule_marks(rows: list) -> dict:
    """장비일람표 기호 → {종류: 모델}. 기호의 모든 행이 같은 종류, 같은 모델이고 모델이 있을 때만 싣는다"""
    grouped = defaultdict(list)
    for row in rows:
        if row.mark and _mark_key(row.mark):
            grouped[_mark_key(row.mark)].append(row)
    model_kinds = defaultdict(set)                 # 같은 모델이 다른 종류 행에도 있으면 종류 단서가 둘이 된다
    for row in rows:
        if row.model:
            model_kinds[_model_key(row.model)].add(row.kind)
    table = {"OUTDOOR": {}, "INDOOR": {}}
    for key, group in grouped.items():
        kinds = {row.kind for row in group}
        models = {_model_key(row.model or "") for row in group}
        if (len(kinds) == 1 and kinds <= {"OUTDOOR_UNIT", "INDOOR_UNIT"} and len(models) == 1 and "" not in models
                and _model_like(group[0].model.strip()) and model_kinds[next(iter(models))] == kinds):
            table[next(iter(kinds)).removesuffix("_UNIT")][key] = group[0].model.strip()
    return table


def _resolve_mark_models(marks: dict, nodes: list, rows: list) -> None:
    """도면 표기에 모델이 없으면 CAP+MNAME, CAP이 없을 때만 MNAME과 INAME 순으로 일람표 기호를 찾아 `model`을 채운다.
    CAP이 있는데 결합 기호가 없으면 태그로 넘어가지 않는다 (용량이 다른 모델이 붙는다)"""
    table = _schedule_marks(rows)
    for i, mark in list(marks.items()):
        if mark.get("model") or _model(mark):
            continue
        cap, name = mark.get(MARK_CAP, ""), mark.get(MARK_MODEL, "")
        # 이름이 "-"처럼 구분자뿐이면 용량만으로 찾는 셈이라 쓰지 않는다
        keys = [_mark_key(k) for k in ([cap + name if _mark_key(name) else ""] if cap else [name, mark.get(MARK_NAME, "")])
                if _mark_key(k)]
        kinds = {nodes[i].hint} if nodes[i].hint else nodes[i].clues & {"OUTDOOR", "INDOOR"}
        if len(kinds) > 1:
            continue
        for key in keys:
            found = [table[k][key] for k in (kinds or table) if key in table[k]]      # 기호는 한 종류 표에만 들어간다
            if found:
                marks[i] = {**mark, "model": found[0]}
                break


class _Graph:
    def __init__(self, reader: _Reader, scale_mm: float):
        self.r = reader
        self.inferred = set()
        self.kind: dict = {}             # 꼭짓점 → OUTDOOR, INDOOR, UNIT, BRANCH, PASS, JOIN, OPEN
        self.at: dict = {}
        self.edges: list = []            # (u, v, ("pipe", i) | ("riser", 층 수))
        self.directed_risers: set[int] = set()   # 수동 배관 잇기 간선 인덱스(u -> v가 +delta)
        self.recorded_pair_risers: set[int] = set()
        self.recorded_riser_ends: set = set()
        self.suggestions = {}
        self.confirmations = []
        self.applied_links = defaultdict(list)
        self.blocked_riser_candidates = set()
        self.riser_pending_parts = []
        self.manual_link_targets = {}
        self.note_terminal_kinds = {}
        self.floor_levels = {}
        self.riser_waypoints = {}
        self.display_regions = []
        self.diagram_frames = []
        self.unmeasured = set()
        self.name_links = {}
        self.excluded_name_links = {}
        self.system_names = {}
        self.name_reasons = {}
        self.end_aliases = defaultdict(list)
        self.unit_memberships = {}
        self.diagram_members = {}
        self.source_connection_facts = defaultdict(list)
        self.adj: dict = defaultdict(list)
        tol, self.tie = PORT_MM / scale_mm, TIE_MM / scale_mm
        self.port_tol = tol
        removed, blocks = cad_terminals.block_fittings(reader.pipes, reader.pipe_blocks, scale_mm)
        for h, group, layer, center, ports in blocks:
            reader.nodes.append(Node(h, group, layer, "BRANCH_FITTING", center, {}, {}, ports=ports))
        reader.pipes = [p for i, p in enumerate(reader.pipes) if i not in removed]
        reader.pipes = cad_terminals.without_callouts(reader.pipes, reader.pipe_text, scale_mm)
        contextual = [Pipe(e.dxf.handle, "", points, layer=e.dxf.layer) for e in reader.context_fittings
                      if (points := cad_terminals.inserted_outline(e, scale_mm))]
        reader.pipes, fittings = cad_terminals.fittings(reader.pipes+contextual, scale_mm)
        context_handles = {pipe.handle for pipe in contextual}
        reader.pipes = [pipe for pipe in reader.pipes if pipe.handle not in context_handles]
        for pipe, center, points, hint in fittings:
            reader.nodes.append(Node(pipe.handle, pipe.group, "", "BRANCH_FITTING", center, {}, {}, ports=points, hint=hint))
        ports = _Grid(tol)
        for i, n in enumerate(reader.nodes):
            for k, p in enumerate(n.ports):
                ports.add(p, (i, k > 0))
        for i, pipe in enumerate(reader.pipes):
            pipe.source = i
            reader.pipe_orig[i] = pipe.points[0][:2], pipe.points[-1][:2]
        cad_terminals.split_tees(reader, scale_mm, ports)
        reader.pipes = cad_terminals.unique_strokes(reader.pipes)
        loose = _Grid(tol)
        ends = []
        for pi, pipe in enumerate(reader.pipes):
            for p in (pipe.points[0][:2], pipe.points[-1][:2]):
                v = self._port(ports.near(p), pipe.group, pi, p)
                ends.append((pi, p, v))
                if v is None:
                    loose.add(p, len(ends) - 1)
        join_of = self._joins(ends, loose, tol)
        self.ambiguous_contacts = set()
        pending, single = self._bodies(ends, join_of, loose, scale_mm)
        self.module_feeds = {}
        self.module_ports = {}
        self.module_outlets = {}
        for k in range(0, len(ends), 2):
            a, b = ends[k][2] or join_of[k], ends[k + 1][2] or join_of[k + 1]
            self._edge(a, b, ("pipe", ends[k][0]))
            for v, p in ((a, ends[k][1]), (b, ends[k + 1][1])):
                if v[0] != "n":
                    self.at[v] = p
        for v in pending:
            self.kind[v] = "PENDING_UNIT"
        for i, n in enumerate(reader.nodes):
            if n.kind == "OUTDOOR" or (n.kind == "INDOOR" and (n.xdata or n.own_mark or n.handle in reader.context_marks)):
                self._vertex(("n", i))      # 배관이 없는 실외기(레이어명 판별 포함)와 실내기를 계통(보류)과 고립 수에 남긴다
        self.parallel = {}
        self.paired_lengths = {}
        self._parallel_runs(scale_mm)
        for v in self.kind:
            if self.kind[v] == "JOIN" and len(self.adj[v]) >= 3:
                self.kind[v] = "BRANCH"
        first_riser = len(self.edges)
        self._risers()
        self.auto_risers = set(range(first_riser, len(self.edges)))
        self.plan_risers = {}
        # 다른 크기의 단독 외곽은 원래 표시되지 않던 짧은 경로에서만 보호한다.
        for v in single:
            tips = cad_connections.short_path(self, *self.component(v))
            if len(single.intersection(tips)) == 1 and all(self.kind[t] == "OPEN" for t in tips):
                self.kind[v] = "PENDING_UNIT"

    def outdoor_assemblies(self, tol):
        """실외기 두 접속부의 개별 관을 보존하고 합류구 출구를 공통 구간의 시작으로 삼는다."""
        for i, n in enumerate(self.r.nodes):
            joint = ("n", i)
            if not n.fitting_ports or len(self.adj.get(joint, ())) != 3:
                continue
            contacts = {}
            for e in self.adj[joint]:
                a, b, (kind, k) = self.edges[e]
                if kind != "pipe" or a == b:
                    break
                p = self.r.pipes[k].points[0 if a == joint else -1][:2]
                hits = [j for j, q in enumerate(n.fitting_ports) if math.dist(p, q) <= tol]
                if len(hits) != 1:
                    break
                contacts[hits[0]] = e
            if len(contacts) != 3:
                continue
            first, second, outlet = (contacts[j] for j in range(3))
            root = self.other(first, joint)
            if self.kind[root] != "OUTDOOR" or self.other(second, joint) != root or len(self.adj[root]) != 2:
                continue
            unit = self.r.nodes[root[1]]
            at_unit, owners = [], {_owner(n), _owner(unit)} - {None}
            for e in (first, second, outlet):
                a, b, (_, k) = self.edges[e]
                pipe = self.r.pipes[k]
                refs = self.r.pipe_ends.get(pipe.handle, ())
                end = 0 if a == joint else 1
                if pipe.bad or (refs and refs[end] not in ("0", n.handle)):
                    break
                if e != outlet:
                    if refs and refs[1-end] not in ("0", unit.handle):
                        break
                    at_unit.append(pipe.points[-1 if end == 0 else 0][:2])
                owners.update(self.r.pipe_owners.get(pipe.handle, ()))
            else:
                if len(owners) > 1 or math.dist(*at_unit) <= tol:
                    continue
                a, b, what = self.edges[outlet]
                self.module_feeds[what[1]] = (n.handle, (self.edges[first][2][1], self.edges[second][2][1]))
                self.module_ports[root] = n.fitting_ports
                self.adj[joint].clear()
                self.adj[root][:] = [outlet]
                self.edges[outlet] = (root if a == joint else a, root if b == joint else b, what)

    def _bodies(self, ends, joins, loose, unit):
        r = self.r
        free = [(k, r.pipes[i].group, p) for k, (i, p, v) in enumerate(ends)
                if v is None and joins[k][0] == "open" and len(loose.near(p)) == 1]
        index = geo.BoxIndex(2000 / unit)
        for i, n in enumerate(r.nodes):
            # 표기는 장비가 아니고 접속점을 아는 합류구는 외곽 상자에 닿은 배관을 받지 않는다
            if n.bounds and n.kind != "MARK" and not n.support and not n.fitting_ports and not (r.frames and n.kind == "PASS"):
                index.add(n.bounds, i)
        shapes = cad_terminals.outlines(r.shapes, [(group, p) for _, group, p in free], unit)
        start = len(r.nodes)
        for j, shape in enumerate(shapes):
            index.add(shape[3], start + j)
        attached = {}
        for k, group, p in free:
            candidates = []
            nearby = index.near(p, 100 / unit)
            # 실외기와 닿지 않은 끝을 주변 장비 윤곽으로 되살리지 않는다.
            near_hp = not nearby.isdisjoint(r.hp_units)
            for i in nearby:
                if i < start:
                    n = r.nodes[i]
                    g, bounds = n.group, n.bounds
                    radius = PORT_MM / unit
                    dist = geo.box_distance(p, bounds)
                    if i in r.hp_units and not cad_plan_links.exterior(r, i, p, radius):
                        continue
                else:
                    if near_hp:
                        continue
                    g, _, _, bounds, paths, closed = shapes[i - start]
                    radius = 100 / unit
                    dist = geo.outline_distance(p, paths, closed)
                if (g == group or not g or not group) and dist <= radius:
                    candidates.append((g != group, dist, i))
            if not candidates:
                continue
            cross = min(c[0] for c in candidates)
            i = geo.nearest([(d, i) for c, d, i in candidates if c == cross], tie=self.tie)
            if i is None:
                continue
            if i >= start and i not in attached:
                g, layer, h, bounds = shapes[i - start][:4]
                a, b, c, d = bounds
                n = Node(h, g, geo.display_name(layer), "UNIT_LABEL", ((a + c) / 2, (b + d) / 2), {}, {}, bounds=bounds,
                         clues=geo.unit_kinds(layer), label_group=g, form_indoor=geo.indoor_form(layer))
                if mark := r.context_marks.get(h):
                    n.clues.add(mark.kind)
                attached[i] = len(r.nodes)
                r.nodes.append(n)
            ni = attached.get(i, i)
            r.nodes[ni].physical = True
            joins[k] = ("n", ni)

        layers = set(r._equipment_layers())
        if not (layers or r.pending_ports):
            return set(), set()
        free = [(k, group, p) for k, group, p in free if joins[k][0] == "open"]
        contacts = defaultdict(list)
        ports = _Grid(self.port_tol)
        for group, p in r.pending_ports:
            ports.add(p, group)
        for k, group, p in free:
            for _, other in ports.near(p):
                if not group or not other or group == other:
                    contacts[k].append(None)
        if layers:
            matrix = Matrix44()
            shapes = [(e, matrix, "", e.dxf.layer.casefold()) for e in r.doc.modelspace()
                      if e.dxftype() in ("LINE", "POLYLINE", "LWPOLYLINE", "ARC", "CIRCLE")
                      and e.dxf.layer.casefold() in layers]
            ambiguous = cad_terminals.pending_contacts(shapes, free, contacts, r.frames, unit)
            self.ambiguous_contacts.update(joins[k] for k in ambiguous)
        self.ambiguous_contacts.update(joins[k] for k, hits in contacts.items() if len(hits) > 1)
        unique = {joins[k]: hits[0] for k, hits in contacts.items() if len(hits) == 1}
        sizes = Counter(unique.values())
        repeated = {size[0] for size, n in sizes.items() if size and n >= 2}
        pending = {v for v, size in unique.items() if size is None or sizes[size] >= 2}
        single = {v for v, size in unique.items() if size and sizes[size] == 1 and size[0] in repeated}
        return pending, single

    def _parallel_runs(self, unit):
        """같은 장비에서 갈라진 두 관은 모든 가지의 경로가 대응할 때만 한 계통으로 묶는다."""
        junctions = _Grid(150 / unit)
        for v in self.kind:
            if self.kind[v] == "JOIN" and len(self.adj[v]) == 3:
                junctions.add(self.at[v], v)
        aliases = {}
        for v in self.kind:
            if self.kind[v] != "JOIN" or len(self.adj[v]) != 3:
                continue
            group = self.r.pipes[self.edges[self.adj[v][0]][2][1]].group
            options = [u for _, u in junctions.near(self.at[v]) if u != v and
                       self.r.pipes[self.edges[self.adj[u][0]][2][1]].group == group]
            if len(options) == 1:
                aliases[v] = options[0]
        paired = {v: min(v, u) for v, u in aliases.items() if aliases.get(u) == v}
        stops = {v for v in self.kind if v[0] == "n" or v in paired}
        paths = defaultdict(list)
        visited = set()
        for v in sorted(stops):
            for first in self.adj[v]:
                if first in visited:
                    continue
                path, at, e = [], v, first
                while e not in visited:
                    visited.add(e)
                    path.append(e)
                    at = self.other(e, at)
                    if self.kind[at] != "JOIN" or len(self.adj[at]) != 2:
                        break
                    e = next(other for other in self.adj[at] if other != e)
                if at in stops:
                    a, b = paired.get(v, v), paired.get(at, at)
                    if a != b:
                        key = tuple(sorted((a, b)))
                        paths[key].append((v, at, path) if a < b else (at, v, path[::-1]))
        matches, adjacent = {}, defaultdict(set)
        for key, runs in paths.items():
            if len(runs) != 2:
                continue
            bodies = [self.r.nodes[v[1]] for v in key if v[0] == "n"]
            if any(n.fitting_ports for n in bodies) and any(n.role == "UNIT_LABEL" for n in bodies):
                # 합류구와 장비 사이의 개별 관은 장비 종류가 정해진 뒤 검사한다.
                continue
            (u, v, a), (x, y, b) = runs
            if ((u in paired and aliases[u] != x) or (v in paired and aliases[v] != y)):
                continue
            pa, pb = [[self.r.pipes[self.edges[e][2][1]].points for e in path] for path in (a, b)]
            lengths = [sum(length_units(p) for p in parts) for parts in (pa, pb)]
            if min(lengths) <= 0 or max(lengths) > min(lengths) * 1.05:
                continue

            def distances(first, second):
                return [min(_dist_to_polyline(p, q) for q in second) for pts in first for p in geo.samples(pts)]

            gaps = distances(pa, pb) + distances(pb, pa)
            if not self.tie < max(gaps) <= 150 / unit:
                continue
            matches[key] = a, b
            for q in key:
                if q in paired or (self.kind[q] == "BRANCH" and not self.r.nodes[q[1]].fitting_ports):
                    adjacent[q].add(key)
        seen = set()
        for key in matches:
            if key in seen:
                continue
            component, todo = {key}, [key]
            while todo:
                for v in todo.pop():
                    for k in adjacent.get(v, ()):
                        if k not in component:
                            component.add(k)
                            todo.append(k)
            seen.update(component)
            verts = {v for k in component for v in k}
            if all(v in paired for v in verts) or any(len(adjacent[v]) != 3 for v in verts if v in paired):
                continue
            # 분기관에 짝 없는 관이 남으면 두 줄 배관이 아니라 고리다
            if any(len(self.adj[v]) != 2 * len(adjacent[v]) for v in verts if v not in paired and v in adjacent):
                continue
            for k in sorted(component):
                a, b = matches[k]
                self.parallel[a[0]] = b
                first = self.r.pipes[self.edges[a[0]][2][1]]
                first.bad = first.bad or any(self.r.pipes[self.edges[e][2][1]].bad for e in b)
                self.paired_lengths[a[0]] = sum(length_units(self.r.pipes[self.edges[e][2][1]].points) for e in a)
                for e in b:
                    u, v, _ = self.edges[e]
                    self.adj[u].remove(e)
                    self.adj[v].remove(e)
                for e in (a[0], a[-1]):
                    u, v, what = self.edges[e]
                    for end in (u, v):
                        if end in paired and paired[end] != end:
                            self.adj[end].remove(e)
                            self.adj[paired[end]].append(e)
                    self.edges[e] = paired.get(u, u), paired.get(v, v), what

    def _port(self, near, group, pi, p):
        same = [(d, inner, i) for d, (i, inner) in near if self.r.nodes[i].group == group]
        if not same:
            cross = {i for _, (i, _) in near if not group or not self.r.nodes[i].group}
            return (("n", next(iter(cross))) if len(cross) == 1 else ("open", pi, p)) if cross else None
        best = min(d for d, _, _ in same)
        tied = [(inner, i) for d, inner, i in same if d <= best + self.tie]
        ids = {i for inner, i in tied if not inner} or {i for _, i in tied}
        return ("n", next(iter(ids))) if len(ids) == 1 else ("open", pi, p)

    def _joins(self, ends: list, loose: _Grid, tol: float) -> dict:
        """노드에 닿지 않은 끝: 다른 배관 끝과 맞물리면 이음점, 아니면 열린 끝. 개체 순서와 상관없이 묶는다.
        묶음 안 두 끝이 tol보다 멀거나(사슬처럼 이어진 끝) 층 묶음이 둘 이상이면 이음으로 보지 않는다"""
        parent: dict[int, int] = {}

        def find(k):
            while parent.get(k, k) != k:
                k = parent[k]
            return k

        pipes = self.r.pipes
        for k, (pi, p, v) in enumerate(ends):
            if v is None:
                for _, k2 in loose.near(p):
                    g1, g2 = pipes[pi].group, pipes[ends[k2][0]].group
                    if k2 != k and (g1 == g2 or "" in (g1, g2)):
                        parent[find(k)] = find(k2)
        clusters = defaultdict(list)
        for k, (pi, p, v) in enumerate(ends):
            if v is None:
                clusters[find(k)].append(k)
        join_of = {}
        for members in clusters.values():
            groups = {pipes[ends[k][0]].group for k in members} - {""}
            tight = all(math.dist(ends[a][1], ends[b][1]) <= tol for a in members for b in members)
            ok = len(members) > 1 and tight and len(groups) <= 1
            for k in members:
                join_of[k] = ("join", min(members)) if ok else ("open", ends[k][0], ends[k][1])
        return join_of

    def _vertex(self, v):
        if v not in self.kind:
            if v[0] == "n":
                node = self.r.nodes[v[1]]
                self.kind[v], self.at[v] = node.kind, node.at
            else:
                self.kind[v], self.at[v] = ("JOIN" if v[0] == "join" else "OPEN"), (0.0, 0.0)
        return v

    def _edge(self, a, b, what) -> int:
        a, b = self._vertex(a), self._vertex(b)
        i = len(self.edges)
        self.edges.append((a, b, what))
        self.adj[a].append(i)
        self.adj[b].append(i)
        return i

    def _risers(self) -> None:
        """입상: `PARENT_PITID`를 따라 올라가 뿌리 피트(부모 없음)에 닿는 피트들이 한 입상이다(대상 도면은 모든 층 피트가 지붕층 뿌리를 가리킨다).
        부모가 없거나 둘 이상이거나 고리(자기 참조 포함)면 그 피트는 입상에 넣지 않는다(배관이 닿았으면 막다른 끝이 되어 보류).
        입상에서 배관이 닿은 피트가 정확히 둘이면 둘을 잇고 층 수는 입상이 지나는 층 묶음 수 - 1이다. 배관 없는 피트는 지나가는 층 표시다
        층 묶음이 하나뿐이면 층 수는 담당자가 지정할 때까지 비운다."""
        nodes = self.r.nodes
        pits = defaultdict(list)
        for i, n in enumerate(nodes):
            if "PIT_ID" in n.xdata and not n.owner_invalid:
                pits[(_pit_scope(n), str(n.xdata["PIT_ID"]))].append(i)

        def root(i):
            seen = set()
            while i not in seen:
                seen.add(i)
                parent = str(nodes[i].xdata.get("PARENT_PITID", ""))
                if parent in ("", "0", "-1"):
                    return i if len(pits[(_pit_scope(nodes[i]), str(nodes[i].xdata["PIT_ID"]))]) == 1 else None                        # 자기 자신을 가리키면 아래에서 고리로 빠진다(설계 8장)
                parent_key = (_pit_scope(nodes[i]), parent)
                if len(pits.get(parent_key, ())) != 1:
                    return None
                i = pits[parent_key][0]
            return None

        risers = defaultdict(list)
        for ids in pits.values():
            for i in ids:
                r = root(i)
                if r is not None:
                    risers[r].append(i)
        for members in risers.values():
            piped = [i for i in members if ("n", i) in self.kind]
            if len(piped) == 2:
                floors = len({nodes[i].group for i in members}) - 1
                edge = self._edge(("n", piped[0]), ("n", piped[1]), ("riser", floors or None))
                self.riser_waypoints[edge] = [nodes[i].at for i in members if i not in piped]
        self._recorded_riser_pairs()

    def _recorded_riser_pairs(self) -> None:
        """같은 DVM 입상 ID를 쓰는 ROOT와 LOWER 중 원본 배관 끝이 명시된 두 표시를 잇는다."""
        def system_ids(data):
            return {_dvm_identifier(data[key]) for key in ("SYSTEM_ID", "SCHK_SYSTEM_ID") if key in data}

        def recorded_fields(handle):
            entity = self.r.doc.entitydb.get(handle)
            fields = defaultdict(list)
            if entity is not None and entity.has_xdata("DVM"):
                values = [v for code, v in entity.get_xdata("DVM") if code != 1001]
                for key, value in zip(values[::2], values[1::2]):
                    fields[str(key)].append(value)
            return fields

        def recorded_systems(raw):
            keys = ("SYSTEM_ID", "SCHK_SYSTEM_ID")
            if any(len(raw[key]) > 1 for key in keys):
                return {None}
            return {_dvm_identifier(value) for key in keys for value in raw[key]}

        groups = defaultdict(list)
        unique_records = set()
        direct_markers = set()
        for i, node in enumerate(self.r.nodes):
            data = node.xdata
            if "PIT_ID" in data:
                if (data.get("SCHK_PIT_POS") in ("ROOT", "LOWER") and "SCHK_PIPE_ID" in data
                        and {"SYSTEM_ID", "SCHK_SYSTEM_ID"} & data.keys()):
                    direct_markers.add(("n", i))
                raw = recorded_fields(node.handle)
                pits = {_dvm_identifier(value) for value in raw["PIT_ID"]} | {_dvm_identifier(data["PIT_ID"])}
                scopes = {_dvm_identifier(value) for key in ("SYSTEM_ID", "SCHK_SYSTEM_ID", "OD_ID") for value in raw[key]}
                scopes |= system_ids(data) | {_dvm_identifier(_pit_scope(node))}
                for scope in scopes - {None}:
                    for pit in pits - {None}:
                        groups[scope, pit].append(i)
                required = ("SYSTEM_ID", "PIT_ID", "SCHK_PIPE_ID", "PORT_NO", "PARENT_PITID", "SCHK_PIT_POS")
                if all(len(raw[key]) == 1 for key in required) and all(len(raw[key]) <= 1 for key in ("SCHK_SYSTEM_ID", "OD_ID")):
                    unique_records.add(i)
        sources = defaultdict(set)
        for pipe in self.r.pipes:
            sources[pipe.handle].add(pipe.source)
        paired_ends = {v for edges in self.parallel.values() for e in edges for v in self.edges[e][:2]}
        for (system, _), members in groups.items():
            terminals = {("n", i) for i in members}
            if len(members) > 1 and direct_markers.intersection(terminals):
                self.recorded_riser_ends.update(terminals)
            if len(members) < 2 or not unique_records.issuperset(members):
                continue
            nodes = [self.r.nodes[i] for i in members]
            if (any(n.owner_invalid or n.owner_ambiguous or _dvm_identifier(_pit_scope(n)) != system
                    or _dvm_identifier(n.xdata.get("SYSTEM_ID")) != system or system_ids(n.xdata) != {system} for n in nodes)
                    or len({n.handle for n in nodes}) != len(nodes)
                    or len({n.at for n in nodes}) != len(nodes)):
                continue
            records = [n.xdata for n in nodes]
            pipe_ids = {_dvm_identifier(d.get("SCHK_PIPE_ID"), hexadecimal=True) for d in records}
            ports = {_dvm_identifier(d.get("PORT_NO")) for d in records}
            parents = {str(d.get("PARENT_PITID", "")) for d in records}
            positions = [d.get("SCHK_PIT_POS") for d in records]
            if (len(pipe_ids) != 1 or None in pipe_ids or len(ports) != 1 or None in ports
                    or parents not in ({"0"}, {"-1"})
                    or positions.count("ROOT") != 1 or positions.count("LOWER") != len(nodes) - 1):
                continue
            attached = [("n", i) for i in members if ("n", i) in self.kind]
            if len(attached) != 2 or {self.r.nodes[v[1]].xdata["SCHK_PIT_POS"] for v in attached} != {"ROOT", "LOWER"}:
                continue
            handles = set()
            for v in attached:
                if self.kind[v] != "PASS" or len(self.adj[v]) != 1 or v in paired_ends:
                    break
                a, _, (kind, index) = self.edges[self.adj[v][0]]
                if kind != "pipe":
                    break
                pipe = self.r.pipes[index]
                original = self.r.pipe_orig[pipe.source]
                endpoint = pipe.points[0 if a == v else -1][:2]
                entity = self.r.doc.entitydb.get(pipe.handle)
                if (entity is None or pipe.duplicates or len(sources[pipe.handle]) != 1
                        or sum(math.dist(endpoint, p) <= self.port_tol for p in original) != 1
                        or math.dist(endpoint, self.at[v]) > self.port_tol):
                    break
                data = _xdata(entity)
                raw = recorded_fields(pipe.handle)
                if len(raw["SCHK_SYSTEM_ID"]) != 1 or len(raw["SCHK_PIPE_ID"]) != 1 or len(raw["SYSTEM_ID"]) > 1:
                    break
                if (_dvm_identifier(data.get("SCHK_SYSTEM_ID")) != system or system_ids(data) != {system}
                        or _dvm_identifier(data.get("SCHK_PIPE_ID"), hexadecimal=True) not in pipe_ids):
                    break
                handles.add(pipe.handle)
            if len(handles) != 2:
                continue
            a, b = attached
            left, left_edges = self.component(a)
            right, right_edges = self.component(b)
            if not left.isdisjoint(right):
                continue
            owners = set()
            for v in left | right:
                if v[0] == "n":
                    node = self.r.nodes[v[1]]
                    raw = recorded_fields(node.handle)
                    owners.update(system_ids(node.xdata))
                    owners.update(recorded_systems(raw))
                    if not {"SYSTEM_ID", "SCHK_SYSTEM_ID"} & node.xdata.keys():
                        if sum(len(raw[key]) for key in ("OWNER_ID", "objectidOD")) > 1:
                            owners.add(None)
                        if ("OWNER_ID" not in node.xdata and node.kind == "OUTDOOR" and node.role == "UNIT_LABEL"
                                and sum(len(raw[key]) for key in ("OBJECT_ID", "objectId")) > 1):
                            owners.add(None)
                    if node.owner_invalid or node.owner_ambiguous:
                        owners.add(None)
                    if (owner := _owner(node)) is not None:
                        owners.add(_dvm_identifier(owner))
            for handle in {self.r.pipes[i].handle for i in _pipe_indexes(self, left_edges | right_edges)}:
                owners.update(recorded_systems(recorded_fields(handle)))
            if owners <= {system}:
                self.recorded_pair_risers.add(self._edge(a, b, ("riser", None)))

    def other(self, e: int, v):
        a, b, _ = self.edges[e]
        return b if a == v else a

    def component(self, seed) -> tuple[set, set]:
        seen, edges, stack = set(), set(), [seed]
        while stack:
            v = stack.pop()
            if v in seen:
                continue
            seen.add(v)
            for e in self.adj[v]:
                edges.add(e)
                stack.append(self.other(e, v))
        return seen, edges


def _hold_reason(g: _Graph, verts: set, edges: set) -> str | None:
    kinds = Counter(g.kind[v] for v in verts)
    if kinds["OUTDOOR"] > 1:
        return "MULTIPLE_OUTDOOR"
    if len(edges) != len(verts) - 1:
        return "CYCLE"
    deg = {v: len(g.adj[v]) for v in verts}
    if any(g.kind[v] == "BRANCH" and deg[v] > 3 for v in verts):
        return "NOT_BINARY"
    if kinds["OPEN"] or kinds["PENDING_UNIT"] or any(kinds[k] for k in cad_pipe_notes.END_KINDS) or any((g.kind[v] in ("PASS", "JOIN") and deg[v] == 1) or (g.kind[v] == "OUTDOOR" and deg[v] == 0)
                            for v in verts):
        return "DISCONNECTED"
    want = {"OUTDOOR": 1, "INDOOR": 1, "BRANCH": 3, "PASS": 2, "JOIN": 2}
    if any(g.kind[v] in want and deg[v] != want[g.kind[v]] for v in verts):
        return "NOT_BINARY"
    if kinds["UNIT"]:
        return "UNKNOWN_UNIT_KIND"
    if g.r.junctions and kinds["OUTDOOR"]:
        root = next(v for v in verts if g.kind[v] == "OUTDOOR")
        pending = [(root, None)]
        while pending:
            v, entry = pending.pop()
            if v[0] == "n" and v[1] in g.r.junctions and cad_plan_links.common_edge(g, v) != entry:
                return "CONFLICT"
            pending.extend((g.other(e, v), e) for e in g.adj[v] if e != entry)
    membership = {_owner(g.r.nodes[v[1]]) for v in verts if v[0] == "n"} - {None}
    recorded_pairs = {frozenset(g.edges[e][:2]) for e in g.recorded_pair_risers}
    if any(frozenset(g.edges[e][:2]) in recorded_pairs for e in edges if g.edges[e][2][0] == "riser"):
        membership = {_dvm_identifier(owner) for owner in membership}
    if len(membership) > 1:
        return "CONFLICT"
    if any(g.edges[e][2][0] == "pipe" and g.r.pipes[g.edges[e][2][1]].bad for e in edges):
        return "UNREADABLE"             # shortcut: 비균일 축척 원호는 재지 않고 계통을 보류한다(D-075, 시연 뒤)
    return None


def _hint_target(g, p, grid):
    distances = {}
    for d, v in grid.near(_xy(p)):
        distances[v] = min(d, distances.get(v, math.inf))
    target = geo.nearest([(d, v) for v, d in distances.items()], tie=g.tie)
    return None if g.kind.get(target) == "PENDING_UNIT" or target in g.note_terminal_kinds else target


def _raw_xdata_key(entity):
    return tuple(sorted((app, tuple((tag.code, repr(tag.value)) for tag in tags))
                        for app, tags in entity.xdata.data.items())) if entity.xdata else ()


def _isolated_unit_copies(g):
    """기존 배관과 층 묶음을 유지하면서 같은 위치의 고립 장비 복사본을 찾는다."""
    reader = g.r
    connected_groups = {p.group for p in reader.pipes} | {n.group for n in reader.nodes if "PIT_ID" in n.xdata}
    representatives, copies = {}, {}
    for v, kind in g.kind.items():
        if kind != "INDOOR" or v[0] != "n" or g.adj.get(v):
            continue
        n = reader.nodes[v[1]]
        if not n.record_placement or not (n.physical or n.bounds) or n.handle in reader.context_marks or n.hint == "INDOOR":
            continue
        scope = n.group
        if n.group and n.group not in connected_groups:
            parent = reader.doc.entitydb.get(n.group)
            if parent is not None and parent.dxftype() == "INSERT" and parent.mcount == 1:
                scope = (parent.dxf.name, parent.dxf.layer, tuple(parent.matrix44()),
                         tuple(sorted((a.dxf.tag, a.dxf.text) for a in parent.attribs)), _raw_xdata_key(parent))
        key = (scope, n.record_placement)
        representative = representatives.setdefault(key, v)
        if representative != v:
            copies[v] = representative
    return copies


def _unit_hints(g, rows, radius, mm_per_unit=1.0, copies=()):
    if not isinstance(rows, list) or not rows:
        return 0
    unmatched = 0
    r = g.r
    groups = defaultdict(list)
    targets = _Grid(radius)
    bodies = geo.BoxIndex(4 * radius)
    for i, n in enumerate(r.nodes):
        if ("n", i) in copies:
            continue
        if n.kind in ("OUTDOOR", "INDOOR", "UNIT"):
            targets.add(n.at, ("n", i))
            if n.bounds:
                bodies.add(n.bounds, ("n", i))
            for p in n.ports:
                if p != n.at:
                    targets.add(p, ("n", i))
    for a, b, what in g.edges:
        if what[0] == "pipe":
            pts = r.pipes[what[1]].points
            for v, p in ((a, pts[0]), (b, pts[-1])):
                if (g.kind[v] in ("OUTDOOR", "INDOOR", "UNIT") or g.kind[v] == "PASS" and len(g.adj[v]) == 1):
                    targets.add(p[:2], v)
    for v in g.kind:
        if g.kind[v] in ("OPEN", "PASS", "PENDING_UNIT") and len(g.adj[v]) == 1:
            targets.add(g.at[v], v)

    for h in rows:
        try:
            kind, model = h["kind"], h.get("model")
            raw = _xy((h["x"], h["y"]))
            point = _xy((raw[0] / mm_per_unit, raw[1] / mm_per_unit))
            inside = bodies.near(point, 0)
            if inside and any(g.kind.get(v) == "PENDING_UNIT" and d <= min(math.dist(point, r.nodes[u[1]].at) for u in inside) + g.tie
                              for d, v in targets.near(point)):
                raise ValueError
            if len(inside) == 1:
                v = next(iter(inside))
            elif len(inside) > 1:
                # 외곽 상자가 겹치면 조회에 노출한 장비 좌표(n.at)와 유일하게 일치할 때만 선택한다
                exact = [cand for cand in inside
                         if math.hypot(r.nodes[cand[1]].at[0] - point[0], r.nodes[cand[1]].at[1] - point[1]) <= g.tie]
                v = exact[0] if len(exact) == 1 else None
            else:
                v = _hint_target(g, point, targets)
            if v is None or v in g.note_terminal_kinds or kind not in ("OUTDOOR", "INDOOR") or (model is not None and not isinstance(model, str)):
                raise ValueError
            groups[v].append((kind, model))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
            unmatched += 1
    for v, values in groups.items():
        kinds = {k for k, _ in values}
        models = {m for _, m in values if m}
        conflict = len(kinds) > 1 or len(models) > 1
        if conflict:
            unmatched += len(values)
            continue
        if v[0] != "n":
            e, = g.adj.pop(v)
            a, b, what = g.edges[e]
            pipe = r.pipes[what[1]]
            n = Node(pipe.handle, pipe.group, "", "UNIT_LABEL", g.at.pop(v), {}, {}, label_group=pipe.group)
            r.nodes.append(n)
            nv = ("n", len(r.nodes) - 1)
            g.edges[e] = (nv if a == v else a, nv if b == v else b, what)
            g.adj[nv].append(e)
            del g.kind[v]
            v = nv
        n = r.nodes[v[1]]
        n.hint = next(iter(kinds))
        if models:
            n.attribs["model"] = models.pop()
        g.kind[v], g.at[v] = n.kind, n.at
    return unmatched


def _point_floor(g, point):
    boxes = [box for box in g.r.frames if cad_sheets.contains([box], *point)]
    if len(boxes) != 1:
        return {}
    box = boxes[0]
    return {"floor": g.r.frames[box], "level": g.floor_levels.get(box)}


def _link_label(g, v, point):
    floor = _point_floor(g, point).get("floor")
    if v is None or v not in g.kind:
        return f"{floor or '층 미확인'} 배관 접속점 ({point[0]/g.port_tol:.0f}, {point[1]/g.port_tol:.0f})"
    vertices, _ = g.component(v)
    indoor = sum(g.kind[u] == "INDOOR" for u in vertices)
    names = sorted({g.system_names[u] for u in vertices if u in g.system_names})
    rooms = sorted({m["room"] for u in vertices if (m := g.unit_memberships.get(u)) and m.get("room")})
    if any(g.kind[u] == "OUTDOOR" for u in vertices):
        kind = "실외기" + (f"와 실내기 {indoor}대" if indoor else "")
    else:
        kind = f"실내기 {indoor}대" if indoor else "배관 끝"
    return " ".join(part for part in (floor, kind, ", ".join(names), rooms[0] if rooms else None,
                                      f"({point[0]/g.port_tol:.0f}, {point[1]/g.port_tol:.0f})") if part)


def _link_record(g, row, a=None, b=None):
    return {**row, **{key + "Label": _link_label(g, v, tuple(value*g.port_tol for value in row[key]))
                     for key, v in (("from", a), ("to", b))}}


def _link_hint_index(g, radius):
    ends = _Grid(radius)
    outdoor_points = defaultdict(list)
    for v in g.kind:
        if (g.kind[v] in ("OPEN", "PASS", "PENDING_UNIT", *cad_pipe_notes.END_KINDS) and (len(g.adj[v]) == 1 or g.auto_risers.intersection(g.adj[v])) or
                g.kind[v] == "OUTDOOR"):
            target = _outdoor_end(g, v) if g.kind[v] == "OUTDOOR" else v
            points = [g.at[v]]
            points.extend(g.end_aliases.get(target, ()))
            if target != v:
                points.extend(g.module_ports.get(v, ()))
            # _geometry는 배관 끝 좌표를 OPEN/OUTDOOR 끝점으로 내므로 기준점과 500mm 넘게 떨어진 PIT/장비 끝점도 함께 등록한다
            for e in g.adj[v]:
                a, b, what = g.edges[e]
                if what[0] == "pipe":
                    pts = g.r.pipes[what[1]].points
                    for node, pt in ((a, pts[0]), (b, pts[-1])):
                        if node == v:
                            points.append(pt[:2])
            for p in points:
                ends.add(p, target)
            if target != v:
                outdoor_points[target].extend(points)
    return ends, outdoor_points


def _manual_link_conflicts(g, manual_rows, radius, mm_per_unit):
    ends, _ = _link_hint_index(g, radius)

    def targets(row, manual=False):
        try:
            points = [_xy(row[name]) for name in ("from", "to")]
            vertices = set()
            for x, y in points:
                point = (x/mm_per_unit, y/mm_per_unit)
                vertex = _hint_target(g, point, ends)
                if manual:
                    g.manual_link_targets[point] = vertex
                if vertex is not None:
                    vertices.add(vertex)
            return points, vertices
        except (TypeError, ValueError, KeyError, IndexError, OverflowError):
            return [], set()

    risers = [(h["candidate"], targets(h)) for h in g.confirmations if str(h.get("candidate", "")).startswith("RISER-")]
    blocked = set()
    for i, row in enumerate(manual_rows):
        points, manual = targets(row, manual=True)
        for candidate, (riser_points, vertices) in risers:
            if manual & vertices or any(math.dist(p, q) <= 1 for p in points for q in riser_points):
                blocked.add(i)
                g.blocked_riser_candidates.add(candidate)
    return blocked


def _link_hints(g, rows, radius, mm_per_unit=1.0):
    if not isinstance(rows, list) or not rows:
        return 0
    unmatched = 0
    ends, outdoor_points = _link_hint_index(g, radius)

    def picked_open(v, p):
        # 실외기와 말단은 같은 연결 대상으로 변환하되 선택한 위치는 구분한다.
        return g.kind[v] == "OPEN" and all(math.dist(p, g.at[v]) <= math.dist(p, q)
                                          for q in outdoor_points.get(v, ()))

    def unchanged_target(point, target):
        if point not in g.manual_link_targets:
            return True
        prior = g.manual_link_targets[point]
        return prior is not None and (prior == target or any(math.dist(g.at[prior], alias) <= g.tie
                                                           for alias in g.end_aliases.get(target, ())))

    links = defaultdict(list)
    records = defaultdict(list)
    gaps = set()
    usage = Counter()
    for h in rows:
        try:
            fp, tp = _xy(h["from"]), _xy(h["to"])
            fp = _xy((fp[0] / mm_per_unit, fp[1] / mm_per_unit))
            tp = _xy((tp[0] / mm_per_unit, tp[1] / mm_per_unit))
            a = _hint_target(g, fp, ends)
            b = _hint_target(g, tp, ends)
            floors = h.get("floors", 0)
            if a is None or b is None or a == b or type(floors) != int or not math.isfinite(float(floors)):
                raise ValueError
            if not unchanged_target(fp, a) or not unchanged_target(tp, b):
                raise ValueError
            u, v = (a, b) if a < b else (b, a)
            # floors는 층(to) - 층(from). 정규화한 쌍 (u, v) 기준으로 층(v) - 층(u)을 저장한다
            delta = floors if (a, b) == (u, v) else -floors
            pair = (u, v)
            if pair not in links:
                usage.update(pair)
            links[pair].append(delta)
            records[pair].append(_link_record(g, h, a, b))
            if (g.r.protect_units and not floors and picked_open(a, fp) and picked_open(b, tp)
                    and g.port_tol < math.dist(g.at[a], g.at[b]) <= 500*g.port_tol):
                gaps.add(pair)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
            unmatched += 1
    for (u, v), deltas in links.items():
        if len(set(deltas)) != 1 or max(usage[u], usage[v]) > 1:
            unmatched += len(deltas)
            continue
        for old in g.auto_risers.intersection(g.adj[u] + g.adj[v]):
            x, y, _ = g.edges[old]
            g.adj[x].remove(old)
            g.adj[y].remove(old)
            g.auto_risers.remove(old)
        for node in (u, v):
            if g.kind[node] == "OPEN":
                g.kind[node] = "PASS"
        e = g._edge(u, v, ("riser", deltas[0]))
        if (u, v) in gaps or any(str(row.get("candidate", "")).startswith("AGENT-") for row in records[u, v]):
            g.unmeasured.add(e)
        g.directed_risers.add(e)
        g.applied_links[u].extend(records[u, v])
    return unmatched


def _outdoor_end(g, root):
    """실외기에서 분기 없이 이어지는 배관의 유일한 말단을 잇기 위치로 쓴다."""
    if root in g.module_outlets:
        return g.module_outlets[root]
    if len(g.adj[root]) == 1:
        v, e = root, g.adj[root][0]
        while g.edges[e][2][0] == "pipe":
            v = g.other(e, v)
            if v in g.note_terminal_kinds:
                return v
            if g.kind[v] not in ("OPEN", "JOIN", "PASS"):
                break
            if len(g.adj[v]) == 1 or (g.kind[v] == "PASS" and g.auto_risers.intersection(g.adj[v])):
                return v
            if len(g.adj[v]) != 2:
                break
            e = next(k for k in g.adj[v] if k != e)
    return root


def _dvm_identifier(value, hexadecimal=False):
    value = str(value)
    if re.fullmatch(r"[0-9A-Fa-f]+" if hexadecimal else r"[0-9]+", value):
        return value.lstrip("0").upper() or None
    return None


def _owner(n):
    if n.owner_invalid:
        return None
    x = n.xdata
    value = x.get("SYSTEM_ID", x.get("SCHK_SYSTEM_ID", x.get("OWNER_ID")))
    if value is None and n.kind == "OUTDOOR" and n.role == "UNIT_LABEL":
        value = x.get("OBJECT_ID")
    return str(value) if value is not None else x.get("LATS_RELATIONOBJECT")


def _validate_owner_refs(reader):
    if not reader.frames:
        return
    roots = {_owner(node) for node in reader.nodes if node.kind == "OUTDOOR"} - {None}
    roots.update(str(node.xdata["OBJECT_ID"]) for node in reader.nodes if node.kind == "UNIT" and
                 "OWNER_ID" not in node.xdata and "OBJECT_ID" in node.xdata)
    unconfirmed = [box for box, kind in reader.sheet_kinds.items() if kind == "unconfirmed"]
    if unconfirmed:
        for entity in reader.doc.modelspace().query("INSERT"):
            if not cad_sheets.contains(unconfirmed, *_xy(entity.dxf.insert)):
                continue
            data = _xdata(entity)
            kinds = (geo.unit_kinds(entity.dxf.name) | geo.unit_kinds(entity.dxf.layer)
                     | geo.unit_kinds(str(data.get("OBJECT_TYPE", ""))))
            if "OBJECT_ID" in data and "OWNER_ID" not in data and (
                    kinds == {"OUTDOOR"} or "LATS_ODUTEMPERATURE" in data):
                roots.add(str(data["OBJECT_ID"]))
    copies = Counter(node.xdata.get("OBJECT_ID") for node in reader.nodes if node.kind == "INDOOR"
                     and (node.physical or node.bounds) and node.xdata.get("OBJECT_ID") is not None)
    pit_names = defaultdict(set)
    for node in reader.nodes:
        if "PIT_ID" in node.xdata and "OD_ID" in node.xdata:
            pit_names[str(node.xdata["OD_ID"])].update(value for value in node.attribs.values() if re.fullmatch(r"P\d+",value))
    for node in reader.nodes:
        value, data = _owner(node), node.xdata
        if (node.kind == "INDOOR" and value is not None and "OWNER_ID" in data
                and not ({"SYSTEM_ID", "SCHK_SYSTEM_ID", "LATS_RELATIONOBJECT"} & data.keys())
                and copies[data.get("OBJECT_ID")] > 1 and data.get("MARK_HANDLE")
                and reader.doc.entitydb.get(str(data["MARK_HANDLE"]).upper()) is None):
            node.owner_invalid = value not in roots
            node.owner_ambiguous = value in roots
        if "PIT_ID" in data and "OD_ID" in data:
            scope = str(data["OD_ID"])
            if scope not in roots and len(pit_names[scope]) > 1:
                node.owner_invalid = True


def _pit_scope(n):
    value = n.xdata.get("OD_ID", _owner(n))
    return str(value) if value is not None else None


def _hole_end(g, v):
    """이을 끝 v의 연결 정보가 가리키는 입상 구멍의 (위층, 아래층)과 배관 끝 좌표.
    배관 분할 전의 시작 끝이면 첫 핸들, 끝 끝이면 둘째 핸들만 본다. 분할로 생긴 중간 끝은 구멍이 없다"""
    a, _, (kind, k) = g.edges[g.adj[v][0]]
    pipe = g.r.pipes[k] if kind == "pipe" else None
    refs, orig = pipe and g.r.pipe_ends.get(pipe.handle), pipe and g.r.pipe_orig.get(pipe.source)
    if not refs or not orig:
        return None
    p = pipe.points[0 if a == v else -1][:2]
    hit = [i for i in (0, 1) if math.dist(p, orig[i]) <= g.port_tol]
    hole = g.r.riser_floors.get(refs[hit[0]]) if len(hit) == 1 else None
    return (hole, p) if hole else None


def _floor_at(g, p):
    """좌표 p가 든 LATS 층 경계의 층 번호. 정확히 하나일 때만 값을 준다"""
    found = {n for n, ring in g.r.floor_bounds if geo.outline_distance(p, [ring], True) == 0}
    return found.pop() if len(found) == 1 and not g.r.floor_unusable else None


def _join_owned_fragments(g):
    """장비의 명시 참조가 실외기와 층 조각을 하나씩 가리킬 때만 입상을 잇는다."""
    if not g.r.pipe_owners and not any("OWNER_ID" in n.xdata or "LATS_RELATIONOBJECT" in n.xdata for n in g.r.nodes):
        return
    referenced = {h for owners in g.r.pipe_owners.values() for h in owners}
    referenced.update(str(n.xdata["LATS_RELATIONOBJECT"]).upper() for n in g.r.nodes if "LATS_RELATIONOBJECT" in n.xdata)
    roots, floors = defaultdict(list), defaultdict(list)
    seen = set()
    for seed in g.kind:
        if seed in seen:
            continue
        verts, edges = g.component(seed)
        seen.update(verts)
        if not edges and g.kind[seed] == "BRANCH":
            continue
        outside = [v for v in verts if g.kind[v] == "OUTDOOR"]
        owners = {("LATS", h) for e in edges for kind, i in [g.edges[e][2]] if kind == "pipe"
                  for h in g.r.pipe_owners.get(g.r.pipes[i].handle, ())}
        root_ids = set()
        for v in verts:
            if v[0] != "n":
                continue
            n = g.r.nodes[v[1]]
            x = n.xdata
            if "LATS_RELATIONOBJECT" in x:
                handle = str(x["LATS_RELATIONOBJECT"]).upper()
                if handle and handle != "0":
                    owners.add(("LATS", handle))
            if v in outside and n.handle.upper() in referenced:
                key = ("LATS", n.handle.upper())
                owners.add(key)
                root_ids.add(key)
            if n.role == "UNIT_LABEL" and "OWNER_ID" in x and not n.owner_invalid and not n.owner_ambiguous:
                owners.add(("DVM", str(x["OWNER_ID"])))
            if v in outside and n.role == "UNIT_LABEL" and "OBJECT_ID" in x:
                key = ("DVM", str(x["OBJECT_ID"]))
                owners.add(key)
                root_ids.add(key)
        ends = [v for v in verts if len(g.adj[v]) == 1 and g.kind[v] in ("OPEN", "PASS", "JOIN", "PENDING_UNIT")
                and g.edges[g.adj[v][0]][2][0] == "pipe"]
        membership = {_owner(g.r.nodes[v[1]]) for v in verts if v[0] == "n"} - {None}
        uncertain = any(v[0] == "n" and g.r.nodes[v[1]].owner_ambiguous for v in verts)
        endpoint = ends[0] if (not uncertain and len(ends) == len(owners) == 1 and g.kind[ends[0]] != "PENDING_UNIT"
                               and ends[0] not in g.recorded_riser_ends and len(membership) <= 1
                               and len(edges) == len(verts) - 1) else None
        has_indoor = any(g.kind[v] in ("INDOOR", "UNIT") for v in verts)
        for key in owners:
            if outside:
                usable = (endpoint is not None and len(outside) == 1 and key in root_ids and not has_indoor
                          and _outdoor_end(g, outside[0]) == endpoint)
                roots[key].append(endpoint if usable else None)
            else:
                floors[key].append(endpoint if has_indoor else None)
    for key, top in roots.items():
        bottom = floors.get(key, [])
        if len(top) == len(bottom) == 1 and top[0] is not None and bottom[0] is not None:
            a, b = top[0], bottom[0]
            g.kind[a] = g.kind[b] = "PASS"
            hole_a, hole_b = _hole_end(g, a), _hole_end(g, b)
            span = None
            # 구멍은 위층과 아래층을, 층 경계는 실외기 쪽에서 실내기 쪽으로의 방향을 준다. 둘이 맞아야 층 차이(층(b) - 층(a))를 쓴다
            if hole_a and hole_b and hole_a[0] == hole_b[0]:
                fa, fb = _floor_at(g, hole_a[1]), _floor_at(g, hole_b[1])
                span = fb - fa if {fa, fb} == set(hole_a[0]) else None
            e = g._edge(a, b, ("riser", span))
            if span is not None:
                g.directed_risers.add(e)


def _infer_leaves(g, verts):
    membership = {_owner(g.r.nodes[v[1]]) for v in verts if v[0] == "n"} - {None}
    if len(membership) > 1 or sum(g.kind[v] == "OUTDOOR" for v in verts) != 1:
        return
    for v in verts:
        if g.kind[v] != "UNIT" or len(g.adj[v]) != 1:
            continue
        n = g.r.nodes[v[1]]
        if g.r.frames and (v[1] in g.r.hp_units or not n.physical):
            continue
        if n.role == "UNIT_LABEL" and not n.clues and not n.hint and g.edges[g.adj[v][0]][2][0] == "pipe":
            g.kind[v] = "INDOOR"
            g.inferred.add(v)


def _pipe_indexes(g, edges) -> set:
    """연결 덩어리의 배관 번호(평행 구간과 조합 실외기의 개별 입력 배관 포함)"""
    indexes = {g.edges[e][2][1] for e in edges | {k for e in edges for k in g.parallel.get(e, ())}
               if g.edges[e][2][0] == "pipe"}
    indexes.update(k for i in indexes.intersection(g.module_feeds) for k in g.module_feeds[i][1])
    return indexes


def _pipe_layers(g, edges) -> set:
    """연결 덩어리의 배관이 놓인 레이어 이름들. 역할 조회처럼 소문자이고 깨진 인코딩 이름은 복구한 이름도 함께 담는다"""
    names = {g.r.pipes[i].layer for i in _pipe_indexes(g, edges)}
    return {n.casefold() for name in names for n in (name, geo.display_name(name))}


def _terminal_record(g, v, *, competing=False):
    if len(g.adj[v]) != 1:
        return None
    a, _, what = g.edges[g.adj[v][0]]
    if what[0] != "pipe":
        return None
    p = g.r.pipes[what[1]]
    x, y, _ = p.points[0 if v == a else -1]
    if g.kind[v] in ("OUTDOOR", "INDOOR", "UNIT", "PENDING_UNIT", *cad_pipe_notes.END_KINDS):
        kind = g.kind[v]
    elif g.kind[v] in ("OPEN", "PASS"):
        kind = "OPEN"
    elif competing and g.kind[v] == "JOIN":
        kind = "PENDING_UNIT"
    else:
        return None
    return {"x": x, "y": y, "handle": p.handle, "kind": kind, **_point_floor(g, (x, y))}


def _geometry(g, verts, edges):
    pipes = [g.r.pipes[i] for i in sorted(_pipe_indexes(g, edges))]
    candidates = []
    for v in sorted(verts):
        if v[0] == "n" and g.kind[v] in ("UNIT", "INDOOR", "OUTDOOR"):
            n = g.r.nodes[v[1]]
            candidates.append({"handle": n.handle, "kind": g.kind[v], **({"kindInferred": True} if v in g.inferred else {}),
                               "x": n.at[0], "y": n.at[1], "layer": n.layer, **_point_floor(g, n.at)})
    ends = [end for v in sorted(verts) if (end := _terminal_record(g, v)) is not None]
    suggestions = [row for v in sorted(verts) for row in g.suggestions.get(v, ())]
    name_links = [g.name_links[e] for e in sorted(edges) if e in g.name_links]
    excluded_links = [g.excluded_name_links[v] for v in sorted(verts) if v in g.excluded_name_links]
    names = sorted({g.system_names[v] for v in verts if v in g.system_names})
    reasons = sorted({g.name_reasons[v] for v in verts if v in g.name_reasons})
    memberships = [g.unit_memberships[v] for v in sorted(verts) if v in g.unit_memberships]
    diagram_members = [entry for v in sorted(verts) for entry in g.diagram_members.get(v, ())]
    source_facts = [entry for v in sorted(verts) for entry in g.source_connection_facts.get(v, ())]
    applied_links = [row for v in sorted(verts) for row in g.applied_links.get(v, ())]
    return {**({"suggestions": suggestions} if suggestions else {}),
            "appliedLinks": applied_links,
            **({"automaticLinks": name_links} if name_links else {}),
            **({"excludedAutomaticLinks": excluded_links} if excluded_links else {}),
            **({"systemNames": names, "connectionReasons": reasons} if names or reasons else {}),
            **({"unitMemberships": memberships} if memberships else {}),
            **({"diagramMembers": diagram_members} if diagram_members else {}),
            **({"sourceConnectionFacts": source_facts} if source_facts else {}),
            "connectionComponents": [{"points": [[n["x"], n["y"]] for n in (*ends, *candidates)],
                                      "members": sorted(n["handle"] for n in candidates if n["kind"] in ("INDOOR", "OUTDOOR")),
                                      "recordedConnection": cad_system_marks._source_blocked(g, edges)}],
            "pipes": [{"handle": h, "layer": p.layer, "points": [list(v) for v in geo.samples(p.points)]}
                      for p in pipes for h in [p.handle, *p.duplicates]],
            "terminals": ends, "candidates": candidates}


def build(doc, roles: dict, inp: dict, *, collect_units=False, bounds_cache=None, select_unconfirmed_plans=False,
          collect_pipe_notes=False, deadline_check=None) -> dict:
    """배관 성분마다 연결된 계통이나 담당자가 이어 볼 보류 계통을 돌려준다."""
    insunits = INPUT_UNIT.get(str(inp.get("unit") or "")) or str(doc.header.get("$INSUNITS", 0))
    if not insunits.isascii() or not insunits.isdigit() or len(insunits) > 4:
        insunits = "0"
    scale = INSUNITS_M.get(int(insunits), 0.001)
    floor_h = inp.get("floorHeightM")
    if type(floor_h) not in (int, float) or not 0 < floor_h < math.inf:
        floor_h = None
    floor_heights = {row["level"]: row["heightM"] for row in inp.get("floorHeights") or []
                     if isinstance(row, dict) and type(row.get("level")) is int
                     and type(row.get("heightM")) in (int, float) and 0 < row["heightM"] < math.inf}
    installations = {"OUTDOOR": 0.0, "BRANCH": inp.get("branchHeightM"), "INDOOR": inp.get("indoorHeightM")}
    if not all(type(h) in (int, float) and 0 <= h < math.inf for h in installations.values()):
        installations = None
    reuse = inp.get("pipingMode") == "REUSE_PIPE"
    frames = ()
    sheet_kinds = {}
    display_sheets = {}
    labels, rows = _read_text(doc, roles)
    if deadline_check:
        deadline_check()
    mode = inp.get("pipingMode")
    protect = mode == "NEW_ROUTE" and inp.get("layerRoles") is not None
    if ((inp.get("layerRoles") is not None or select_unconfirmed_plans)
            and (mode in ("NEW_ROUTE", "REPLACE_AFTER_DEMO") or (select_unconfirmed_plans and not mode))):
        try:
            if selection := cad_sheets.select_plans(doc, inp.get("topologyHints"), scale * 1000, True, display_sheets, deadline_check):
                frames, borders = selection[:2]
                sheet_kinds = selection[2] if len(selection) > 2 else {}
                reader = _Reader(doc, roles, frames, borders, protect_units=True, bounds_cache=bounds_cache, deadline_check=deadline_check)
                if inp.get("layerRoles") is not None:
                    try:
                        rows = cad_system_marks.scoped_ehp_schedule(reader, labels, sheet_kinds, rows)
                        entity_roles, context_marks = cad_mark_roles.infer(reader, labels, scale * 1000,
                                                                          powers=cad_system_marks.schedule_powers(rows))
                        if entity_roles:
                            reader = _Reader(doc, roles, frames, borders, protect_units=True, bounds_cache=bounds_cache,
                                             entity_roles=entity_roles, context_marks=context_marks, deadline_check=deadline_check)
                    except TimeoutError:
                        raise
                    except Exception:
                        log.warning("개체 역할을 추가로 확인하지 못해 확정한 평면 범위에서 기존 역할을 사용함", exc_info=True)
                hints = inp.get("topologyHints") or {}
                reader.manual_points = tuple(cad_sheets.hint_points(hints, scale * 1000))
                reader.manual_link_points = tuple(cad_sheets.hint_points({"links": hints.get("links") or []}, scale * 1000))
                reader.unconfirmed_plan = "unconfirmed" in sheet_kinds.values()
                reader.sheet_kinds = sheet_kinds
                if not reader.pipes and not reader.context_marks and "diagram" not in sheet_kinds.values():
                    frames = ()
        except TimeoutError:
            raise
        except Exception:
            log.warning("평면도 범위를 확정하지 못해 전체 도면을 읽음", exc_info=True)
            frames = ()
    else:
        try:
            selection = cad_sheets.classify_sheets(doc, inp.get("topologyHints"), scale * 1000, display_sheets, deadline_check)
            if selection and collect_pipe_notes:
                sheet_kinds = selection[2]
        except TimeoutError:
            raise
        except Exception:
            log.warning("표시할 층 평면을 확인하지 못함", exc_info=True)
    if not frames:
        reader = _Reader(doc, roles, protect_units=protect, deadline_check=deadline_check)
    if deadline_check:
        deadline_check()
    raw_count = len(reader.pipes)
    _validate_owner_refs(reader)
    owners = {str(n.xdata["OWNER_ID"]) for n in reader.nodes if "OWNER_ID" in n.xdata and not n.owner_invalid and not n.owner_ambiguous}
    for n in reader.nodes:
        if n.role == "UNIT_LABEL" and str(n.xdata.get("OBJECT_ID")) in owners:
            n.clues.add("OUTDOOR")
    legend = _legend(reader.legend)
    all_labels = labels
    if frames:
        labels = [label for label in labels if cad_sheets.contains(frames, label.x, label.y)]
    schedule = defaultdict(set)
    for row in rows:
        if row.model and row.kind in ("OUTDOOR_UNIT", "INDOOR_UNIT"):
            schedule[row.model.casefold()].add(row.kind.removesuffix("_UNIT"))
    mm_per_unit = scale * 1000
    g = _Graph(reader, mm_per_unit)
    if deadline_check:
        deadline_check()
    notes = None
    if collect_pipe_notes:
        try:
            if not display_sheets and isinstance(frames, dict):
                display_sheets = {box: (floor, "INSTALLATION") for box, floor in frames.items()}
            g.display_regions = cad_floor_view.regions(reader, display_sheets, g.floor_levels)
            ends = {v: end for v in g.kind if (end := _terminal_record(g, v, competing=True)) is not None}
            edges = {e for v in g.kind for e in g.adj[v]}
            geometry = _geometry(g, set(g.kind), edges)
            geometry["terminals"] = list(ends.values())
            geometry["pipes"] = [{"points": reader.pipes[i].points} for i in _pipe_indexes(g, edges)]
            notes = cad_pipe_notes.collect(doc, roles, cad_text.note_labels(doc, roles),
                                           [{"key": None, "graph": geometry}], g.display_regions, sheet_kinds, mm_per_unit)
            g.note_terminal_kinds = {v: end["kind"] for v, end in ends.items() if end["kind"] in cad_pipe_notes.END_KINDS}
        except Exception:
            log.exception("배관 글씨를 확인하지 못해 계통을 저장함")
    if deadline_check:
        deadline_check()
    isolated_copies = _isolated_unit_copies(g)
    hints = inp.get("topologyHints")
    hints = hints if isinstance(hints, dict) else {}
    radius = 500 / mm_per_unit
    unmatched_units = _unit_hints(g, hints.get("units"), radius, mm_per_unit, isolated_copies)
    for node in reader.nodes:
        if node.support and node.hint == "UNIT":
            node.hint = "MARK"
    marks = _unit_marks(reader, scale, labels)
    _resolve_mark_models(marks, reader.nodes, rows)
    for i, mark in marks.items():
        model = _model(mark)
        if model:
            n = reader.nodes[i]
            n.clues |= schedule[model.casefold()]
            if ("n", i) in g.kind:
                g.kind["n", i] = n.kind
    links = hints.get("links") or []
    g.confirmations = [row for row in links if row.get("candidate") is not None and not str(row["candidate"]).startswith("AGENT-")]
    if frames:
        cad_plan_links.connect(g)
    g.outdoor_assemblies(PORT_MM / mm_per_unit)
    g.note_terminal_kinds = {v: kind for v, kind in g.note_terminal_kinds.items()
                             if g.kind.get(v) in ("OPEN", "PASS") and len(g.adj[v]) == 1}
    g.kind.update(g.note_terminal_kinds)
    unmatched_links, manual = 0, set()

    def apply_links(confirm_risers=None):
        nonlocal unmatched_links, manual
        manual_rows = [row for row in links if row.get("candidate") is None or str(row["candidate"]).startswith("AGENT-")]
        blocked = set()
        mixed = confirm_risers is not None and manual_rows and any(
            str(row.get("candidate", "")).startswith("RISER-") for row in g.confirmations)
        if mixed:
            # 이미 승인한 같은 층 공백을 복구한 상태에서 층간 추천의 근거를 대조한다.
            if any(str(row.get("candidate", "")).startswith("GAP-") for row in g.confirmations):
                cad_connections.gaps(g, offer=False)
            blocked = _manual_link_conflicts(g, manual_rows, radius, mm_per_unit)
            confirm_risers()
        if frames:
            cad_system_marks.normalize_ends(g)
            if manual_rows and not mixed:
                blocked = _manual_link_conflicts(g, manual_rows, radius, mm_per_unit)
        unmatched_links = _link_hints(g, [row for i, row in enumerate(manual_rows) if i not in blocked], radius, mm_per_unit)
        manual = g.directed_risers.copy() if protect else set()
        if frames:
            cad_connections.gaps(g)
        unmatched_links += sum(not str(row.get("candidate", "")).startswith("RISER-") for row in g.confirmations)
        _join_owned_fragments(g)
        allow_auto = unmatched_links == unmatched_units == 0
        unmatched_links += len(blocked)
        return allow_auto

    cad_system_marks.connect(g, all_labels, marks, hints, rows, before_links=apply_links)
    if deadline_check:
        deadline_check()
    if not display_sheets and isinstance(frames, dict):
        display_sheets = {box: (floor, "INSTALLATION") for box, floor in frames.items()}
    g.display_regions = cad_floor_view.regions(reader, display_sheets, g.floor_levels)
    unmatched_links += sum(str(row.get("candidate", "")).startswith("RISER-") for row in g.confirmations)
    for root, record, parts in g.riser_pending_parts:
        vertices, _ = g.component(root)
        count = sum(not vertices.intersection(part) for part in parts)
        if count:
            record["remainingReason"] = f"같은 소속의 배관 {count}묶음이 남았습니다. 다른 배관 끝을 확인해 주세요."
    _attach_tags(reader, scale, labels, g)
    systems, orphan, used = [], [], set()
    short, visible = [], {}
    indoor_layers, outdoor_layers = set(), set()
    layer_indoors = defaultdict(lambda: {"outdoor": 0, "other": 0})   # 레이어별로 실외기 성분과 그 밖의 성분에 있는 실내기 수
    detached = []                                     # 실외기 계통에 속하지 않고 실내기가 있는 성분
    by_owner = defaultdict(list)
    for seed in sorted((v for v in g.kind if g.kind[v] == "OUTDOOR"), key=lambda v: g.at[v]):
        if deadline_check:
            deadline_check()
        if seed in used:
            continue
        verts, edges = g.component(seed)
        used.update(verts)
        _infer_leaves(g, verts)
        layers, indoors = _pipe_layers(g, edges), sum(g.kind[v] == "INDOOR" for v in verts)
        outdoor_layers.update(layers)
        for name in layers:
            layer_indoors[name]["outdoor"] += indoors
        if indoors:
            indoor_layers.update(layers)
        s = _system(g, reader, seed, verts, edges, legend, marks, scale, floor_h, reuse, installations, floor_heights)
        if not s["reason"] and seed in g.plan_risers:
            edge, number, floor, hp = g.plan_risers[seed]
            if edge in g.auto_risers and edge in edges:
                s["plan"] = (number, floor, hp)
        geometry = _geometry(g, verts, edges)
        s["graph"].update(geometry)
        if s["reason"]:
            visible.update((v, seed) for v in verts if g.kind[v] == "OPEN")
            s["graph"]["nodes"].extend(dict(n, targetKey=f"candidate-{i}") for i, n in enumerate(geometry["candidates"], 1)
                                       if n.get("kindInferred"))
        systems.append(s)
        if owner := _owner(reader.nodes[seed[1]]):
            by_owner[owner].append(s)
    isolated = sum(g.kind[v] == "INDOOR" for v in g.kind if v not in used)
    recorded_indoor = {("n", i) for i, n in enumerate(reader.nodes) if g.kind.get(("n", i)) == "INDOOR" and (n.physical or n.bounds)
                       and (n.xdata.get("OBJECT_TYPE") == "INDOOR" or "OWNER_ID" in n.xdata or "LATS_IDUEXDATA" in n.xdata)}
    recorded_orphans = []
    named_units = {v for v, kind in g.kind.items() if kind == "INDOOR" and (v in g.system_names or
                   v[0] == "n" and (reader.nodes[v[1]].handle in reader.context_marks or reader.nodes[v[1]].hint == "INDOOR"))}
    copy_counts = Counter(isolated_copies.values())
    established_copies = {isolated_copies.get(v, v) for v in isolated_copies.keys() | copy_counts.keys()
                          if v not in recorded_indoor or v in named_units or g.adj.get(v)}
    _assign_keys(systems)
    for v in g.kind:
        if v in used:
            continue
        if deadline_check:
            deadline_check()
        verts, edges = g.component(v)
        used.update(verts)
        named = not named_units.isdisjoint(verts)
        recorded_only = not edges and not named
        if recorded_only and (recorded_indoor.isdisjoint(verts) or v in isolated_copies or v in established_copies):
            continue
        if not edges:
            for u in verts:
                if g.kind[u] == "INDOOR":
                    detail = ("장비 이름표는 확인했지만 연결된 배관을 찾지 못했습니다." if u in g.system_names
                              else "장비 형상을 확인했습니다. 이름표와 연결 배관을 확인해야 합니다.")
                    if recorded_only and copy_counts[u]:
                        detail += f" 같은 위치와 장비 기록의 복사본 {copy_counts[u]}개를 한 장비로 표시했습니다."
                    g.name_reasons[u] = " ".join(dict.fromkeys(message for message in (g.name_reasons.get(u),detail) if message))
        layers, indoors = _pipe_layers(g, edges), sum(g.kind[v] == "INDOOR" for v in verts)
        if indoors:
            indoor_layers.update(layers)
        affiliation = {_owner(reader.nodes[u[1]]) for u in verts if u[0] == "n"} - {None}
        if len(affiliation) == 1 and not recorded_only:
            linked = by_owner.get(next(iter(affiliation)), [])
            if len(linked) == 1 and linked[0]["reason"]:
                for k, values in _geometry(g, verts, edges).items():
                    linked[0]["graph"].setdefault(k, []).extend(values)
                outdoor_layers.update(layers)          # 같은 계통으로 합쳐진 성분은 실외기 쪽이다
                for name in layers:
                    layer_indoors[name]["outdoor"] += indoors
                continue
        for name in layers:
            layer_indoors[name]["other"] += indoors
        if indoors:
            detached.append({"layers": sorted(layers), "indoors": indoors})
        count = len({reader.pipes[w[1]].source for e in edges for w in (g.edges[e][2],) if w[0] == "pipe"})
        if recorded_only:
            recorded_orphans.append((-count, min(g.at[u] for u in verts), verts, edges))
        elif count >= 3 or any(g.kind[u] in ("INDOOR", "UNIT") for u in verts) or not manual.isdisjoint(edges):
            orphan.append((-count, min(g.at[u] for u in verts), verts, edges))
        elif protect and count:
            short.append((-count, min(g.at[u] for u in verts), verts, edges))
    orphan.sort(key=lambda row: row[:2])
    if manual and len(orphan) > 50:
        orphan.sort(key=lambda row: manual.isdisjoint(row[3]))
    if short and len(orphan) < 50:
        for i, (_, _, verts, _) in enumerate(orphan):
            visible.update((v, i) for v in verts if g.kind[v] == "OPEN")
        short.sort(key=lambda row: row[:2])
        for row in cad_connections.recoverable(g, short, visible):
            orphan.append(row)
            if len(orphan) == 50:
                break
    visible_orphans = orphan[:50]
    if frames:
        visible_orphans.extend(row for row in orphan[50:] if any(g.kind[u] in ("INDOOR", "UNIT") for u in row[2]))
    # 기존 미연결 배관의 번호와 짧은 배관 복구 기회를 보존한다.
    visible_orphans.extend(sorted(recorded_orphans, key=lambda row: row[:2]))
    for i, (_, _, verts, edges) in enumerate(visible_orphans, 1):
        key = f"PIPE-{i}"
        graph = _geometry(g, verts, edges)
        nodes = [dict(n, targetKey=f"candidate-{j}") for j, n in enumerate(graph["candidates"], 1)]
        graph.update(system_name=key, holdReason="NO_OUTDOOR", nodes=nodes, segments=[],
                     dvmSystemId=None, outdoor={"model": None, "tag": None, "targetKey": "odu"})
        systems.append({"key": key, "graph": graph, "reason": "NO_OUTDOOR",
                        "indoor": sum(g.kind[v] == "INDOOR" for v in verts)})
    items = [_legend_item(s, mm, desc) for s, (mm, desc) in legend.items()]
    cad_floor_view.decorate_systems(systems, g.display_regions)
    for s in systems:
        if deadline_check:
            deadline_check()
        s["graph"]["mmPerUnit"] = scale * 1000      # 미리보기가 도면 좌표를 mm로 바꾼다
        _finish_items(s, insunits)
    result = {"systems": [{"key": s["key"], "graph": s["graph"], "items": s["items"]} for s in systems], "items": items,
            "mmPerUnit": mm_per_unit, "indoorPipeLayers": sorted(indoor_layers),
            "outdoorPipeLayers": sorted(outdoor_layers), "pipeLayerIndoors": dict(layer_indoors),
            "detachedPipeGroups": detached,
            "schedule": rows, "stats": {"systems": len(systems), "trees": sum("root" in s["graph"] for s in systems),
                      "indoor": [s["indoor"] for s in systems], "isolatedIndoor": isolated,
                      "unknownUnits": sum(n.kind == "UNIT" for n in reader.nodes) - len(g.inferred),
                      "outdoorUnits": sum(k == "OUTDOOR" for k in g.kind.values()),
                      "indoorUnits": sum(k == "INDOOR" for k in g.kind.values()),
                      "pipes": raw_count, "nodes": len(reader.nodes), "skippedEntities": reader.skipped,
                      "unmatchedUnitHints": unmatched_units, "unmatchedLinkHints": unmatched_links}}
    result["physicalUnitCandidates"] = [(n.handle, n.at[0], n.at[1], g.kind[("n", i)]) for i, n in enumerate(reader.nodes)
                                        if (n.physical or n.bounds) and g.kind.get(("n", i)) in ("INDOOR", "OUTDOOR")]
    result["unconnectedOutdoorCandidates"] = [(n.handle, *n.at) for i, n in enumerate(reader.nodes)
                                              if g.kind.get(("n", i)) == "OUTDOOR" and not g.adj[("n", i)]]
    result["automaticRiserLinks"] = [{"from": list(g.at[a]), "to": list(g.at[b]), "floors": what[1],
                                      "through": [list(p) for p in g.riser_waypoints.get(e, ())]}
                                     for e in sorted(g.auto_risers) for a, b, what in (g.edges[e],)
                                     if e in g.adj[a] and e in g.adj[b]]
    if held := [v for v in g.kind if v[0] == "n" and g.kind[v] == "INDOOR" and
                v not in g.system_names and v in g.name_reasons]:
        result["membershipHeld"] = [{"handle":reader.nodes[v[1]].handle,"reason":g.name_reasons[v]} for v in held]
    if frames:
        result["planFrames"] = tuple(frames)
        if demolition := [box for box, (_, purpose) in display_sheets.items() if purpose == "DEMOLITION"]:
            result["backgroundFrames"] = [*frames, *demolition]
        if evidence_points := [tuple(value*g.port_tol for value in p) for rows in g.suggestions.values()
                               for row in rows for p in row.get("evidence", ())]:
            result["diagramFrames"] = [box for box in g.diagram_frames
                                       if any(cad_sheets.contains([box], *p) for p in evidence_points)]
        if existing := [v for v in g.kind if g.kind[v] == "EXISTING_UNIT"]:
            result["existingUnits"] = [{"handle": reader.nodes[v[1]].handle, "x": g.at[v][0], "y": g.at[v][1],
                                        "reason": g.name_reasons[v]} for v in existing]
        if reader.entity_roles:
            result["contextualRoles"] = reader.entity_roles
        if unconfirmed := [box for box, kind in sheet_kinds.items() if kind == "unconfirmed"]:
            result["unconfirmedPlanFrames"] = unconfirmed
    if collect_units:
        units, unknown = [], False
        for i, node in enumerate(reader.nodes):
            vertex = ("n", i)
            kind = g.kind.get(vertex, node.kind)
            if node.role != "UNIT_LABEL" or any(k in node.xdata for k in ("OUTDOOR_HANDLE", "INDOOR_HANDLE")):
                continue
            hardware = bool(node.physical or node.bounds)
            equipment_data = bool(geo.unit_kinds(str(node.xdata.get("OBJECT_TYPE", "")))
                                  or node.xdata.keys() & {"OWNER_ID", "LATS_IDUEXDATA", "LATS_ODUTEMPERATURE", "MODEL"})
            if kind in ("OUTDOOR", "INDOOR") and (hardware or equipment_data):
                units.append({"key": f"drawing-unit:{i}", "kind": f"{kind}_UNIT", "model": _model(marks.get(i, {})),
                              "location": {"handle": node.handle, "layer": node.layer, "x": round(node.at[0], 3),
                                           "y": round(node.at[1], 3), "unit": UNIT_TEXT.get(int(insunits), "unknown")}})
            elif kind == "UNIT" and hardware and (g.adj.get(vertex) or equipment_data):
                unknown = True
        result.update(comparisonUnits=units, unknownComparisonUnits=unknown)
    if rows and g.plan_risers:
        try:
            cad_equipment.assign(reader, systems, rows, result)
        except Exception:
            log.warning("장비 기호와 일람표를 대조하지 못해 계통만 저장함", exc_info=True)
    if notes is not None:
        protected = [end for v in g.note_terminal_kinds if (end := _terminal_record(g, v)) is not None
                     and end["kind"] in cad_pipe_notes.END_KINDS]
        cad_pipe_notes.finalize(notes, result["systems"], protected, mm_per_unit)
        result["pipeNotes"] = notes
    return result


def _read_text(doc, roles):
    """도면 글자와 장비일람표. 보조 정보라 읽지 못해도 배관만으로 계통을 만든다. 버그를 숨기지 않게 스택을 남긴다"""
    labels, rows = [], []
    try:
        labels = [label for label in cad_text.labels(doc, roles) if math.isfinite(label.x) and math.isfinite(label.y)]
        rows = cad_text.equipment_schedule(labels)
    except Exception:  # noqa: BLE001
        log.exception("도면 글자 판독 실패, 읽은 데까지로 진행")
    return labels, rows


def _attach_tags(reader, scale, labels=(), graph=None):
    unit = scale * 1000
    index = geo.BoxIndex(2000 / unit)
    for i, pipe in enumerate(reader.pipes):
        for a, b in zip(pipe.points, pipe.points[1:]):
            if abs(a[2]) > 1e-9:
                (x, y), r, _, _ = geo.arc_data(a, b)
                index.add((x - r, y - r, x + r, y + r), i)
            else:
                index.add(geo.box((a, b)), i)
    leaders = _Grid(LEADER_TAG_MM / unit)
    for group, pts in reader.leaders:
        for a, b in ((pts[0], pts[-1]), (pts[-1], pts[0])):
            leaders.add(a[:2], (group, b[:2]))

    def nearby(p, group, mm, sections=None):
        ranked = {}
        for i in index.near(p, mm / unit):
            pipe = reader.pipes[i]
            if pipe.group != group:
                continue
            d = _dist_to_polyline(p, pipe.points)
            if d <= mm / unit:
                key = sections.get(i, i) if sections else i
                ranked[key] = min((d, i), ranked.get(key, (math.inf, i)))
        return geo.nearest(ranked.values(), tie=TIE_MM / unit)

    for tag in (n for n in reader.nodes if n.role == "PIPE_TAG" and n.attribs):
        matches = [(d, other) for d, (grp, other) in leaders.near(tag.at) if grp == tag.group]
        if matches:
            reached = {}
            for d, other in matches:
                i = nearby(other, tag.group, LEADER_PIPE_MM)
                if i is not None:
                    reached[i] = min(d, reached.get(i, math.inf))
            target = geo.nearest([(d, i) for i, d in reached.items()], tie=TIE_MM / unit)
        else:
            target = nearby(tag.at, tag.group, TAG_PIPE_MM)
        if target is not None:
            reader.pipes[target].tags.append(tag.attribs)
    sections = {}
    for e, (_, _, what) in enumerate(graph.edges if graph else []):
        if what[0] != "pipe" or what[1] in sections:
            continue
        stack, seen = [e], {e}
        while stack:
            edge = stack.pop()
            a, b, w = graph.edges[edge]
            if w[0] == "pipe":
                sections[w[1]] = what[1]
            for v in (a, b):
                if graph.kind[v] in ("JOIN", "PASS") and len(graph.adj[v]) == 2:
                    for other in graph.adj[v]:
                        if other not in seen:
                            seen.add(other)
                            stack.append(other)
    if graph:
        for edge, other in graph.parallel.items():
            primary = graph.edges[edge][2][1]
            for e in other:
                sections[graph.edges[e][2][1]] = sections[primary]
    for label in labels:
        if (label.kind == "DIAMETER" and label.role != "LEGEND_TABLE" and (label.liquid_mm or label.gas_mm)
                and all(v is None or 0 < v < math.inf for v in (label.liquid_mm, label.gas_mm))):
            i = nearby((label.x, label.y), label.group, TAG_PIPE_MM, sections)
            if i is not None:
                reader.pipes[i].diameters.add((label.liquid_mm, label.gas_mm))


def _unit_marks(reader, scale, labels=()):
    """같은 묶음의 표기와 장비가 서로를 유일하게 가리키는지 본다."""
    nodes = reader.nodes
    units = [i for i, n in enumerate(nodes) if n.kind in ("OUTDOOR", "INDOOR", "UNIT")]
    picked = {i: nodes[i].attribs for i in units if nodes[i].own_mark}
    limit, tie = MARK_MM / (scale * 1000), TIE_MM / (scale * 1000)
    marks = [n for n in nodes if n.kind == "MARK"]
    for label in labels:
        if label.kind == "MODEL" and _model_like(label.model or "") and label.role != "LEGEND_TABLE":
            marks.append(Node(label.handle, label.group, label.layer, label.role, (label.x, label.y),
                              {}, {"model": label.model}))

    grid = _Grid(limit)
    for k, m in enumerate(marks):
        grid.add(m.at, k)
    by_unit, by_mark = defaultdict(list), defaultdict(list)
    hints, owners = defaultdict(set), defaultdict(set)
    old = defaultdict(list)
    for k, m in enumerate(marks):
        try:
            old[m.group, int(str(m.xdata["OUTDOOR_HANDLE"]), 16)].append(k)
        except (KeyError, ValueError):
            pass
    for i in units:
        n = nodes[i]
        if n.kind == "OUTDOOR":
            try:
                hints[i].update(old[n.group, int(str(n.xdata["MARK_HANDLE"]), 16) - 1])
            except (KeyError, ValueError):
                pass
            for k in hints[i]:
                owners[k].add(i)
        for d, k in grid.near(n.at):
            m = marks[k]
            if m.group not in (n.group, n.label_group):
                continue
            kinds = {kind for kind in ("INDOOR", "OUTDOOR") if kind + "_HANDLE" in m.xdata}
            if len(kinds) == 1 and n.kind != "UNIT" and n.kind not in kinds:
                continue
            if "model" in m.attribs and n.bounds and geo.box_distance(m.at, n.bounds) == 0:
                d = 0
            by_unit[i].append((d, k))
            by_mark[k].append((d, i))
    for i, near in by_unit.items():
        if i in picked:
            continue
        k = geo.nearest(near, tie=tie)
        if k is not None:
            typed = {kind for kind in ("INDOOR", "OUTDOOR") if kind + "_HANDLE" in marks[k].xdata}
            if typed and typed != {nodes[i].kind}:
                continue
            body = nodes[i].bounds
            if body and not nodes[i].ports and geo.box_distance(marks[k].at, body) > 0:
                if any(geo.box_gap(body, nodes[j].bounds) <= PORT_MM / (scale * 1000)
                       for _, j in by_mark[k] if j != i and nodes[j].bounds and not nodes[j].ports):
                    continue
        if (k is not None and geo.nearest(by_mark[k], tie=tie) == i and
                (not hints[i] or hints[i] == {k}) and (not owners[k] or owners[k] == {i})):
            picked[i] = marks[k].attribs
            continue
        k = geo.nearest(near, margin=1, tie=tie)
        if (k is not None and "INDOOR_HANDLE" not in marks[k].xdata and hints[i] == {k} and owners[k] == {i}
                and not any(nodes[j].own_mark and d <= math.dist(nodes[i].at, marks[k].at) + tie
                            for d, j in by_mark[k])):
            picked[i] = marks[k].attribs
    return picked


def _pipe_length(pipe: Pipe, scale: float) -> tuple[float, float | None]:
    """(원호 반영 평면 길이 m, 도면 기록 길이 m 또는 None). 기록 길이 태그가 서로 다르면 None"""
    planar = length_units(pipe.points) * scale
    values = set()
    for t in pipe.tags:
        found = [v for v in t.values() if LENGTH_TEXT.match(v)]
        if len(found) == 1:                     # 길이 기호는 소수 속성이 정확히 하나다(설계 8장)
            value = float(found[0])
            if math.isfinite(value):
                values.add(value)
    recorded = next(iter(values)) if len(values) == 1 else None
    return planar, recorded


def _pipe_symbols(pipe: Pipe):
    return {(t.get(TAG_LIQUID) or "", t.get(TAG_GAS) or "") for t in pipe.tags if t.get(TAG_LIQUID) or t.get(TAG_GAS)}


def _lats_diameter(pipes: list) -> tuple | None:
    """구간 배관이 모두 같은 LATS_PIPEINDEX (액관, 가스관)을 가질 때만 그 값"""
    found = {p.lats_mm for p in pipes}
    return next(iter(found)) if len(found) == 1 and None not in found else None


def _drawing_diameters(pipes, symbols, legend):
    """확정값을 만드는 규칙과 별도로 액관과 가스관의 근거를 각각 보존한다."""
    drawing = {}
    for side, name in enumerate(("liquid", "gas")):
        codes = {pair[side] for pair in symbols}
        labels = {pair[side] for pipe in pipes for pair in pipe.diameters if pair[side] is not None}
        sizes = {legend[k][0] for k in codes if k in legend}
        recorded = {p.lats_mm[side] for p in pipes if p.lats_mm is not None}
        values = labels | sizes | recorded
        if len(codes) > 1 or None in sizes or len(values) > 1:
            drawing[name + "Source"] = "CONFLICT"
        elif values and (labels or sizes or all(p.lats_mm is not None for p in pipes)):
            drawing[name + "Mm"] = next(iter(values))
            drawing[name + "Source"] = "LABEL" if labels else "LEGEND" if sizes else "XDATA"
    return drawing


def _branch_spec(node: Node) -> dict:
    """분지관 블록 자체의 모델 표기만 비교에 쓴다."""
    attributes = {v for v in node.branch_models if v}
    candidates = (attributes | {str(node.xdata.get("MODEL", "")).strip()}) - {""}
    if len(candidates) > 1:
        return {"branchSource": "CONFLICT"}
    if not candidates:
        return {}
    value = next(iter(candidates))
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+/-]{1,79}", value) or not re.search(r"[0-9]", value):
        return {}
    return {"branchModel": value, "branchSource": "ATTRIBUTE" if attributes else "XDATA"}


def _measure(g: _Graph, reader: _Reader, start, path: list, legend: dict, scale: float, floor_h, delta=None, level_differs=False, height_offset=None,
             profile=None, metadata=None, drawing_offset=None) -> dict:
    """delta: LATS 실외기 기준 높이로 구한 이 구간의 고저차(m). 없으면 입상 층 수와 층고로 잰다
    level_differs: 두 끝의 LATS 층 기준이 다르다. 층 이동이 0인 구간에서는 같은 층이라는 도면과 어긋나 보류한다"""
    if g.recorded_pair_risers.intersection(path):
        # 같은 입상 ID의 LOWER 표시만으로 실제 이동 층을 정할 수 없다.
        delta, profile = None, None
    pipes = [reader.pipes[w[1]] for w in (g.edges[e][2] for e in path) if w[0] == "pipe"]
    risers, signed_deltas, runs, run = [], [], 0, 0
    unsure = []         # 방향 없이 내려간다고 본 입상의 층 수
    cur = start
    for e in path:
        what = g.edges[e][2]
        if what[0] == "riser":
            risers.append(what[1])
            if what[1] is not None:
                if e in g.directed_risers:
                    a, _, _ = g.edges[e]
                    signed_deltas.append(what[1] if cur == a else -what[1])
                else:
                    signed_deltas.append(-what[1])
                    unsure.append(abs(what[1]))
            run += 1 if what[1] is None else abs(what[1])
        else:
            runs += run > 0
            run = 0
        cur = g.other(e, cur)
    runs += run > 0
    floors = None if None in risers else sum(abs(n) for n in risers)
    # 방향 모르는 입상이 각각 오르내릴 때 가능한 층 이동 전부. 층 수를 모르는 입상이 있으면 None
    reach = None
    if floors is not None:
        reach = {sum(signed_deltas) + sum(unsure)}
        for n in unsure:
            reach = {r + n for r in reach} | {r - n for r in reach}

    def disagrees(d):
        """어떤 층 이동으로도 LATS 높이 차 d의 방향이 나올 수 없다. 층 이동 0은 같은 층 안의 작은 높이 차를 허용한다"""
        return reach is not None and not any(r >= 0 if d > 1e-6 else r <= 0 if d < -1e-6 else r == 0 for r in reach)
    lengths = [_pipe_length(p, scale) for p in pipes]
    companions = [reader.pipes[g.edges[k][2][1]] for e in path for k in g.parallel.get(e, ())]
    center_adjustment = sum((sum(length_units(reader.pipes[g.edges[k][2][1]].points) for k in g.parallel[e])
                             - g.paired_lengths[e]) * scale / 2 for e in path if e in g.parallel)
    recorded = all(r is not None for _, r in lengths) and bool(lengths)
    if companions:
        recorded = False
    horizontal = sum((r if recorded else planar) for planar, r in lengths) + center_adjustment
    elev_conflict = False
    # 계산 범위를 넘으면 LATS 높이 차를 쓰지 않는다
    if delta is not None and not horizontal + abs(delta) <= F32_MAX / 2:
        delta = None
    # 입상이 서로 상쇄했을 수 있으면 길이는 층 수로 재고 LATS 끝점 높이 차는 높이로만 남긴다
    mixed_delta = None
    # 층 수를 아는 입상의 높이 차 0은 아래 방향 검사가 모순으로 잡는다
    # 층 차이 0인 같은 층 연결은 수직 이동이 아니라 입상으로 세지 않는다
    vertical = [n for n in risers if n != 0]
    height_flags = []
    confirmed_offset = height_offset is not None
    profile_dz = profile_rise = None
    if profile and vertical:
        profile_dz, profile_rise = cad_floor_view.profile_rise(g, start, path, metadata or {}, profile, floor_h)
        if profile_dz is None:
            floor_h = None
            height_flags.append("floorHeightProfileUnresolved")
            if delta is not None:
                height_offset = None
                confirmed_offset = False
        else:
            height_flags.append("floorHeightProfile")
            height_offset = height_offset if height_offset is not None else drawing_offset
            if height_offset is None:
                height_offset = 0.0
                height_flags.append("installationHeightMissing")
            elif not confirmed_offset:
                height_flags.append("installationHeightFromDrawing")
    if height_offset is None and not (profile and confirmed_offset):
        height_flags.append("installationHeightFromDrawing" if delta is not None else "installationHeightMissing")
    recorded_unchanged = False
    if profile_dz is None and delta is not None and vertical and (abs(delta) < 1e-6 and None in vertical
                                           or len(vertical) > 1 and (None in vertical or unsure or len({d > 0 for d in signed_deltas if d}) > 1)):
        mixed_delta, delta = delta, None
    if profile_dz is not None:
        kind = "FIELD_INPUT"
        dz = profile_dz + height_offset
        mixed = profile_rise > abs(profile_dz) + 1e-6
        rise = profile_rise if mixed else abs(dz)
        recorded_unchanged = recorded and abs(horizontal - sum(planar for planar, _ in lengths)) > 0.01 + 1e-9
        if recorded_unchanged:
            rise = 0
        raw = horizontal + rise
        if (delta is not None and (disagrees(delta) or not mixed and profile_dz * delta < -1e-6)
                or mixed and height_offset or not raw <= F32_MAX / 2 or not abs(dz) <= F32_MAX / 2):
            length, height, elev_conflict = None, None, True
            if mixed and height_offset:
                height_flags.append("mixedRiserHeightHeld")
        else:
            length, height = round(raw, 3), round(dz, 3)
            if raw < abs(dz) - 1e-6:
                length, elev_conflict = None, True
    elif height_offset is not None and floors is not None and (not floors or floor_h is not None):
        kind = "FIELD_INPUT" if floors else ("DWG_RECORDED" if recorded else "PLANAR")
        mixed = floors and len({d > 0 for d in signed_deltas if d}) > 1
        dz = sum(signed_deltas) * (floor_h or 0) + height_offset
        rise = floors * floor_h if mixed and not height_offset else abs(dz)
        recorded_unchanged = recorded and abs(horizontal - sum(planar for planar, _ in lengths)) > 0.01 + 1e-9
        if recorded_unchanged:
            rise = 0
        raw = horizontal + rise
        if any(unsure) or (mixed and height_offset):
            length, height, elev_conflict = None, None, True
            height_flags.append("riserDirectionUnknown" if any(unsure) else "mixedRiserHeightHeld")
        elif not raw <= F32_MAX / 2 or not abs(dz) <= F32_MAX / 2:
            length, height, elev_conflict = None, None, True
        else:
            length, height = round(raw, 3), round(dz, 3)
            if raw < abs(dz) - 1e-6:
                length, elev_conflict = None, True
    elif delta is not None:
        # 입상 구멍이 가리키는 방향과 LATS 높이 차의 방향이 어긋나면 어느 쪽도 고르지 않는다
        elev_conflict = bool(floors) and disagrees(delta)
        kind = "FIELD_INPUT" if vertical else ("DWG_RECORDED" if recorded else "PLANAR")
        # 도면 기록 길이는 이미 높이를 포함한 값일 수 있어 입상이 없으면 늘리지 않는다
        rise = abs(delta) if vertical or not recorded else 0
        raw = horizontal + rise
        length, height = (None, None) if elev_conflict else (round(raw, 3), round(delta, 3))
        # 배관은 두 끝의 높이 차보다 짧을 수 없다. 반올림 전 값으로 견주고 길이만 보류하며 고저차는 남긴다
        if length is not None and raw < abs(delta) - 1e-6:
            length, elev_conflict = None, True
    elif floors is None:
        kind, length, height = "FIELD_INPUT", None, None
    elif floors:
        kind = "FIELD_INPUT"
        length = None if floor_h is None else round(horizontal + floors * floor_h, 3)
        height = None if floor_h is None else round(sum(signed_deltas) * floor_h, 3)
        # 올라갔다 내려간 입상의 수직 이동이 LATS 끝점 높이 차보다 짧을 수 없다
        if mixed_delta is not None and floor_h is not None and floors * floor_h < abs(mixed_delta) - 1e-6:
            length, elev_conflict = None, True
    else:
        kind, length, height = ("DWG_RECORDED" if recorded else "PLANAR"), round(horizontal, 3), 0.0
    if mixed_delta is not None:
        height = round(mixed_delta, 3)
        if disagrees(mixed_delta):
            length, height, elev_conflict = None, None, True
    # 입상이 없거나 오르내린 층이 상쇄되어 두 끝이 같은 층인데 층 기준이 다르면 보류한다(고저차를 버렸어도)
    if reach == {0} and level_differs:
        length, height, elev_conflict = None, None, True
    evidence = pipes + companions
    symbols = set().union(*(_pipe_symbols(p) for p in evidence)) if evidence else set()
    conflict = len(symbols) > 1
    liquid = gas = symbol = None
    legend_conflict = False
    if len(symbols) == 1:
        ls, gs = next(iter(symbols))
        legend_conflict = any(s in legend and legend[s][0] is None for s in (ls, gs))
        # 범례 값이 충돌하는 기호는 숫자 관경이나 LATS 값이 함께 있어도 관경 충돌이다
        conflict |= legend_conflict
        liquid, gas, symbol = legend.get(ls, (None,))[0], legend.get(gs, (None,))[0], f"{ls}/{gs}"
    drawing = _drawing_diameters(evidence, symbols, legend)
    for side, current in enumerate((liquid, gas)):
        values = {d[side] for p in evidence for d in p.diameters if d[side] is not None}
        if current is not None:
            values.add(current)
        conflict |= len(values) > 1
        if values:
            if side == 0:
                liquid = next(iter(values))
            else:
                gas = next(iter(values))
    if conflict:
        liquid = gas = None
    elif not legend_conflict and (lats := _lats_diameter(evidence)) and all(cur in (None, v) for cur, v in zip((liquid, gas), lats)):
        liquid, gas = lats
    bends = 0
    for left, right in zip(path, path[1:]):
        a, b, w = g.edges[left]
        c, d, z = g.edges[right]
        if w[0] != "pipe" or z[0] != "pipe":
            continue
        mid = a if a in (c, d) else b
        if g.kind[mid] != "JOIN":
            continue
        pp, qq = reader.pipes[w[1]].points, reader.pipes[z[1]].points
        x, y = (pp[-2], pp[-1]) if mid == b else (pp[1], pp[0])
        u, v = (qq[0], qq[1]) if mid == c else (qq[-1], qq[-2])
        if not (pp[-2 if mid == b else 0][2] or qq[0 if mid == c else -2][2]):
            bends += elbows([(*x[:2], 0), (*y[:2], 0), (y[0] + v[0] - u[0], y[1] + v[1] - u[1], 0)])
    segment = {"lengthKind": kind, "lengthM": length, "elbowCount": sum(elbows(p.points) for p in pipes) + bends + RISER_ELBOWS * runs,
            "heightDiffM": height, "riserFloors": floors, "liquidMm": liquid, "gasMm": gas, "legendSymbol": symbol,
            "diameterConflict": conflict, "drawing": drawing, "pipes": [h for p in evidence for h in [p.handle, *p.duplicates]],
            "estimated": (["riserLength"] if floors and delta is None else []) + (["riserElbows"] if runs else []) + (["pairedPlanar"] if companions else []) + height_flags}
    if elev_conflict:
        segment["elevConflict"] = True
    for e in path:
        edge_kind, i = g.edges[e][2]
        if edge_kind != "pipe" or i not in g.module_feeds:
            continue
        fitting, feeds = g.module_feeds[i]
        measurements = [{"handle": p.handle, "lengthM": round(length_units(p.points) * scale, 3)}
                        for p in (reader.pipes[k] for k in (*feeds, i))]
        segment["outdoorAssembly"] = {"fitting": fitting, "feeds": measurements[:-1], "outlet": measurements[-1]}
        for k in feeds:
            p = reader.pipes[k]
            segment["pipes"].extend([p.handle, *p.duplicates])
        if reader.frames:
            for feed, k in zip(measurements, feeds):
                feed["points"] = [list(v) for v in geo.samples(reader.pipes[k].points)]
    if any(e in getattr(g, "unmeasured", ()) for e in path):
        segment.update(lengthM=None, lengthKind="FIELD_INPUT", connectionGap=True)
    if confirmed_offset:
        segment["estimated"].append("installationHeightHeld" if height is None else "installationHeightInput")
        if height is not None and segment["lengthM"] is None:
            segment["estimated"].append("installationLengthHeld")
        elif height is not None and recorded_unchanged:
            segment["estimated"].append("recordedLengthUnchanged")
    elif profile_dz is not None and height is not None and recorded_unchanged:
        segment["estimated"].append("recordedLengthUnchanged")
    return segment


def _elevations(g: _Graph, reader: _Reader, verts, seed) -> dict | None:
    """실외기, 실내기, 분기관 모두에 LATS 높이(종류가 맞는 것)가 있고 실외기가 0.0일 때만 {꼭짓점: (높이 m, 층 기준 m)}. 하나라도 어긋나면 None
    층 기준은 높이에서 설치 높이를 뺀 값이다. 같은 층의 장비끼리는 같다"""
    wanted = {"OUTDOOR": 6, "INDOOR": 3, "BRANCH": 5}
    found = {}
    for v in verts:
        if g.kind.get(v) in ("PASS", "JOIN"):
            continue
        # 구간 끝이 될 수 있는 꼭짓점은 모두 높이가 있어야 한다. 모르는 장비나 열린 끝이 있으면 쓰지 않는다
        data = reader.nodes[v[1]].xdata.get(VERLOC_KEY) if v[0] == "n" and g.kind.get(v) in wanted else None
        if not isinstance(data, tuple) or data[0] != wanted[g.kind[v]]:
            return None
        found[v] = (data[1], data[1] - data[2])
    # 구간마다 따로 기존 측정으로 돌아가면 누적 높이가 어긋나니 계통 전체를 돌린다
    heights = [h for h, _ in found.values()]
    if found and not max(heights) - min(heights) <= F32_MAX / 2:
        return None
    return found if found.get(seed, (None,))[0] == 0.0 else None


def _system(g: _Graph, reader: _Reader, seed, verts, edges, legend, marks, scale, floor_h, reuse, installations=None, floor_heights=None) -> dict:
    nodes_out, segments = [], []
    seed_node = reader.nodes[seed[1]]
    odu_mark = marks.get(seed[1], {})
    system = {"no": odu_mark.get(MARK_NO), "at": seed_node.at, "reuse": reuse, "indoor": 0,
              "odu": {"tag": odu_mark.get(MARK_NAME), "model": _model(odu_mark)}}
    graph = {"outdoor": {"model": system["odu"]["model"], "tag": system["odu"]["tag"], "targetKey": "odu"},
             "dvmSystemId": _owner(seed_node)}
    reason = _hold_reason(g, verts, edges)
    if reason is None:
        root, nodes_out, segments, depth = _tree(g, reader, seed, legend, marks, scale, floor_h,
                                                 _elevations(g, reader, verts, seed), installations, floor_heights)
        # 워커의 첫 자식이 깊이 0이고 출력기는 그것을 1단, 실내기 아래 방을 한 단 더 센다(shd_tree._build)
        if depth + 2 > MAX_DEPTH:
            reason, nodes_out, segments = "TOO_DEEP", [], []
        else:
            graph["root"] = root
    graph["nodes"] = nodes_out or [{"targetKey": "odu", "kind": g.kind[seed], "handle": seed_node.handle,
                                    "layer": seed_node.layer, "x": round(seed_node.at[0], 3), "y": round(seed_node.at[1], 3)}]
    graph["segments"] = segments
    if reason:
        graph["holdReason"] = reason
    system.update(graph=graph, reason=reason, indoor=sum(n["kind"] == "INDOOR" for n in nodes_out))
    return system


def _path_points(g: _Graph, reader: _Reader, end, path: list) -> list:
    """구간을 화면에 그릴 선. 시작에서 끝 순서의 도면 좌표이고 입상은 양쪽 배관 사이의 직선이 된다"""
    points, v = [], end
    for e in reversed(path):
        a, b, what = g.edges[e]
        if what[0] == "pipe":
            line = [[round(x, 3), round(y, 3)] for x, y in geo.samples(reader.pipes[what[1]].points)]
            points = (line if v == b else line[::-1]) + points
        v = g.other(e, v)
    return points


def _delta(elev, start, end):
    """두 꼭짓점의 LATS 높이 차(m). 높이가 없거나 차가 유한하지 않으면 None"""
    d = None if elev is None else elev[end][0] - elev[start][0]
    return d if d is not None and math.isfinite(d) else None


def _tree(g: _Graph, reader: _Reader, odu, legend, marks, scale, floor_h, elev=None, installations=None, floor_heights=None):
    """실외기에서 너비 우선으로 내려간다. 통과점은 구간 안으로 접는다. 분기관 자식은 실내기 먼저, 같은 종류는 x, y 순서"""
    def follow(start, e):
        path, v = [e], g.other(e, start)
        while g.kind[v] in ("PASS", "JOIN"):
            e = next(x for x in g.adj[v] if x != path[-1])
            path.append(e)
            v = g.other(e, v)
        return v, path

    def node_info(v, key):
        if v[0] != "n":
            x, y = g.at[v]
            return {"targetKey": key, "kind": g.kind[v], "handle": None, "layer": None, "x": x, "y": y}
        n = reader.nodes[v[1]]
        return {"targetKey": key, "kind": g.kind[v], "handle": n.handle, "layer": n.layer,
                **({"kindInferred": True} if v in g.inferred else {}),
                "x": round(n.at[0], 3), "y": round(n.at[1], 3)}

    nodes_out = [node_info(odu, "odu")]
    segments, idu_no, depth = [], 0, 0
    first = follow(odu, g.adj[odu][0])
    queue = deque([(odu, first, None, 0.0, 0)])
    root = None
    while queue:
        start, (v, path), parent, base_h, d = queue.popleft()
        depth = max(depth, d)
        seg_key = f"seg-{len(segments) + 1}"
        # 두 끝의 층 기준이 다르면(차가 유한하지 않아도) 입상 없는 구간은 LATS 높이를 믿을 수 없다
        level_differs = elev is not None and not abs(elev[v][1] - elev[start][1]) <= 1e-3 + 1e-9
        offset = None if installations is None or (elev is not None and not floor_heights) else installations[g.kind[v]] - installations[g.kind[start]]
        drawing_offset = None if elev is None or not floor_heights else (elev[v][0] - elev[v][1]) - (elev[start][0] - elev[start][1])
        metadata = cad_floor_view.segment_metadata(g, start, path)
        m = _measure(g, reader, start, path, legend, scale, floor_h, _delta(elev, start, v), level_differs, offset,
                     floor_heights, metadata, drawing_offset)
        drawing = m.pop("drawing")
        if g.kind[v] == "BRANCH" and v[0] == "n":
            drawing.update(_branch_spec(reader.nodes[v[1]]))
        height = None if base_h is None or m["heightDiffM"] is None else round(base_h + m["heightDiffM"], 3)
        if height is not None and not math.isfinite(height):
            height = None
        segments.append({"targetKey": seg_key, "from": parent["targetKey"] if parent else "odu",
                         "points": _path_points(g, reader, v, path), **m,
                         **metadata})
        node = {"type": "INDOOR" if g.kind[v] == "INDOOR" else "BRANCH", "segmentKey": seg_key,
                "pipe": {"real_m": m["lengthM"], "elbows": m["elbowCount"], "liquid_mm": m["liquidMm"], "gas_mm": m["gasMm"]},
                "height_diff_m": height, "drawing": drawing}
        if g.kind[v] == "INDOOR":
            idu_no += 1
            key = f"idu-{idu_no}"
            mark = marks.get(v[1], {})
            node.update(model=_model(mark), tag=mark.get(MARK_NAME), targetKey=key)
        else:
            key = f"branch-{sum(n['kind'] == 'BRANCH' for n in nodes_out) + 1}"
            node.update(targetKey=key, children=[])
            outs = [follow(v, e) for e in g.adj[v] if e != path[-1]]
            outs.sort(key=lambda o: (g.kind[o[0]] != "INDOOR", g.at[o[0]]))
            for o in outs:
                queue.append((v, o, node, height, d + 1))
        segments[-1]["to"] = key
        nodes_out.append(node_info(v, key))
        if parent is None:
            root = node
        else:
            parent["children"].append(node)
    return root, nodes_out, segments, depth


def _assign_keys(systems: list) -> None:
    """실외기 표기 번호로 `ODU-1`. 표기가 없으면 삽입점 x, y 순서로 `ODU-x1`. 이미 쓴 키면 `-2`, `-3`… 중 비어 있는 첫 값"""
    used: set = set()
    unnamed = 0
    for s in sorted(systems, key=lambda s: s["at"]):
        if s["no"]:
            base = f"ODU-{s['no']}"
        else:
            unnamed += 1
            base = f"ODU-x{unnamed}"
        key, n = base, 1
        while key in used:
            n += 1
            key = f"{base}-{n}"
        used.add(key)
        s["key"] = key
        s["graph"]["system_name"] = key
    systems.sort(key=lambda s: s["key"])


def _item(target, value, shd_required, hold=None, kind="CAD_VALUE", evidence=None) -> dict:
    """evidence: 값을 읽은 도면 객체의 위치. 없으면 근거 없이 저장한다"""
    return {"targetKey": target, "kind": kind, "status": "HELD" if hold else "PENDING", "holdCode": hold,
            "shdRequired": shd_required, "original": value, "evidence": evidence}


def _legend_item(symbol: str, mm, description) -> dict:
    value = {"valueType": "LEGEND", "symbol": symbol, "liquidMm": mm, "gasMm": mm, "model": None, "description": description}
    return _item(f"legend:{symbol}", value, False, None if mm is not None else "CAD_CONFLICT", kind="LEGEND")


def _finish_items(s: dict, insunits: str) -> None:
    key, graph = s["key"], s["graph"]
    odu = graph["outdoor"]
    unit = UNIT_NAME.get(int(insunits))
    located = {"unit": UNIT_TEXT.get(int(insunits), "unknown")}
    nodes = {n["targetKey"]: {**located, **{k: n[k] for k in ("handle", "layer", "x", "y")}}
             for n in graph["nodes"] if n["handle"]}
    layers = {p["handle"]: p["layer"] for p in graph["pipes"]}
    equip = {"valueType": "EQUIPMENT", "elementKind": "OUTDOOR_UNIT", "tag": odu["tag"], "model": odu["model"], "capacityKw": None}
    if s["reason"]:
        s["items"] = [_item(f"{key}:odu", equip, True, "CAD_" + s["reason"], evidence=nodes.get("odu"))]
        return
    items = [_item(f"{key}:odu", equip, True, None if odu["model"] else "CAD_UNREADABLE", evidence=nodes.get("odu"))]
    stack = [graph["root"]]
    while stack:
        n = stack.pop(0)
        if n["type"] == "INDOOR":
            value = {"valueType": "EQUIPMENT", "elementKind": "INDOOR_UNIT", "tag": n.get("tag"), "model": n.get("model"),
                     "capacityKw": None}
            items.append(_item(f"{key}:{n['targetKey']}", value, True, None if n.get("model") else "CAD_UNREADABLE",
                               evidence=nodes.get(n["targetKey"])))
        stack += n.get("children", [])
    for seg in graph["segments"]:
        t = f"{key}:{seg['targetKey']}"
        missing_h = ("CAD_CONFLICT" if seg.get("elevConflict") else "CAD_NO_RISER_FLOORS" if seg["riserFloors"] is None
                     else "NEEDS_FLOOR_HEIGHT")
        # 단위를 모르면 계산한 길이를 믿을 수 없다. 고저차는 층고로 계산해 도면 단위와 상관없다
        length_hold = missing_h if seg["lengthM"] is None else None if unit else "NEEDS_UNIT"
        if seg.get("connectionGap"):
            length_hold = "CAD_UNREADABLE"
        at = None
        if seg["pipes"] and seg["points"]:
            (x, y), handle = seg["points"][0], seg["pipes"][0]
            at = {**located, "handle": handle, "layer": layers.get(handle, ""), "x": x, "y": y}
        items.append(_item(f"{t}:length", {"valueType": "SEGMENT_LENGTH", "lengthKind": seg["lengthKind"],
                                           "lengthM": seg["lengthM"], "elbowCount": seg["elbowCount"]},
                           True, length_hold, evidence=at))
        items.append(_item(f"{t}:height", {"valueType": "SEGMENT_HEIGHT", "heightDiffM": seg["heightDiffM"]},
                           True, None if seg["heightDiffM"] is not None else missing_h, evidence=at))
        dia = {"valueType": "SEGMENT_DIAMETER", "liquidMm": seg["liquidMm"], "gasMm": seg["gasMm"], "legendSymbol": seg["legendSymbol"]}
        hold = "CAD_CONFLICT" if seg["diameterConflict"] else (
            "CAD_UNREADABLE" if s["reuse"] and (seg["liquidMm"] is None or seg["gasMm"] is None) else None)
        items.append(_item(f"{t}:diameter", dia, s["reuse"], hold, evidence=at))
    items.append(_item(f"{key}:unit", {"valueType": "DRAWING_UNIT", "unit": unit, "scale": None}, True,
                       None if unit else "CAD_UNREADABLE"))
    s["items"] = items
