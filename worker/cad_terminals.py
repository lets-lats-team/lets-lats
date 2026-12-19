"""배관 중간의 접속과 말단 주변의 장비 윤곽을 찾는다."""
from collections import Counter, defaultdict
import math

from . import cad_geometry as geo
from . import cad_sheets


def fitting_ports(block, transform):
    """닫힌 몸체 바깥으로 뻗은 접속선 세 개에서 같은 방향의 두 입구와 반대쪽 출구를 찾는다."""
    lines = list(block.query("LINE"))
    rings = list(block.query("LWPOLYLINE POLYLINE"))
    if len(lines) != 3 or len(rings) != 1:
        return ()
    points, bad = geo.polyline_points(rings[0], transform)
    if bad or len(points) < 4 or points[0][:2] != points[-1][:2]:
        return ()
    path = list(geo.samples(points))
    left, bottom, right, top = geo.box(path)
    size = min(right - left, top - bottom)
    ports, directions = [], []
    for line in lines:
        a, b = transform.transform_vertices((line.dxf.start, line.dxf.end))
        if geo.outline_distance((a.x, a.y), [path], False) > geo.outline_distance((b.x, b.y), [path], False):
            a, b = b, a
        length = math.hypot(b.x - a.x, b.y - a.y)
        if (not 0 < length < size / 2 or geo.outline_distance((a.x, a.y), [path], False) > size * 1e-7
                or geo.outline_distance((b.x, b.y), [path], True) < length * 0.99):
            return ()
        ports.append((b.x, b.y))
        directions.append(((b.x-a.x)/length, (b.y-a.y)/length))
    for i, direction in enumerate(directions):
        other = [j for j in range(3) if j != i]
        if all(sum(x*y for x, y in zip(direction, directions[j])) < -0.99 for j in other):
            return tuple(ports[j] for j in [*other, i])
    return ()


def inserted_outline(insert, unit):
    """작은 삽입 블록의 선과 호가 하나의 닫힌 외곽을 이루는지 확인한다."""
    block = insert.block()
    if not block or insert.mcount != 1 or not 3 <= len(block) <= 30:
        return []
    parts = []
    for entity in block:
        if entity.dxftype() not in ("LINE", "ARC", "LWPOLYLINE", "POLYLINE"):
            return []
        points, bad = geo.polyline_points(entity, insert.matrix44())
        if bad or len(points) < 2:
            return []
        parts.append(list(geo.samples(points)))
    tol = 1/unit
    ring = parts.pop()
    while parts:
        matches = [(i, reverse) for i, part in enumerate(parts) for reverse in (False, True)
                   if math.dist(ring[-1], part[-1 if reverse else 0]) <= tol]
        if len(matches) != 1:
            return []
        i, reverse = matches[0]
        part = parts.pop(i)
        ring.extend((part[::-1] if reverse else part)[1:])
    if math.dist(ring[0], ring[-1]) > tol:
        return []
    bounds = geo.box(ring)
    if max(bounds[2]-bounds[0], bounds[3]-bounds[1]) > 1500/unit:
        return []
    return [(*p, 0) for p in [*ring[:-1], ring[0]]]


def _straight(pipe):
    return len(pipe.points) == 2 and not pipe.points[0][2]


def _mid(a, b):
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def _perpendicular(a, b, c, d):
    dot = (b[0]-a[0]) * (d[0]-c[0]) + (b[1]-a[1]) * (d[1]-c[1])
    return abs(dot) < 0.02 * math.dist(a[:2], b[:2]) * math.dist(c[:2], d[:2])


def _arrow_tips(strokes, tol):
    if not 5 <= len(strokes) <= 50 or not all(map(_straight, strokes)):
        return []
    tips = []
    for i, stroke in enumerate(strokes):
        a, b = stroke.points
        mid = _mid(a, b)
        length = math.dist(a[:2], b[:2])
        for other in strokes[:i]:
            c, d = other.points
            if math.dist(mid, _mid(c, d)) > tol or not _perpendicular(a, b, c, d):
                continue
            if any(math.dist(p[:2], mid) <= tol and math.dist(q[:2], mid) > 3 * length
                   for line in strokes for p, q in (line.points, line.points[::-1])):
                tips.append(mid)
    return tips


