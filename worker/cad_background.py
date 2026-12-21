"""2D 미리보기의 건축 배경 선과 방 이름을 mm 좌표로 만든다. 블록은 계통 판독과 같은 규칙으로 편다."""
from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import defaultdict
from itertools import islice, pairwise

from ezdxf.math import (
    BoundingBox2d,
    Matrix44,
    Vec2,
    Vec3,
    is_axes_aligned_rectangle_2d,
    is_convex_polygon_2d,
    is_point_in_polygon_2d,
)
from ezdxf.math.clipping import TOLERANCE
from ezdxf.path import make_path
from ezdxf.xclip import (
    ACAD_INVERTEDCLIP_ROUNDTRIP,
    ACAD_INVERTEDCLIP_ROUNDTRIP_COMPARE,
    XClip,
    bbox_area,
    get_roundtrip_xrecord,
)

from . import cad_geometry as geo
from . import cad_sheets
from .cad_graph import MAX_NEST, role_map

log = logging.getLogger(__name__)

MAX_POINTS = 60_000            # 선 점 수 한도. 넘으면 허용 오차를 올린다
MAX_RAW_POINTS = 2_000_000     # 블록을 펴며 모은 원래 점 한도
MAX_BYTES = 4_000_000          # 직렬화한 JSON 한도. API 읽기 한도(5 MiB)보다 작게 둔다
TIME_LIMIT_S = 20.0
MAX_ROOMS = 3_000
FIRST_TOLERANCE_MM = 10.0
MAX_TOLERANCE_MM = 640.0
JOIN_MM = 0.1                  # 끝점이 이 안에서 만나면 이어 붙인다
CURVE_MM = 2.0                 # 곡선을 펴는 현 오차(최종 mm 기준)
LINE_KINDS = ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "SPLINE", "ELLIPSE")
DIAGRAM_ROLES = {"REFRIGERANT_PIPE", "UNIT_LABEL", "BRANCH_FITTING", "ANNOTATION", "PIPE_TAG"}
HANGUL = re.compile(r"[가-힣]")
ARCH_TEXT_MAX = 20
ROOM_TEXT_MAX = 40


class BackgroundLimit(Exception):
    """처리 한도(원래 점 수, 시간)를 넘었다. 배경을 만들지 않는다"""


def _coordinate_tolerance(a: Vec2, b: Vec2) -> float:
    magnitude = max(abs(a.x), abs(a.y), abs(b.x), abs(b.y))
    return max(TOLERANCE, 8 * math.ulp(magnitude))


