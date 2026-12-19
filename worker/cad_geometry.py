"""배관 끝에서 검사할 도형과 접속 위치를 세계 좌표로 찾는다."""
from __future__ import annotations

import math
import re
from collections import defaultdict

from ezdxf.math import Vec3


def display_name(name):
    try:
        return name.encode("utf8", "surrogateescape").decode("cp949") if not name.isascii() and any(
            0xDC80 <= ord(c) <= 0xDCFF for c in name) else name
    except UnicodeError:
        return name.encode("utf8", "replace").decode()


def unit_kinds(name):
    name = display_name(name).upper()
    return {kind for kind, pattern in (("OUTDOOR", r"실외기|OUTDOOR|(?<![A-Z])ODU(?![A-Z])"),
                                       ("INDOOR", r"실내기|INDOOR|(?<![A-Z])IDU(?![A-Z])"))
            if re.search(pattern, name)}


def equipment_support(name):
    name = display_name(name).upper()
    return bool(re.search(r"(?:실외기|OUTDOOR|ODU).*(?:가대|기초|받침대|SUPPORT|BASE)",name))


# 분기관, 밸브, 환기 부품도 2WAY, 4WAY 이름을 쓰므로 이런 낱말이 들면 실내기 형식으로 보지 않는다
_NOT_INDOOR = re.compile("SPLT|SPLITTER|분기|분배|VALVE|VLV|밸브|BRANCH|JOINT|HEADER|헤더|REFNET|MANIFOLD|DISTRIBUTOR|"
                         "DIFFUSER|디퓨저|디퓨져|ANEMO|아네모|GRILLE|그릴|DAMPER|댐퍼|LOUVER|루버|Y관|Y형")
_INDOOR_FORM = re.compile(r"(?<![A-Z0-9])[124][ _-]?WAY(?![A-Z])|카세트|카셋트|CASSETTE")


def indoor_form(*names):
    """장비 이름에 실내기 형식(1WAY, 2WAY, 4WAY, 카세트)이 있고 분기관, 밸브 같은 제외어가 없는지 본다."""
    names = [display_name(n).upper() for n in names]
    return not _NOT_INDOOR.search(" ".join(names)) and any(_INDOOR_FORM.search(n) for n in names)


def box(points):
    xs, ys = zip(*(p[:2] for p in points))
    return min(xs), min(ys), max(xs), max(ys)


def box_distance(p, bounds):
    x, y = p
    a, b, c, d = bounds
    return math.hypot(max(a - x, x - c, 0), max(b - y, y - d, 0))


def outline_distance(p, paths, closed):
    best, inside = math.inf, False
    for path in paths:
        for (x, y), (xx, yy) in zip(path, path[1:]):
            best = min(best, project(p, (x, y, 0), (xx, yy, 0))[0])
            if closed and (y > p[1]) != (yy > p[1]) and p[0] < x + (xx - x) * (p[1] - y) / (yy - y):
                inside = not inside
    return 0 if inside else best


def box_gap(a, b):
    return math.hypot(max(0, a[0] - b[2], b[0] - a[2]), max(0, a[1] - b[3], b[1] - a[3]))


class BoxIndex:
    """겹치는 칸에 도형을 등록한다. 긴 대각선은 칸 수를 제한한다."""

    def __init__(self, size):
        self.size = size
        self.cells = defaultdict(list)
        self.large = None                # 칸을 많이 덮는 큰 상자는 더 굵은 색인에 둔다

    def cell(self, x):
        return math.floor(x / self.size)

    def add(self, bounds, value):
        a, b, c, d = map(self.cell, bounds)
        entry = (bounds, value)
        if (c - a + 1) * (d - b + 1) > 128:
            if self.large is None:
                self.large = BoxIndex(self.size * 16)
            self.large.add(bounds, value)
        else:
            for i in range(a, c + 1):
                for j in range(b, d + 1):
                    self.cells[i, j].append(entry)

    def near(self, p, radius):
        x, y = p
        found = set()
        for i in range(self.cell(x - radius), self.cell(x + radius) + 1):
            for j in range(self.cell(y - radius), self.cell(y + radius) + 1):
                for bounds, value in self.cells.get((i, j), ()):
                    if value not in found and box_distance(p, bounds) <= radius:
                        found.add(value)
        if self.large is not None:
            found |= self.large.near(p, radius)
        return found