def block_fittings(pipes, blocks, unit):
    """동일 블록의 세 접점이 반복해서 확인되면 부분 연결된 삽입도 같은 분기관이다."""
    removed, result = set(), []
    index = geo.BoxIndex(1000 / unit)
    if not blocks:
        return removed, result
    for i, pipe in enumerate(pipes):
        for end in (0, -1):
            p = pipe.points[end][:2]
            index.add((*p, *p), (i, end))
    instances, templates = [], defaultdict(list)
    for handle, group, layer, start, stop, definition, matrix, text in blocks:
        if stop - start > 500:
            continue
        strokes = pipes[start:stop]
        tips = _arrow_tips(strokes, 1 / unit) if text else []
        a, b, c, d = geo.box([v for p in strokes for v in geo.samples(p.points)])
        size = max(c-a, d-b)
        if (size > 2000 / unit and len(tips) != 2) or min(c-a, d-b) < 10 / unit:
            continue
        center = ((a+c)/2, (b+d)/2)
        radius = math.hypot(c-a, d-b)/2 + 1 / unit
        contacts, lines = [], set()
        for j, end in index.near(center, radius):
            if start <= j < stop or pipes[j].group != group:
                continue
            p = pipes[j].points[end][:2]
            if geo.box_distance(p, (a, b, c, d)) <= 1 / unit and any(
                    geo.project(p, x, y)[0] <= 1 / unit for q in strokes for x, y in zip(q.points, q.points[1:])):
                lines.add(j)
                contacts.append(p)
        if len(tips) == 2 and all(min(math.dist(p, tip) for tip in tips) <= 1 / unit for p in contacts):
            removed.update(range(start, stop))
            continue
        complete = len(lines) == len(set(contacts)) == len(contacts) and len(lines) >= 3
        local = []
        if len(strokes) >= 8:
            try:
                inverse = matrix.copy()
                inverse.inverse()
                local = [tuple(v)[:2] for v in inverse.transform_vertices(contacts)]
            except ZeroDivisionError:
                pass
        if complete and len(local) == 3:
            templates[definition].append(local)
        instances.append((start, stop, definition, local, complete, (handle, group, geo.display_name(layer), center, contacts)))
    for start, stop, definition, local, complete, node in instances:
        if any(i in removed for i in range(start, stop)):
            continue
        copies = templates[definition]
        if not complete:
            if len(copies) < 2 or len(local) != len(node[-1]) or len(local) > 2:
                continue
            ports = copies[0]
            tol = min(math.dist(p, q) for i, p in enumerate(ports) for q in ports[:i]) * 0.15
            if any(min(math.dist(p, q) for q in ports) > tol for copy in [*copies[1:], local] for p in copy):
                continue
        removed.update(range(start, stop))
        result.append(node)
    return removed, result