class _PolygonClip:
    def __init__(self, vertices: list[Vec2], *, inverted: bool = False):
        self.inverted = inverted
        self.origin = vertices[0]
        self.vertices = [vertex - self.origin for vertex in vertices]
        self.bounds = BoundingBox2d(vertices)
        self.tolerance = _coordinate_tolerance(self.bounds.extmin, self.bounds.extmax)
        self.outline = [*vertices, vertices[0]]
        self.rectangle = None
        if not inverted and is_axes_aligned_rectangle_2d(vertices) and all(
            a.x == b.x or a.y == b.y for a, b in pairwise(self.outline)
        ):
            self.rectangle = BoundingBox2d((self.bounds.extmin, self.bounds.extmax))
        self.bounds.grow(self.tolerance)
        self.edges = []
        for start, end in pairwise(self.outline):
            length = start.distance(end)
            if length:
                self.edges.append((start, (end - start) / length, length))
        self.can_simplify = not inverted and is_convex_polygon_2d(self.vertices, epsilon=0)

    def is_completely_inside(self, bounds: BoundingBox2d) -> bool:
        if self.inverted:
            return not self.bounds.has_overlap(bounds)
        return self.rectangle is not None and self.rectangle.contains(bounds)

    def clip_point(self, point: Vec2, *, tolerance: float | None = None) -> Vec2 | None:
        if tolerance is None:
            if not self.bounds.inside(point):
                return point if self.inverted else None
            tolerance = self.tolerance
        position = is_point_in_polygon_2d(point - self.origin, self.vertices)
        if position == 0 or (position > 0) != self.inverted:
            return point
        # 회전 오차로 경계 위 점이 안쪽 또는 바깥쪽으로 분류될 수 있다.
        distance = geo.outline_distance(point, [self.outline], closed=False)
        return point if distance <= tolerance else None

    def clip_line(self, start: Vec2, end: Vec2) -> list[tuple[Vec2, Vec2]]:
        bounds = BoundingBox2d((start, end))
        if self.is_completely_inside(bounds):
            return [(start, end)]
        if start == end:
            return []
        tolerance = max(self.tolerance, _coordinate_tolerance(start, end))
        if tolerance > self.tolerance:
            bounds.grow(tolerance - self.tolerance)
        if not self.bounds.has_overlap(bounds):
            return []
        delta = end - start
        cuts = {0.0, 1.0}
        # 경계 변을 기준으로 수직 거리를 재면 짧은 선분도 안정적으로 나눌 수 있다.
        for origin, direction, length in self.edges:
            offset = start - origin
            from_edge = direction.det(offset)
            to_edge = direction.det(end - origin)
            along = direction.dot(offset)
            advance = direction.dot(delta)
            if max(abs(from_edge), abs(to_edge)) <= tolerance:
                if advance:
                    cuts.update((-along / advance, (length - along) / advance))
            elif (from_edge > 0) != (to_edge > 0):
                cut = from_edge / (from_edge - to_edge)
                crossing = along + cut * advance
                if -tolerance <= crossing <= length + tolerance:
                    cuts.add(cut)

        visible = []
        for a, b in pairwise(sorted(cut for cut in cuts if 0 <= cut <= 1)):
            if self.clip_point(start.lerp(end, (a + b) / 2), tolerance=tolerance) is None:
                continue
            if visible and visible[-1][1] == a:
                visible[-1] = (visible[-1][0], b)
            else:
                visible.append((a, b))
        return [
            (start if a == 0 else start.lerp(end, a), end if b == 1 else start.lerp(end, b))
            for a, b in visible
        ]


