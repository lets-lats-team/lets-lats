"""2D 미리보기의 건축 배경 선과 방 이름을 mm 좌표로 만든다. 블록은 계통 판독과 같은 규칙으로 편다."""
from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import defaultdict
from itertools import islice

from ezdxf.math import Matrix44, Vec3
from ezdxf.path import make_path

from . import cad_geometry as geo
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
HANGUL = re.compile(r"[가-힣]")
ARCH_TEXT_MAX = 20
ROOM_TEXT_MAX = 40


class BackgroundLimit(Exception):
    """처리 한도(원래 점 수, 시간)를 넘었다. 배경을 만들지 않는다"""


class _Collector:
    def __init__(self, doc, roles, mm_per_unit):
        self.doc, self.scale = doc, mm_per_unit
        self.role = role_map(doc, roles)
        self.deadline = time.monotonic() + TIME_LIMIT_S
        self.raw_points = 0
        self.paths: dict = {}          # 방향과 상관없는 같은 선 → [(x, y)] mm
        self.room_first: dict = {}
        self.room_other: dict = {}
        self.skipped = 0
        if {"ARCH_BACKGROUND", "ROOM_NAME"} & set(self.role.values()):       # 대상 역할이 없으면 모델 공간과 블록을 돌지 않는다
            self._visit(doc.modelspace(), Matrix44(), 0, "0")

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
        layer = inherited if e.dxf.layer == "0" else e.dxf.layer
        role = self.role.get(layer.casefold())
        if kind == "INSERT":
            for a in e.attribs:
                own = layer if a.dxf.layer == "0" else a.dxf.layer         # 속성은 자기 레이어로 역할을 정한다
                if not a.dxf.flags & 1 and self.role.get(own.casefold()) == "ROOM_NAME":     # 1 = 보이지 않는 속성
                    self._room(a, a.dxf.text, matrix, True)
            block = self.doc.blocks.get(e.dxf.name) if depth < MAX_NEST else None
            if block is not None:
                self._visit(block, e.matrix44() @ matrix, depth + 1, layer)
        elif role == "ARCH_BACKGROUND" and kind in LINE_KINDS:
            self._line(e, kind, matrix)
        elif role in ("ROOM_NAME", "ARCH_BACKGROUND") and kind in ("TEXT", "MTEXT"):
            text = e.dxf.text if kind == "TEXT" else " ".join(e.plain_text(split=True))
            self._room(e, text, matrix, role == "ROOM_NAME")

    def _line(self, e, kind, matrix):
        count = len(e) if kind in ("LWPOLYLINE", "POLYLINE") else len(e.control_points) + len(e.fit_points) if kind == "SPLINE" else 0
        if self.raw_points + count > MAX_RAW_POINTS:        # 큰 개체는 펼치기 전에 막는다
            raise BackgroundLimit(f"원래 점이 {MAX_RAW_POINTS}개를 넘음")
        k = self.scale
        if kind in ("LINE", "LWPOLYLINE", "POLYLINE") and not _curved(e, kind):
            pts = [(x * k, y * k) for x, y, _ in geo.polyline_points(e, matrix)[0]]
        else:      # 곡선은 변환한 뒤 최종 단위의 현 오차로 편다. 비균일 축척과 블록 확대가 그대로 반영된다
            pts = []
            for v in make_path(e).transform(matrix).flattening(CURVE_MM / k):      # 점을 세며 펴서 한도를 넘기 전에 멈춘다
                pts.append((v.x * k, v.y * k))
                if self.raw_points + len(pts) > MAX_RAW_POINTS:
                    raise BackgroundLimit(f"원래 점이 {MAX_RAW_POINTS}개를 넘음")
                if len(pts) % 4096 == 0:
                    self.check_time()
        if len(pts) < 2 or not math.isfinite(sum(x + y for x, y in pts)):       # nan이나 inf가 하나라도 있으면 합이 유한하지 않다
            return
        self.raw_points += len(pts)
        if self.raw_points > MAX_RAW_POINTS:
            raise BackgroundLimit(f"원래 점이 {MAX_RAW_POINTS}개를 넘음")
        key = _key(pts)
        if len(set(key)) > 1:          # 길이 0인 선은 버린다
            self.paths.setdefault(key, pts)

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
        x, y = round(at.x * self.scale, 1), round(at.y * self.scale, 1)
        if math.isfinite(x) and math.isfinite(y):
            (self.room_first if primary else self.room_other).setdefault((text, x, y), None)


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
    for pts in joined:
        collector.check_time()
        line = []
        for x, y in _rdp(pts, tol, collector.check_time):
            p = (round(x, 1), round(y, 1))
            if not line or line[-1] != p:
                line.append(p)
        if len(line) >= 2:
            out.setdefault(min(tuple(line), tuple(reversed(line))), line)
    return list(out.values())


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


def build(doc, roles: dict, mm_per_unit: float) -> dict | None:
    """배경이 없으면 None. 한도를 넘으면 BackgroundLimit"""
    c = _Collector(doc, roles, mm_per_unit)
    if c.skipped:
        log.warning("배경 개체 %d개를 읽지 못해 건너뜀", c.skipped)
    joined = _join(list(c.paths.values()), c.check_time) if c.paths else []
    tol = FIRST_TOLERANCE_MM
    lines = _simplify(joined, tol, c)
    while sum(map(len, lines)) > MAX_POINTS and tol < MAX_TOLERANCE_MM:
        tol *= 2
        lines = _simplify(joined, tol, c)
    lines = _drop_shortest(lines, MAX_POINTS, c.check_time)
    # 두 역할의 같은 글자와 같은 위치는 한 번만 센다. 방 이름 레이어가 먼저다
    rooms = [{"text": t, "x": x, "y": y} for t, x, y in [*c.room_first, *(k for k in c.room_other if k not in c.room_first)][:MAX_ROOMS]]
    result = _result(lines, rooms, tol)
    while result and len(to_json(result)) > MAX_BYTES:       # 방 이름을 끝에서부터 줄이고 선은 허용 오차, 짧은 선 순서로 줄인다
        if rooms:
            rooms = rooms[:len(rooms) // 2]
        elif tol < MAX_TOLERANCE_MM:
            tol *= 2
            lines = _drop_shortest(_simplify(joined, tol, c), MAX_POINTS, c.check_time)
        else:
            lines = _drop_shortest(lines, sum(map(len, lines)) * 9 // 10, c.check_time)
        result = _result(lines, rooms, tol)
    c.check_time()
    return result