def without_callouts(pipes, texts, unit):
    """글자를 감싼 사각형과 그 변의 중앙에서 배관까지 간 단일 지시선을 걷는다."""
    if not texts:
        return pipes
    tol = 1 / unit
    ends, segments = geo.BoxIndex(1000 / unit), geo.BoxIndex(2000 / unit)
    for i, pipe in enumerate(pipes):
        for p in (pipe.points[0][:2], pipe.points[-1][:2]):
            ends.add((*p, *p), i)
        for a, b in zip(pipe.points, pipe.points[1:]):
            if not a[2]:
                segments.add(geo.box((a, b)), (i, a, b))

    def next_edge(i, p):
        hits = [j for j in ends.near(p, tol) if j != i and pipes[j].group == pipes[i].group]
        if len(hits) == 1 and _straight(pipes[hits[0]]):
            return hits[0]
        return None

    removed = set()
    for group, layer, at, height in texts:
        if not 0 < height <= 1500 / unit:
            continue
        for i in ends.near(at, 4 * height):
            if i in removed or pipes[i].group != group or pipes[i].layer != layer or not _straight(pipes[i]):
                continue
            ring, corners = [i], [p[:2] for p in pipes[i].points]
            for _ in range(3):
                j = next_edge(ring[-1], corners[-1])
                if j is None or j in ring or pipes[j].layer != layer:
                    break
                a, b = pipes[j].points
                if not _perpendicular(*corners[-2:], a, b):
                    break
                ring.append(j)
                corners.append(max((a[:2], b[:2]), key=lambda p: math.dist(corners[-1], p)))
            if (len(ring) != 4 or math.dist(corners[0], corners[-1]) > tol or
                    any(not 0.5 * height <= math.dist(a, b) <= 4 * height for a, b in zip(corners, corners[1:])) or
                    geo.outline_distance(at, [corners], True) > tol):
                continue
            if any(k not in ring and pipes[k].group == group and geo.project(p, x, y)[0] <= tol
                   for p in corners[:-1] for k, x, y in segments.near(p, tol)):
                continue
            sides = list(zip(corners, corners[1:]))
            center = _mid(corners[0], corners[2])
            contacts = []
            for j in ends.near(center, math.dist(center, corners[0]) + tol) - set(ring):
                if pipes[j].group != group:
                    continue
                for end in (0, -1):
                    p = pipes[j].points[end][:2]
                    for a, b in sides:
                        if geo.project(p, (*a, 0), (*b, 0))[0] <= tol:
                            contacts.append((j, end, a, b))
            if len(contacts) != 1:
                continue
            j, end, a, b = contacts[0]
            p, q = pipes[j].points[end][:2], pipes[j].points[-1-end][:2]
            if (pipes[j].layer != layer or not _straight(pipes[j]) or math.dist(p, _mid(a, b)) > tol
                    or not _perpendicular(a, b, p, q)):
                continue
            if any(k != j and k not in ring and pipes[k].group == group and geo.project(q, x, y)[0] <= tol
                   for k, x, y in segments.near(q, tol)):
                removed.update([*ring, j])
                break
    return [p for i, p in enumerate(pipes) if i not in removed]