class _Collector:
    def __init__(self, doc, roles, mm_per_unit, frames=(), diagram_frames=(), block_bounds=None):
        self.doc, self.scale = doc, mm_per_unit
        self.straight_only = None
        self.dense = False
        self.frames = [tuple(v * mm_per_unit for v in box) for box in frames]
        self.diagram_frames = [tuple(v * mm_per_unit for v in box) for box in diagram_frames]
        self.block_bounds = ({} if block_bounds is None else block_bounds) if self.frames or self.diagram_frames else None
        self.role = role_map(doc, roles)
        self.clipping: tuple[_PolygonClip, ...] = ()
        self.deadline = time.monotonic() + TIME_LIMIT_S
        self.raw_points = 0
        self.paths: dict[tuple[int, tuple[_PolygonClip, ...]], dict] = {}     # 역할 우선순위와 잘림 경계마다 같은 선을 모은다
        self.frame_straights = defaultdict(int)
        self.room_first: dict = {}
        self.room_other: dict = {}
        self.skipped = 0
        arch_roles = {"ARCH_BACKGROUND", "ROOM_NAME"} & set(self.role.values())
        if self.diagram_frames:
            self._visit_diagram()
        elif arch_roles or "LATS_BOUNDARY" in doc.appids:
            # 대형 도면에서는 실제로 보이는 직선을 먼저 모아 점 한도를 채울지 확인한다.
            large = "ARCH_BACKGROUND" in arch_roles and len(doc.entitydb) > MAX_POINTS
            if large:
                self.straight_only = True
            self._visit(doc.modelspace(), Matrix44(), 0, "0")
            if large:
                self.dense = sum(len(group) for group in self.paths.values()) > MAX_POINTS
                sparse = self.frames
                if self.dense:
                    share = MAX_POINTS // max(1, len(self.frames))
                    sparse = [frame for frame in self.frames if self.frame_straights[frame] * 2 < share]
                if not self.dense or sparse:
                    self.straight_only = False
                    original_frames = self.frames
                    self.frames = sparse
                    try:
                        self._visit(doc.modelspace(), Matrix44(), 0, "0")
                    finally:
                        self.frames = original_frames

    def _visit_diagram(self):
        # 직접 그린 냉매 배관과 근거를 먼저 읽고 블록은 한 번만 순회한다.
        modelspace = self.doc.modelspace()
        deadline = self.deadline
        self.deadline -= TIME_LIMIT_S / 10
        try:
            for inserts in (False, True):
                for evidence in (True, False):
                    entities = (e for e in modelspace if (e.dxftype() == "INSERT") == inserts
                                and (self.role.get(getattr(e.dxf, "layer", "0").casefold()) in DIAGRAM_ROLES) == evidence)
                    self._visit(entities, Matrix44(), 0, "0")
            self.dense = sum(len(path) for group in self.paths.values() for path in group.values()) >= MAX_POINTS
        except BackgroundLimit as error:
            if not self.paths:
                raise
            self.dense = True
            log.warning("계통도 배경을 수집한 선으로 간략히 보존: %s", error)
        finally:
            self.deadline = deadline

    def check_time(self):
        if time.monotonic() > self.deadline:
            raise BackgroundLimit(f"배경 만들기가 {TIME_LIMIT_S:g}초를 넘음")

    def _visit(self, entities, matrix, depth, inherited):
        for e in entities:
            self.check_time()
            try:
                self._entity(e, matrix, depth, inherited)
            except BackgroundLimit:
                raise
            except Exception:  # noqa: BLE001 - 읽지 못한 개체 하나가 배경 전체를 막지 않는다
                self.skipped += 1

    def _entity(self, e, matrix, depth, inherited):
        kind = e.dxftype()
        if self.straight_only is False and kind in ("LINE", "TEXT", "MTEXT"):
            return
        layer = inherited if e.dxf.layer == "0" else e.dxf.layer
        role = self.role.get(layer.casefold())
        if kind == "INSERT":
            self._insert(e, matrix, depth, layer)
        elif role == "ARCH_BACKGROUND" and kind in LINE_KINDS:
            self._line(e, kind, matrix)
        elif role in (None, "UNKNOWN") and kind in ("LWPOLYLINE", "POLYLINE") and e.is_closed and e.has_xdata("LATS_BOUNDARY"):
            # LATS의 방 경계는 레이어 이름과 별개로 원본 속성의 첫 값 2로 구분된다.
            ints = [v for code, v in e.get_xdata("LATS_BOUNDARY") if code == 1070]
            if len(ints) == 2 and ints[0] == 2 and ints[1] > 0:
                self._line(e, kind, matrix)
        elif self.diagram_frames and role in DIAGRAM_ROLES and kind in LINE_KINDS:
            priority = 2 if role in ("REFRIGERANT_PIPE", "BRANCH_FITTING") else 1
            self._line(e, kind, matrix, self.diagram_frames, priority)
        elif role in ("ROOM_NAME", "ARCH_BACKGROUND") and kind in ("TEXT", "MTEXT"):
            text = e.dxf.text if kind == "TEXT" else " ".join(e.plain_text(split=True))
            self._room(e, text, matrix, role == "ROOM_NAME")

    def _insert(self, e, matrix, depth, layer):
        for a in (e.attribs if self.straight_only is not False else ()):     # 속성은 부모 공간에 있어 부모 경계만 적용한다.
            own = layer if a.dxf.layer == "0" else a.dxf.layer
            if not a.dxf.flags & 1 and self.role.get(own.casefold()) == "ROOM_NAME":     # 1 = 보이지 않는 속성
                self._room(a, a.dxf.text, matrix, True)
        block = self.doc.blocks.get(e.dxf.name) if depth < MAX_NEST else None
        if block is None:
            return
        block_matrix = e.matrix44() @ matrix
        shape = _clip_shape(XClip(e), block_matrix, self.scale)
        if self.block_bounds is not None:
            bounds = None
            if shape is not None and not shape.inverted:
                # 보이는 잘림 경계가 있으면 블록 전체의 범위를 계산할 필요가 없다.
                a, b = shape.bounds.extmin, shape.bounds.extmax
                bounds = (a.x, a.y, b.x, b.y)
            else:
                name = e.dxf.name
                if name not in self.block_bounds:
                    try:
                        self.block_bounds[name] = cad_sheets._local_bounds(block.block_record, block, None).cube_vertices()
                    except Exception:
                        self.block_bounds[name] = None
                corners = self.block_bounds[name]
                if corners is not None:
                    points = [(p.x*self.scale, p.y*self.scale) for p in block_matrix.transform_vertices(corners)]
                    if all(math.isfinite(x) and math.isfinite(y) for x, y in points):
                        bounds = geo.box(points)
            if bounds is not None and not any(geo.box_gap(bounds, frame) == 0 for frame in self.frames + self.diagram_frames):
                return
        clipping = self.clipping
        if shape is not None:
            self.clipping += (shape,)
        try:
            self._visit(block, block_matrix, depth + 1, layer)
        finally:
            self.clipping = clipping

    def _line(self, e, kind, matrix, frames=None, priority=0):
        allowed = self.frames + self.diagram_frames if frames is None else frames
        straight = kind in ("LINE", "LWPOLYLINE", "POLYLINE") and not _curved(e, kind)
        if self.straight_only is not None and straight != self.straight_only:
            return
        count = len(e) if kind in ("LWPOLYLINE", "POLYLINE") else len(e.control_points) + len(e.fit_points) if kind == "SPLINE" else 0
        if count > MAX_RAW_POINTS or (not allowed and self.raw_points + count > MAX_RAW_POINTS):
            raise BackgroundLimit(f"원래 점이 {MAX_RAW_POINTS}개를 넘음")
        k = self.scale
        if straight:
            pts = [(x * k, y * k) for x, y, _ in geo.polyline_points(e, matrix)[0]]
        else:      # 곡선은 변환한 뒤 최종 단위의 현 오차로 편다. 비균일 축척과 블록 확대가 그대로 반영된다
            if allowed and kind in ("ARC", "CIRCLE"):
                # 호 전체를 포함하는 원의 변환 범위로 곡선 전개 전에 영역 밖 도형을 제외한다.
                ocs = e.ocs()
                center = matrix.transform(ocs.to_wcs(e.dxf.center)) * k
                ux, uy = matrix.transform_direction(ocs.ux), matrix.transform_direction(ocs.uy)
                radius = abs(e.dxf.radius) * k
                dx = radius * math.hypot(ux.x, uy.x)
                dy = radius * math.hypot(ux.y, uy.y)
                pad = max(TOLERANCE, 8 * math.ulp(max(abs(center.x) + dx, abs(center.y) + dy)))
                bounds = (center.x - dx - pad, center.y - dy - pad, center.x + dx + pad, center.y + dy + pad)
                if all(math.isfinite(v) for v in bounds) and not any(geo.box_gap(bounds, frame) == 0 for frame in allowed):
                    return
            path = make_path(e).transform(matrix)
            if allowed:
                vertices = path.control_vertices()
                if not vertices:
                    return
                bounds = geo.box([(v.x*k, v.y*k) for v in vertices])
                if not any(geo.box_gap(bounds, frame) == 0 for frame in allowed):
                    return
            pts = []
            curve_tolerance = FIRST_TOLERANCE_MM if self.dense else CURVE_MM
            for v in path.flattening(curve_tolerance / k):      # 점을 세며 펴서 한도를 넘기 전에 멈춘다
                pts.append((v.x * k, v.y * k))
                if self.raw_points + len(pts) > MAX_RAW_POINTS:
                    raise BackgroundLimit(f"원래 점이 {MAX_RAW_POINTS}개를 넘음")
                if len(pts) % 4096 == 0:
                    self.check_time()
        if len(pts) < 2 or not math.isfinite(sum(x + y for x, y in pts)):       # nan이나 inf가 하나라도 있으면 합이 유한하지 않다
            return
        if allowed:
            bounds = geo.box(pts)
            if not any(geo.box_gap(bounds, frame) == 0 for frame in allowed):
                return
        self.raw_points += len(pts)
        if self.raw_points > MAX_RAW_POINTS:
            raise BackgroundLimit(f"원래 점이 {MAX_RAW_POINTS}개를 넘음")
        paths = _clip_paths(pts, self.clipping, self.check_time) if self.clipping else (pts,)
        for path in paths:
            frame = None
            if allowed:
                bounds = geo.box(path)
                if self.straight_only is True:
                    frame = next((box for box in allowed if cad_sheets.contains_box([box], bounds)), None)
                    if frame is None:
                        continue
                elif not cad_sheets.contains_box(allowed, bounds):
                    continue
            key = _key(path)
            if len(set(key)) > 1:          # 길이 0인 선은 버린다
                group = self.paths.setdefault((priority, self.clipping), {})
                if key not in group:
                    group[key] = path
                    if frame is not None and self.straight_only is True:
                        self.frame_straights[frame] += 1

    def _room(self, e, text, matrix, primary):
        text = " ".join(text.split())
        if not text or (not primary and (len(text) > ARCH_TEXT_MAX or not HANGUL.search(text))):
            return
        text = text[:ROOM_TEXT_MAX]
        if e.dxftype() == "MTEXT":
            at = Vec3(e.dxf.insert)
        else:       # FIT, ALIGNED는 두 점의 가운데에 놓이고 나머지 정렬은 정렬점을 쓴다
            _, p1, p2 = e.get_placement()
            at = e.ocs().to_wcs(p1 if p2 is None else (p1 + p2) / 2)
        at = matrix.transform(at)
        x, y = at.x * self.scale, at.y * self.scale
        if not (math.isfinite(x) and math.isfinite(y)):
            return
        allowed = self.frames or self.diagram_frames
        if allowed and not cad_sheets.contains(allowed, x, y):
            return
        if self.clipping:
            point = Vec2(x, y)
            if any(shape.clip_point(point) is None for shape in reversed(self.clipping)):
                return
        (self.room_first if primary else self.room_other).setdefault((text, round(x, 1), round(y, 1)), None)