def polyline_points(e, matrix):
    """원호는 볼록 값으로 보존한다. 스플라인은 현으로 근사한다."""
    kind = e.dxftype()
    if kind == "LINE":
        raw = [(e.dxf.start, 0), (e.dxf.end, 0)]
    elif kind == "SPLINE":
        raw = [(v, 0) for v in e.flattening(0.5, segments=4)]
    else:
        ocs = e.ocs()
        if kind in ("ARC", "CIRCLE"):
            start = e.dxf.get("start_angle", 0) if kind == "ARC" else 0
            sweep = (e.dxf.end_angle - start) % 360 if kind == "ARC" else 360
            count = 2 if sweep == 360 else 1
            step = math.radians(sweep / count)
            raw = [(ocs.to_wcs(e.dxf.center + Vec3.from_angle(math.radians(start) + i * step, e.dxf.radius)),
                    math.tan(step / 4) if i < count else 0) for i in range(count + 1)]
        elif kind == "LWPOLYLINE":
            raw = [(ocs.to_wcs((x, y, e.dxf.elevation)), b) for x, y, b in e.get_points("xyb")]
            if e.closed and raw:
                raw.append(raw[0])
        elif kind == "POLYLINE" and e.is_2d_polyline:
            z = e.dxf.elevation.z
            raw = [(ocs.to_wcs((v.dxf.location.x, v.dxf.location.y, z)), v.dxf.bulge) for v in e.vertices]
            if e.is_closed and raw:
                raw.append(raw[0])
        else:
            return [], False
    curved = any(b for _, b in raw[:-1])
    bad, sign = False, 1
    if curved:
        ux = matrix.transform_direction(ocs.ux)
        uy = matrix.transform_direction(ocs.uy)
        size = max(ux.magnitude, uy.magnitude, 1e-12)
        bad = (abs(ux.magnitude - uy.magnitude) > 1e-9 * size or abs(ux.dot(uy)) > 1e-9 * size**2
               or max(abs(ux.z), abs(uy.z)) > 1e-9 * size)
        sign = -1 if ux.cross(uy).z < 0 else 1
    pts = [(p.x, p.y, b * sign) for v, b in raw for p in (matrix.transform(v),)]
    if not all(math.isfinite(x) for p in pts for x in p):
        return [], True
    return pts, bad


def arc_data(a, b):
    x, y, bulge = a
    dx, dy = b[0] - x, b[1] - y
    f = (1 - bulge**2) / (4 * bulge)
    center = (x + dx / 2 - dy * f, y + dy / 2 + dx * f)
    return center, math.dist(a[:2], center), math.atan2(y - center[1], x - center[0]), 4 * math.atan(bulge)


def samples(points):
    """화면과 공간 검색에 쓰는 원호의 중간 점이다."""
    for a, b in zip(points, points[1:]):
        yield a[:2]
        if abs(a[2]) > 1e-9 and a[:2] != b[:2]:
            (x, y), r, angle, sweep = arc_data(a, b)
            n = math.ceil(abs(sweep) / (math.pi / 24))
            for i in range(1, n):
                t = angle + sweep * i / n
                yield (x + r * math.cos(t), y + r * math.sin(t))
    yield points[-1][:2]


def project(p, a, b):
    """점에서 선분이나 원호까지 거리와 가장 가까운 위치의 비율이다."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == dy == 0:
        return math.dist(p, a[:2]), 0
    if abs(a[2]) > 1e-9:
        center, r, start, sweep = arc_data(a, b)
        theta = math.atan2(p[1] - center[1], p[0] - center[0]) - start
        t = (theta % math.copysign(math.tau, sweep)) / sweep
        if t <= 1:
            return abs(math.dist(p, center) - r), t
        return min((math.dist(p, a[:2]), 0), (math.dist(p, b[:2]), 1))
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy), t


def nearest(ranked, margin=1.3, tie=0):
    ranked = sorted(ranked)
    if not ranked:
        return None
    if len(ranked) > 1:
        first, second = ranked[0][0], ranked[1][0]
        if second - first <= tie or second < first * margin:
            return None
    return ranked[0][1]