def fittings(pipes, unit):
    """작은 닫힌 윤곽에 서로 다른 배관 세 끝 이상이 닿으면 분기관이다."""
    index = geo.BoxIndex(1000 / unit)
    for i, pipe in enumerate(pipes):
        for end in (0, -1):
            p = pipe.points[end][:2]
            index.add((*p, *p), (i, end))
    found, symbols = [], set()
    for i, pipe in enumerate(pipes):
        pts = pipe.points
        if len(pts) < 5 or not any(p[:2] == pts[0][:2] for p in pts[2:]):
            continue
        stop = next(k for k in range(2, len(pts)) if pts[k][:2] == pts[0][:2])
        ring = pts[:stop]
        turns = [(b[0]-a[0])*(c[1]-b[1]) - (b[1]-a[1])*(c[0]-b[0])
                 for a, b, c in zip(ring[-1:] + ring[:-1], ring, ring[1:] + ring[:1])]
        if not min(turns) < 0 < max(turns):
            continue
        a, b, c, d = geo.box(pts)
        size = max(c - a, d - b)
        if size > 1500 / unit or min(c - a, d - b) < 10 / unit:
            continue
        center = ((a + c) / 2, (b + d) / 2)
        ports, lines, inserted = [], set(), []
        path = list(geo.samples(pts))
        for j, end in index.near(center, math.hypot(c - a, d - b) / 2 + 1 / unit):
            other = pipes[j]
            if j == i or other.group != pipe.group:
                continue
            p = other.points[end][:2]
            if min(geo.project(p, x, y)[0] for x, y in zip(pts, pts[1:])) <= 1 / unit:
                ports.append(p)
                lines.add(j)
            elif geo.outline_distance(p,[path],True) == 0:
                q = other.points[1 if end == 0 else -2][:2]
                if geo.outline_distance(q,[path],True) == 0:
                    continue
                # 실제 배관이 입구를 가로질러 분기관 몸체 안에서 끝난 경우에만 접속을 인정한다.
                faces = []
                for x,y in zip(pts,pts[1:]):
                    if x[2] or not _perpendicular(x,y,p,q):
                        continue
                    _,fraction = geo.project(p,x,y)
                    face = tuple(a+fraction*(b-a) for a,b in zip(x[:2],y[:2]))
                    distance,position = geo.project(face,(*p,0),(*q,0))
                    if 0 < fraction < 1 and 0 < position < 1 and distance <= 1/unit:
                        faces.append(face)
                if len(faces) == 1:
                    inserted.append((j,p))
        if len(ports) == 2 and len(inserted) == 1 and inserted[0][0] not in lines:
            j,p = inserted[0]
            if pipes[j].layer == pipe.layer:
                lines.add(j)
                ports.append(p)
        if len(lines) == len(set(ports)) == len(ports) and len(ports) >= 3:
            found.append((pipe, center, ports, None))
            symbols.add(i)


    def endpoint_hits(p, group):
        return {(j, k) for j, k in index.near(p, tol) if pipes[j].group == group}

    # 모서리 두 곳을 둥글린 대칭 삼각형은 꼭짓점과 맞은편 변 중앙에만 배관이 물린다.
    tol = 1 / unit
    triangles = []
    for i, base in enumerate(pipes):
        if i in symbols or not _straight(base):
            continue
        a, b = [p[:2] for p in base.points]
        width = math.dist(a, b)
        if not 20 / unit < width < 1000 / unit:
            continue
        outline, tips, arcs_seen = {i}, [], []
        for p in (a, b):
            at = endpoint_hits(p, base.group)
            arcs = [(j, k) for j, k in at if len(pipes[j].points) == 2 and pipes[j].points[0][2]]
            if len(at) != 2 or len(arcs) != 1:
                break
            j, k = arcs[0]
            arcs_seen.append(geo.arc_data(*pipes[j].points))
            q = pipes[j].points[-1-k][:2]
            at = endpoint_hits(q, base.group)
            sides = [(t, end) for t, end in at if _straight(pipes[t]) and t != i]
            if len(at) != 2 or len(sides) != 1:
                break
            side, end = sides[0]
            outline.update((j, side))
            tips.append(pipes[side].points[-1-end][:2])
        if len(outline) != 5 or len(tips) != 2 or math.dist(*tips) > tol:
            continue
        if abs(arcs_seen[0][1] - arcs_seen[1][1]) > tol or abs(abs(arcs_seen[0][3]) - abs(arcs_seen[1][3])) > 0.01:
            continue
        tip, mid = tips[0], _mid(a, b)
        if abs(math.dist(tip, a) - math.dist(tip, b)) > tol or not 0.3 * width < math.dist(mid, tip) < 3 * width:
            continue
        center = _mid(tip, mid)
        ports, cut = [], False
        for j, k in index.near(center, 2 * max(width, math.dist(mid, tip))):
            if j in outline or pipes[j].group != base.group:
                continue
            p = pipes[j].points[k][:2]
            gap = min(geo.project(p, *pipes[t].points)[0] for t in outline)
            if gap <= tol:
                ports.append(p)
            elif gap <= 20 / unit:
                cut = True
        if (len(ports) in (2, 3) and all(min(math.dist(p, mid), math.dist(p, tip)) <= tol for p in ports)
                and all(any(math.dist(p, q) <= tol for p in ports) for q in (mid, tip))):
            symbols.update(outline)
            triangles.append((base, center, ports, cut))
    # 접속이 둘이면 지나가는 기호다. 바로 옆에 끊긴 배관이 있거나 같은 도면의 삼각형이 분기에 쓰이면 가지가 빠진 분기관이다
    branching = any(len(ports) == 3 for _, _, ports, _ in triangles)
    found += [(base, center, ports, "PASS" if len(ports) == 2 and not (cut or branching) else None)
              for base, center, ports, cut in triangles]

    halves = {}
    for i, pipe in enumerate(pipes):
        pts = pipe.points
        if len(pts) > 3 or not all(p[2] for p in pts[:-1]):
            continue
        angle = sum(4 * math.atan(p[2]) for p in pts[:-1])
        if abs(abs(angle) - math.pi) < 1e-5 and math.dist(pts[0][:2], pts[-1][:2]) <= 500 / unit:
            halves[i] = angle
    # 배관을 가로지르는 두 반원은 끊음 표시다. 바깥 두 끝이 비어 있는 경우만 접는다.
    def touching(p, group):
        return {(j, k) for j, k in index.near(p, 1 / unit) if pipes[j].group == group}
    for i in halves:
        pipe = pipes[i]
        if i in symbols:
            continue
        for end in (0, -1):
            p = pipe.points[end][:2]
            hits = touching(p, pipe.group)
            arcs = [(j, k) for j, k in hits if j in halves]
            if len(hits) != 3 or len(arcs) != 2:
                continue
            (j, k), = hits - set(arcs)
            if pipes[j].points[0][2] or len(pipes[j].points) != 2:
                continue
            (j1, k1), (j2, k2) = arcs
            if math.copysign(1, halves[j1]) * (1 if k1 == 0 else -1) != math.copysign(1, halves[j2]) * (1 if k2 == 0 else -1):
                continue
            a, b = pipes[j1].points[-1 - k1][:2], pipes[j2].points[-1 - k2][:2]
            if (len(touching(a, pipe.group)) != 1 or len(touching(b, pipe.group)) != 1 or
                    math.dist(p, ((a[0]+b[0])/2, (a[1]+b[1])/2)) > 1 / unit):
                continue
            q = pipes[j].points[-1-k][:2]
            cross = abs((q[0]-p[0])*(a[1]-p[1]) - (q[1]-p[1])*(a[0]-p[0]))
            if cross > 0.8 * math.dist(p, q) * math.dist(p, a):
                symbols.update((j1, j2))
    return [p for i, p in enumerate(pipes) if i not in symbols], found