def _clip_shape(clip, matrix, scale) -> _PolygonClip | None:
    spatial = clip.get_spatial_filter()
    if spatial is None or not clip.is_clipping_enabled:
        return None
    inverse = spatial.inverse_insert_matrix
    scaled = matrix @ Matrix44.scale(scale)
    vertices = _clip_vertices(spatial.boundary_vertices, inverse, scaled)
    record = get_roundtrip_xrecord(spatial)
    if record is not None and record.has_section(ACAD_INVERTEDCLIP_ROUNDTRIP):
        try:
            tags = record.get_section(ACAD_INVERTEDCLIP_ROUNDTRIP)
            saved = Vec3.tuple(tag.value for tag in tags if tag.code == 10)
        except (IndexError, TypeError, ValueError):
            return None
        inner = _clip_vertices(saved, inverse, scaled)
        if not inner:
            return None
        # 경계가 바뀌어 저장된 파일은 더 작은 쪽을 쓴다. 상자가 같으면 저장된 숨김 경계를 유지한다.
        if vertices and bbox_area(vertices) < bbox_area(inner):
            inner = vertices
        return _PolygonClip(inner, inverted=True)
    if record is not None and record.has_section(ACAD_INVERTEDCLIP_ROUNDTRIP_COMPARE):
        return None
    return _PolygonClip(vertices) if vertices else None