def _mouths(points):
    """긴 직선과 직각인 세 단면을 찾고 공통 쪽과 마주 보는 두 가지를 구분한다."""
    spans = [(complex(*a[:2]), complex(*b[:2])) for a, b in zip(points, points[1:])]
    if len(spans) < 7 or any(a == b for a, b in spans):
        return
    vectors = [b-a for a, b in spans]
    axis = max(vectors, key=abs)
    axis /= abs(axis)
    turns = [(b/a).imag for a, b in zip(vectors, vectors[1:] + vectors[:1])]
    if min(turns) >= -1e-6 or max(turns) <= 1e-6:
        return
    faces = [((b+a)/2, (b-a)/axis) for a, b in spans if abs(((b-a)/axis).real) < abs(b-a)*1e-6]
    if len(faces) != 3:
        return
    width = abs(faces[0][1])
    if any(abs(abs(v)-width) > width*1e-5 for _, v in faces):
        return
    for common, normal in faces:
        pair = [p for p, v in faces if v.imag * normal.imag < 0]
        if len(pair) != 2:
            continue
        straight, side = sorted(pair, key=lambda p: abs(((p-common)/axis).imag))
        if (abs(((straight-common)/axis).imag) < width*1e-5 and abs(straight-common) > width
                and abs(((straight-side)/axis).real) < width*1e-5 and abs(straight-side) > width):
            return [(p.real, p.imag) for p in (common, straight, side)], width


def _junction_cuts(reader, index, cuts, ports, tol):
    candidates = []
    claims = Counter()
    for handle, group, layer, shape in reader.y_shapes:
        mouths = _mouths(shape)
        if not mouths:
            continue
        (common, straight, side), width = mouths
        hits = []
        for p in (common, straight, side):
            nearby = []
            for i, j in index.near(p, width/2):
                pipe = reader.pipes[i]
                a, b = pipe.points[j:j+2]
                if pipe.group == group and geo.project(p, a, b)[0] < width/2:
                    nearby.append((i, j))
            if len(nearby) != 1:
                break
            hits.append(nearby[0])
        if len(hits) != 3 or hits[0] != hits[1] or hits[0][0] == hits[2][0]:
            continue
        i, j = hits[0]
        k, part = hits[2]
        main, branch = reader.pipes[i], reader.pipes[k]
        a, b = main.points[j:j+2]
        if main.bad or branch.bad or a[2] or branch.points[part][2]:
            continue
        axis = complex(*straight) - complex(*common)
        along = (complex(*b[:2]) - complex(*a[:2])) / axis
        if abs(along.imag) > abs(along)*1e-4:
            continue
        if any(d >= width/4 or not 0 < t < 1 for d, t in (geo.project(p, a, b) for p in (common, straight))):
            continue
        # 갈림 배관은 입구에서 바깥으로 나가야 한다. 단순 교차는 연결하지 않는다.
        ends = [(s, t) for s, t in ((0, 1), (-1, -2)) if math.dist(side, branch.points[s][:2]) <= tol]
        if len(ends) != 1:
            continue
        start, next_pt = ends[0]
        if part != (0 if start == 0 else len(branch.points)-2):
            continue
        direction = complex(*branch.points[next_pt][:2]) - complex(*branch.points[start][:2])
        ratio = direction / axis
        if ratio.real <= 0 or abs(ratio.imag) > abs(ratio)*1e-4:
            continue
        mid = tuple((x+y)/2 for x, y in zip(common, straight))
        _, u = geo.project(mid, a, b)
        point = tuple(x + u*(y-x) for x, y in zip(a[:2], b[:2]))
        if (ports.near(point) or ports.near(side) or any(math.dist(q, point) <= tol for q in cuts.get(i, {}).values())
                or any(math.dist(q, side) <= tol for q in cuts.get(k, {}).values())):
            continue
        claims[k, start] += 1
        candidates.append((i, j+u, point, (k, start), (handle, group, layer, point, side, common)))
    occupied = geo.BoxIndex(2000 * tol)
    for n, (_, _, p, _, _) in enumerate(candidates):
        occupied.add((*p, *p), n)
    # 짧은 가지의 반대쪽 끝이나 이웃 합류점을 지정해도 입구가 탐색 반경에 들어올 수 있다.
    manual = []
    for p in reader.manual_points:
        radius = 500*tol
        for i, _ in index.near(p, radius):
            pts = reader.pipes[i].points
            radius = min(radius, math.dist(p, pts[0][:2]), math.dist(p, pts[-1][:2]))
        for n in occupied.near(p, radius):
            radius = min(radius, math.dist(p, candidates[n][2]))
        manual.append((p, radius))
    for i, pos, point, end, data in candidates:
        if claims[end] != 1 or len(occupied.near(point, tol)) != 1:
            continue
        endpoint = reader.pipes[end[0]].points[end[1]][:2]
        if any(math.dist(endpoint, p) <= radius for p, radius in manual):
            continue
        cuts[i][pos] = point
        n = len(reader.nodes)
        reader.add_junction(*data)
        ports.add(point, (n, False))
        ports.add(data[-2], (n, True))