def _clip_vertices(vertices, inverse, scaled) -> list[Vec2]:
    # 대각점 두 개는 경계를 저장한 좌표계에서 사각형을 이룬다.
    if len(vertices) == 2:
        if not all(math.isfinite(p.x) and math.isfinite(p.y) for p in vertices):
            return []
        rectangle = BoundingBox2d(vertices).rect_vertices()
        first = vertices[0]
        vertices = [Vec3(p.x, p.y, first.z) for p in rectangle] if isinstance(first, Vec3) else rectangle
    if len(vertices) < 3:
        return []
    block = Vec2.tuple(inverse.transform_vertices(vertices))
    points = Vec2.list(scaled.transform_vertices(block))
    if points[0].isclose(points[-1], rel_tol=0.0, abs_tol=TOLERANCE):
        points.pop()
    if len(points) < 3 or not all(math.isfinite(p.x) and math.isfinite(p.y) for p in points):
        return []
    origin = points[0]
    area = sum((a - origin).det(b - origin) for a, b in pairwise(points))
    bounds = BoundingBox2d(points)
    span = max(bounds.size)
    area_tolerance = _coordinate_tolerance(bounds.extmin, bounds.extmax) * span
    return points if math.isfinite(area) and abs(area) > area_tolerance else []


def _clip_paths(pts, clipping, check):
    paths = (Vec2.list(pts),)
    for shape in reversed(clipping):
        paths = [part for path in paths for part in _clip_polyline(path, shape, check)]
        if not paths:
            break
    return [[(point.x, point.y) for point in path] for path in paths]