def split_tees(reader, unit, port_grid):
    tol = 1 / unit
    index = geo.BoxIndex(2000 / unit)
    for i, pipe in enumerate(reader.pipes):
        for j, (a, b) in enumerate(zip(pipe.points, pipe.points[1:])):
            if a[:2] == b[:2]:
                continue
            if a[2]:
                (x, y), r, _, _ = geo.arc_data(a, b)
                bounds = (x - r, y - r, x + r, y + r)
                if abs(a[2]) <= 1:       # 반원 이하의 호는 현에서 가장 먼 거리만큼만 넓힌다. 원 전체로 잡으면 완만한 호가 도면을 덮는다
                    sag = abs(a[2]) * math.dist(a[:2], b[:2]) / 2
                    x0, y0, x1, y1 = geo.box((a, b))
                    bounds = (x0 - sag, y0 - sag, x1 + sag, y1 + sag)
            else:
                bounds = geo.box((a, b))
            index.add(bounds, (i, j))
    cuts = defaultdict(dict)
    for i, pipe in enumerate(reader.pipes):
        for end in (pipe.points[0], pipe.points[-1]):
            p = end[:2]
            if any(reader.nodes[n].group == pipe.group for _, (n, _) in port_grid.near(p)):
                continue
            hits = defaultdict(list)
            for k, j in index.near(p, tol):
                other = reader.pipes[k]
                if k == i or (other.group and pipe.group and other.group != pipe.group):
                    continue
                pts = other.points
                if min(math.dist(p, v[:2]) for v in (pts[0], pts[-1])) <= tol:
                    continue
                d, t = geo.project(p, pts[j], pts[j + 1])
                if d <= tol:
                    hits[k].append((d, j + t))
            if len(hits) == 1:
                k, positions = next(iter(hits.items()))
                if max(t for _, t in positions) - min(t for _, t in positions) < 0.001:
                    _, pos = min(positions)
                    cuts[k][pos] = p
    if reader.frames:
        # 접속점을 가진 분기관의 직진 두 포트가 한 배관 중간에 놓이면 분기관 중심에서 배관을 나눈다.
        # 끝점이 없는 단순 교차나 개체 참조가 있는 배관은 변경하지 않는다.
        candidates = []
        for n,node in enumerate(reader.nodes):
            if (node.kind != "BRANCH" or not node.physical or node.fitting_ports
                    or node.xdata.keys() & {"LATS_RELATIONOBJECT","LATS_PARENT","OUTDOOR_HANDLE","INDOOR_HANDLE"}):
                continue
            points = list(dict.fromkeys(node.ports[1:]))
            if (len(points) != 3
                    or any(math.dist(p,q) <= 500*tol for p in points for q in reader.manual_link_points)
                    or any(math.dist(p,q) <= tol for p in points for q in reader.manual_points)):
                continue
            for i,first in enumerate(points):
                for j,second in enumerate(points[i+1:],i+1):
                    side = next(p for k,p in enumerate(points) if k not in (i,j))
                    mains = []
                    for k,part in index.near(first,tol) & index.near(second,tol):
                        pipe = reader.pipes[k]
                        a,b = pipe.points[part:part+2]
                        if pipe.group != node.group or pipe.bad or a[2] or pipe.handle in reader.pipe_ends or pipe.handle in reader.pipe_owners:
                            continue
                        if any(math.dist(point,p[:2]) <= tol for point in (first,second) for p in (pipe.points[0],pipe.points[-1])):
                            continue
                        if any(other != k and any(math.dist(point,p[:2]) <= tol for p in (reader.pipes[other].points[0],reader.pipes[other].points[-1]))
                               for point in (first,second) for other,_ in index.near(point,tol)):
                            continue
                        d,u = geo.project(first,a,b)
                        e,v = geo.project(second,a,b)
                        if max(d,e) <= tol and 0 < u < 1 and 0 < v < 1 and math.dist(first,second) > tol:
                            mains.append((k,part,(u+v)/2))
                    branches = {k for k,_ in index.near(side,tol) if reader.pipes[k].group == node.group and
                                not reader.pipes[k].bad and reader.pipes[k].handle not in reader.pipe_ends and reader.pipes[k].handle not in reader.pipe_owners and
                                any(math.dist(side,p[:2]) <= tol for p in (reader.pipes[k].points[0],reader.pipes[k].points[-1]))}
                    if len(mains) == 1 and len(branches) == 1 and mains[0][0] not in branches:
                        k,part,t = mains[0]
                        a,b = reader.pipes[k].points[part:part+2]
                        p = tuple(x+t*(y-x) for x,y in zip(a[:2],b[:2]))
                        if all(other == n for _,(other,_) in port_grid.near(p)):
                            candidates.append((n,k,part+t,p))
        claims = Counter(n for n,_,_,_ in candidates)
        for n,k,pos,p in candidates:
            if claims[n] != 1 or any(math.dist(p,q) <= tol for q in cuts[k].values()):
                continue
            cuts[k][pos] = p
            port_grid.add(p,(n,True))
    if reader.y_shapes:
        _junction_cuts(reader, index, cuts, port_grid, tol)
    if not cuts:
        return
    pieces = []
    for k, pipe in enumerate(reader.pipes):
        if k not in cuts:
            pieces.append(pipe)
            continue
        pts = pipe.points
        boundary = [0, *sorted(cuts[k]), len(pts) - 1]
        for start, stop in zip(boundary, boundary[1:]):
            steps = [start, *range(math.floor(start) + 1, math.ceil(stop)), stop]
            sub = []
            for pos, after in zip(steps, steps[1:]):
                j = int(pos)
                bulge = math.tan(math.atan(pts[j][2]) * (after - pos))
                sub.append((*cuts[k].get(pos, pts[j][:2]), bulge))
            sub.append((*cuts[k].get(stop, pts[int(stop)][:2]), 0))
            if all(math.dist(sub[0][:2], p[:2]) < 1e-8 and not p[2] for p in sub):
                continue
            pieces.append(type(pipe)(pipe.handle, pipe.group, sub, bad=pipe.bad, source=pipe.source,
                                     layer=pipe.layer, lats_mm=pipe.lats_mm, stroke=pipe.stroke))
    reader.pipes = pieces