def _clip_polyline(pts, shape, check):
    if len(pts) == 2:
        yield from shape.clip_line(*pts)
        return
    bounds = BoundingBox2d(pts)
    if shape.is_completely_inside(bounds):
        yield pts
        return
    bounds.grow(_coordinate_tolerance(bounds.extmin, bounds.extmax))
    if not shape.bounds.has_overlap(bounds):
        return
    part = []
    for start, end in pairwise(pts):
        check()
        for a, b in shape.clip_line(start, end):
            if part and part[-1] == a:
                part.append(b)
            else:
                if part:
                    yield part
                part = [a, b]
    if part:
        yield part


def _curved(e, kind) -> bool:
    if kind == "LWPOLYLINE":
        return any(b for *_, b in e.get_points("xyb"))
    if kind == "POLYLINE":
        return any(v.dxf.bulge for v in e.vertices)
    return False


def _key(pts):
    """펴고 난 뒤의 점 열을 0.1 mm로 반올림해 방향과 상관없는 한 키로 만든다"""
    if len(pts) == 2:           # 대부분인 직선 한 개
        a, b = (round(pts[0][0] * 10), round(pts[0][1] * 10)), (round(pts[1][0] * 10), round(pts[1][1] * 10))
        return (a, b) if a <= b else (b, a)
    seq = tuple((round(x * 10), round(y * 10)) for x, y in pts)
    return min(seq, seq[::-1])


def _join(paths, check):
    """끝점이 0.1 mm 안에서 정확히 둘만 만나는 선끼리 잇는다. 셋 이상 만나는 분기점에서는 끊는다.
    닫힌 선도 두 끝점이 모두 분기점 수에 들어간다"""
    ends = [((i, e), p[0] if e == 0 else p[-1]) for i, p in enumerate(paths) for e in (0, 1)]
    grid = defaultdict(list)
    for ref, (x, y) in ends:
        grid[math.floor(x / JOIN_MM), math.floor(y / JOIN_MM)].append((ref, (x, y)))
    near = {}
    for ref, (x, y) in ends:
        check()
        cx, cy = math.floor(x / JOIN_MM), math.floor(y / JOIN_MM)
        near[ref] = list(islice((r for dx in (-1, 0, 1) for dy in (-1, 0, 1) for r, q in grid.get((cx + dx, cy + dy), ())
                                 if r != ref and math.dist((x, y), q) <= JOIN_MM), 2))       # 둘이면 분기점이라 더 찾지 않는다
    partner = {ref: found[0] for ref, found in near.items()
               if len(found) == 1 and found[0][0] != ref[0] and near[found[0]] == [ref]}
    seen, joined = set(), []

    def chain(i, enter):
        pts = []
        while i not in seen:
            check()
            seen.add(i)
            if pts:
                pts.pop()       # 이어지는 끝점은 한 번만 넣는다
            pts.extend(paths[i] if enter == 0 else reversed(paths[i]))
            nxt = partner.get((i, 1 - enter))
            if nxt is None:
                break
            i, enter = nxt
        joined.append(pts)

    for i in range(len(paths)):
        for end in (0, 1):
            if i not in seen and (i, end) not in partner:
                chain(i, end)
    for i in range(len(paths)):        # 끝이 없는 고리
        if i not in seen:
            chain(i, 0)
    return joined


def _rdp(pts, tol, check):
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        check()
        lo, hi = stack.pop()
        (ax, ay), (bx, by) = pts[lo], pts[hi]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        far, far_i = -1.0, lo
        for i in range(lo + 1, hi):
            px, py = pts[i]
            t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))   # 선분까지의 거리
            d = math.hypot(px - ax - t * dx, py - ay - t * dy)
            if d > far:
                far, far_i = d, i
        if far > tol:
            keep[far_i] = True
            stack += [(lo, far_i), (far_i, hi)]
    return [p for p, k in zip(pts, keep) if k]


def _simplify(joined, tol, collector):
    """폴리라인마다 줄이고 0.1 mm로 반올림한다. 같은 선은 한 번만 넣는다"""
    out = {}
    for pts, can_simplify, priority in joined:
        collector.check_time()
        line = []
        local_tol = JOIN_MM if priority == 2 else FIRST_TOLERANCE_MM if priority else tol
        points = _rdp(pts, local_tol, collector.check_time) if can_simplify and len(pts) > 2 else pts
        if (collector.frames or collector.diagram_frames) and len(points) == 2 and len(pts) > 2 and math.dist(*points) < 0.1:
            # 작은 닫힌 선은 크기에 맞는 오차로 다시 줄여 모양을 보존한다.
            extent = max(math.dist(pts[0], p) for p in pts)
            points = _rdp(pts, min(FIRST_TOLERANCE_MM, extent / 4), collector.check_time)
        for x, y in points:
            p = (round(x, 1), round(y, 1))
            if not line or line[-1] != p:
                line.append(p)
        if len(line) >= 2:
            out.setdefault(min(tuple(line), tuple(reversed(line))), (priority, line))
    groups = [[], [], []]
    for priority, line in out.values():
        groups[2 - priority].append(line)
    return groups


def _drop_shortest(lines, limit, check):
    """점이 limit개를 넘으면 짧은 폴리라인부터 뺀다"""
    total = sum(map(len, lines))
    if total <= limit:
        return lines

    def length(line):
        return sum(math.dist(a, b) for a, b in zip(line, line[1:]))

    lines = sorted(lines, key=length)
    cut = 0
    while total > limit:
        check()
        total -= len(lines[cut])
        cut += 1
    return lines[cut:]


def _limit_lines(lines, limit, check, frames=()):
    if sum(map(len, lines)) <= limit:
        return lines
    if limit < 2:
        return []
    groups = defaultdict(list)
    if frames:
        for line in lines:
            check()
            bounds = geo.box(line)
            frame = next((i for i, box in enumerate(frames) if cad_sheets.contains_box([box], bounds)), -1)
            groups[frame].append(line)
    else:
        groups[-1] = lines

    def split(group, share):
        # 긴 선은 새 좌표를 만들지 않고 이어진 원래 점 열로 나눈다.
        parts = []
        for line in group:
            if len(line) <= share:
                parts.append(line)
            else:
                parts.extend(line[i:i+share] for i in range(0, len(line)-1, share-1))
        return parts

    result, remaining = [], []
    ordered = sorted(groups.values(), key=lambda group: sum(map(len, group)))
    for i, group in enumerate(ordered):
        share = limit // (len(ordered)-i)
        if share < 2:
            remaining.extend(group)
            continue
        candidates = split(group, share)
        kept = _drop_shortest(candidates, share, check)
        selected = {id(line) for line in kept}
        remaining.extend(line for line in candidates if id(line) not in selected)
        result.extend(kept)
        limit -= sum(map(len, kept))
    if remaining and limit >= 2:
        result.extend(_drop_shortest(split(remaining, limit), limit, check))
    return result


def _limit_groups(groups, limit, check, frames=()):
    kept = []
    for group in groups:
        lines = _limit_lines(group, limit, check, frames)
        kept.append(lines)
        limit -= sum(map(len, lines))
    return kept


def _all_lines(groups):
    return [line for group in groups for line in group]


def _result(lines, rooms, tol):
    xs = [p[0] for line in lines for p in line] + [r["x"] for r in rooms]
    ys = [p[1] for line in lines for p in line] + [r["y"] for r in rooms]
    if not xs:
        return None
    return {"bounds": {"minX": min(xs), "minY": min(ys), "maxX": max(xs), "maxY": max(ys)},
            "polylines": [{"points": [list(p) for p in line]} for line in lines], "rooms": rooms,
            "simplifiedToleranceMm": tol}