def unique_strokes(pipes):
    """분할 전 직선과 표시 속성이 같고 분할 후 양끝도 같은 선은 길이를 한 번만 센다."""
    seen, result = {}, []
    for pipe in pipes:
        if pipe.stroke is not None:
            ends = tuple(sorted((pipe.points[0][:2], pipe.points[-1][:2])))
            key = (pipe.stroke, ends)
            if key in seen:
                seen[key].duplicates.append(pipe.handle)
                continue
            seen[key] = pipe
        result.append(pipe)
    return result


def pending_contacts(shapes, free, contacts, frames, unit):
    """반복되는 장비 외곽의 실제 선에 닿을 때만 접촉으로 센다."""
    index = geo.BoxIndex(5000 / unit)
    ends = {k: p for k, group, p in free if not group}
    ambiguous = set()
    for k, p in ends.items():
        index.add((*p, *p), k)
    for _, layer, _, bounds, paths, _ in outlines(shapes, [("", p) for p in ends.values()], unit):
        if not cad_sheets.contains_box(frames, bounds):
            continue
        a, b, c, d = bounds
        hits = [k for k in index.near(((a+c)/2, (b+d)/2), 5000/unit)
                if geo.box_distance(ends[k], bounds) <= 1/unit
                and geo.outline_distance(ends[k], paths, False) <= 1/unit]
        if len(hits) == 1:
            contacts[hits[0]].append((layer, *sorted((round((c-a)*unit), round((d-b)*unit)))))
        else:
            ambiguous.update(hits)
    for k in ambiguous:
        contacts.pop(k, None)
    return ambiguous


def outlines(shapes, terminals, unit):
    """말단이 있는 국소 범위에서 닫힌 외곽과 서로 끝이 닿는 선 묶음을 찾는다."""
    if not shapes or not terminals:
        return []
    size, tol = 5000 / unit, 1 / unit
    nearby = geo.BoxIndex(size)
    for k, (_, p) in enumerate(terminals):
        nearby.add((*p, *p), k)
    closed, parts = [], []
    edges = geo.BoxIndex(size / 4)
    joints = defaultdict(list)

    def joint_key(group, layer, p):
        return group, layer, round(p[0] / tol), round(p[1] / tol)

    def body(bounds):
        a, b, c, d = bounds
        return 120 / unit <= min(c - a, d - b) and max(c - a, d - b) <= size

    for e, matrix, group, layer in shapes:
        try:
            pts, _ = geo.polyline_points(e, matrix)
            if len(pts) < 2:
                continue
            a, b = pts[0][:2], pts[-1][:2]
            if not nearby.near(a, size) and not nearby.near(b, size):
                continue
            outline = list(geo.samples(pts))
            bounds = geo.box(outline)
            if max(bounds[2] - bounds[0], bounds[3] - bounds[1]) > size:
                continue
            if math.dist(a, b) <= tol:
                if body(bounds):
                    closed.append((group, layer, e.dxf.handle, bounds, [outline], True))
            else:
                k = len(parts)
                parts.append((group, layer, e.dxf.handle, bounds, a, b, outline))
                joints[joint_key(group, layer, a)].append(k)
                joints[joint_key(group, layer, b)].append(k)
                edges.add(bounds, k)
        except Exception:
            continue
    visited = set()
    for group, p in terminals:
        for seed in edges.near(p, 100 / unit):
            if seed in visited or (parts[seed][0] and group and parts[seed][0] != group):
                continue
            seen, todo = {seed}, [seed]
            while todo and len(seen) <= 150:
                part = parts[todo.pop()]
                for end in part[4:6]:
                    for k in joints[joint_key(*part[:2], end)]:
                        if k not in seen:
                            seen.add(k)
                            todo.append(k)
            visited.update(seen)
            if todo or len(seen) < 2:
                continue
            bs = [parts[k][3] for k in seen]
            bounds = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
            if body(bounds):
                degree = Counter(joint_key(*parts[k][:2], p) for k in seen for p in parts[k][4:6])
                closed.append((*parts[min(seen)][:3], bounds, [parts[k][6] for k in seen], all(n == 2 for n in degree.values())))
    return closed