def to_json(background: dict) -> bytes:
    return json.dumps(background, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _build(doc, roles: dict, mm_per_unit: float, frames=(), diagram_frames=(), block_bounds=None, evidence_groups=None) -> dict | None:
    """배경이 없으면 None. 한도를 넘으면 BackgroundLimit"""
    c = _Collector(doc, roles, mm_per_unit, frames, diagram_frames, block_bounds)
    if c.skipped:
        log.warning("배경 개체 %d개를 읽지 못해 건너뜀", c.skipped)
    dense = c.dense or sum(len(group) for group in c.paths.values()) > MAX_POINTS
    allowed = c.frames or c.diagram_frames
    joined = []
    for (priority, clipping), group in sorted(c.paths.items(), key=lambda item: -item[0][0]):
        # 오목하거나 반전된 경계에서는 점을 이동하거나 빼면 숨긴 곳을 가로지를 수 있다.
        can_simplify = all(shape.can_simplify for shape in clipping)
        paths = _join(list(group.values()), c.check_time) if can_simplify and not dense else group.values()
        joined.extend((path, can_simplify, priority) for path in paths)
    tol = MAX_TOLERANCE_MM if dense and sum(len(path) for path, _, _ in joined) >= MAX_POINTS else FIRST_TOLERANCE_MM
    groups = _simplify(joined, tol, c)
    while sum(map(len, _all_lines(groups))) > MAX_POINTS and tol < MAX_TOLERANCE_MM:
        tol *= 2
        groups = _simplify(joined, tol, c)
    groups = _limit_groups(groups, MAX_POINTS, c.check_time, allowed)
    # 두 역할의 같은 글자와 같은 위치는 한 번만 센다. 방 이름 레이어가 먼저다
    rooms = [{"text": t, "x": x, "y": y} for t, x, y in [*c.room_first, *(k for k in c.room_other if k not in c.room_first)][:MAX_ROOMS]]
    result = _result(_all_lines(groups), rooms, tol)
    while result and len(to_json(result)) > MAX_BYTES:       # 방 이름을 끝에서부터 줄이고 선은 허용 오차, 짧은 선 순서로 줄인다
        if rooms:
            rooms = rooms[:len(rooms) // 2]
        elif tol < MAX_TOLERANCE_MM:
            tol *= 2
            groups = _limit_groups(_simplify(joined, tol, c), MAX_POINTS, c.check_time, allowed)
        else:
            groups = _limit_groups(groups, sum(map(len, _all_lines(groups))) * 9 // 10, c.check_time, allowed)
        result = _result(_all_lines(groups), rooms, tol)
    c.check_time()
    if evidence_groups is not None:
        evidence_groups.extend(groups)
    return result


def build(doc, roles: dict, mm_per_unit: float, frames=(), diagram_frames=()) -> dict | None:
    if not diagram_frames:
        return _build(doc, roles, mm_per_unit, frames)
    # 계통도 근거를 평면 배경 한도와 독립적으로 보존하고 블록 원본 범위는 함께 쓴다.
    block_bounds = {}
    source_groups = []
    try:
        evidence = _build(doc, roles, mm_per_unit, diagram_frames=diagram_frames, block_bounds=block_bounds, evidence_groups=source_groups)
    except BackgroundLimit as error:
        log.warning("계통도 배경 한도 초과: %s", error)
        evidence = None
    try:
        plan = _build(doc, roles, mm_per_unit, frames, block_bounds=block_bounds)
    except BackgroundLimit as error:
        if not evidence:
            raise
        log.warning("평면 배경 한도 초과로 계통도 근거 보존: %s", error)
        return evidence
    if not plan or not evidence:
        return evidence or plan
    plan_lines = [row["points"] for row in plan["polylines"]]
    source_frames = [tuple(v*mm_per_unit for v in box) for box in diagram_frames]
    plan_frames = [tuple(v*mm_per_unit for v in box) for box in frames]
    source_limit = MAX_POINTS - min(MAX_POINTS // 2, sum(map(len, plan_lines)))
    source_groups = _limit_groups(source_groups, source_limit, lambda: None, source_frames)
    source_lines = _all_lines(source_groups)
    plan_lines = _limit_lines(plan_lines, MAX_POINTS-sum(map(len, source_lines)), lambda: None, plan_frames)
    source_rooms = evidence["rooms"][:MAX_ROOMS-min(MAX_ROOMS//2, len(plan["rooms"]))]
    plan_rooms = plan["rooms"][:MAX_ROOMS-len(source_rooms)]
    while True:
        result = _result(source_lines+plan_lines, source_rooms+plan_rooms,
                         max(evidence["simplifiedToleranceMm"], plan["simplifiedToleranceMm"]))
        if len(to_json(result)) <= MAX_BYTES:
            return result
        if plan_rooms or source_rooms:
            plan_rooms = plan_rooms[:len(plan_rooms)//2]
            source_rooms = source_rooms[:len(source_rooms)//2]
        elif plan_lines or source_lines:
            plan_lines = _limit_lines(plan_lines, sum(map(len, plan_lines))*9//10, lambda: None, plan_frames)
            source_groups = _limit_groups(source_groups, sum(map(len, source_lines))*9//10, lambda: None, source_frames)
            source_lines = _all_lines(source_groups)
        else:
            return None
