"""같은 신설 평면도에서 실외기 접촉과 확인이 필요한 배관 공백을 구분한다."""
from hashlib import sha256
import math

from . import cad_geometry as geo
from .cad_sheets import contains


def link_fields(row):
    return {key: row.get(key) for key in ("from", "to", "candidate", "floors")}


def confirm(g, owner, kind, pairs, *, offer=True):
    # 재분석에서 좌표와 묶음 전체가 다시 일치해야 한다. 한 끝만 선택하면 적용하지 않는다.
    if any(math.dist(p, g.at[v]) <= g.tie for pair in pairs for p in pair for v in g.note_terminal_kinds):
        return False
    coords = sorted((tuple(x/g.port_tol for x in a), tuple(x/g.port_tol for x in b)) for a, b in pairs)
    key = kind + "-" + sha256(repr(coords).encode()).hexdigest()[:16]
    rows = [{"from": list(a), "to": list(b), "candidate": key, "floors": 0} for a, b in coords]
    received = [row for row in g.confirmations if row["candidate"] == key]
    comparable = [link_fields(h) for h in received]
    if len(received) == len(rows) and all(row in comparable for row in rows):
        from . import cad_graph as cg

        g.confirmations = [row for row in g.confirmations if row["candidate"] != key]
        g.applied_links[owner].extend(cg._link_record(g, row) for row in rows)
        g.suggestions.pop(owner, None)
        return True
    if offer:
        g.suggestions[owner] = rows
    return False


def _end(g, v, edge):
    a, _, (kind, i) = g.edges[edge]
    if kind != "pipe":
        return
    pipe = g.r.pipes[i]
    p, q = pipe.points[:2] if a == v else pipe.points[-2:][::-1]
    if not pipe.bad and not (p if a == v else q)[2] and p[:2] != q[:2]:
        return pipe, p[:2], q[:2]


def _contact(g, root, bounds, inverse, lines, v, edge):
    end = _end(g, v, edge)
    if not end:
        return
    pipe, p, q = end
    node = g.r.nodes[root[1]]
    if pipe.group != node.group:
        return
    tol = g.port_tol
    # 블록 좌표에서 배관과 직각인 면을 고르고 길이는 도면 좌표에서 비교한다.
    a, b = inverse.transform(p), inverse.transform(q)
    axis = 0 if abs(a.x-b.x) > abs(a.y-b.y) else 1
    if abs(a[1-axis]-b[1-axis]) > 1e-6*abs(a[axis]-b[axis]):
        return
    face = axis if b[axis] < a[axis] else axis+2
    t = (bounds[face]-b[axis])/(a[axis]-b[axis])
    if t <= 0:
        return
    touch = tuple(x+t*(y-x) for x, y in zip(q, p))
    depth = (1-t)*math.dist(p, q)/tol
    if not -15-1e-7 <= depth <= 5+1e-7:
        return
    direction = complex(*p)-complex(*q)
    projections = []
    for u, w in lines:
        span = complex(*w[:2])-complex(*u[:2])
        if span and abs((span/direction).real) < abs(span/direction)*1e-6:
            dist, f = geo.project(touch, u, w)
            if 0 < f < 1:
                projections.append((dist, geo.project(p, u, w)[0]))
    if sum(d <= g.tie for d, _ in projections) != 1:
        return
    if depth > 1 and not any(d > tol and e <= g.tie for d, e in projections):
        return
    return face, depth, p, touch


def contacts(g, root, opened):
    """이미 같은 실외기와 입상에 속한 한 묶음의 합류 배관만 비교한다."""
    node = g.r.nodes[root[1]]
    insert = g.r.doc.entitydb[node.handle]
    bounds = geo.box([(p.x, p.y) for p in g.r.bounds[insert.dxf.name]])
    matrix = insert.matrix44()
    inverse = matrix.copy()
    inverse.inverse()
    lines = []
    for entity in insert.block():
        if entity.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE"):
            pts, bad = geo.polyline_points(entity, matrix)
            if not bad:
                lines.extend((a, b) for a, b in zip(pts, pts[1:]) if not a[2])

    def contact(v, e):
        return _contact(g, root, bounds, inverse, lines, v, e)

    anchored = {hit[0] for e in g.adj[root] if (hit := contact(root, e)) and abs(hit[1]) <= 1}
    gaps = []
    for v in opened:
        hit = contact(v, g.adj[v][0])
        if not hit or hit[0] not in anchored:
            return
        _, depth, p, touch = hit
        if (any(n is not node and n.bounds and geo.box_distance(p, n.bounds) <= 15*g.port_tol
                for n in g.r.nodes)
                or any(math.dist(p, q) <= g.port_tol for q in g.r.manual_points)):
            return
        if depth < -1:
            gaps.append((p, touch))
        elif depth <= 1:
            return
    return gaps


def _direction(end, target):
    _, p, q = end
    direction = (complex(*target)-complex(*p))/(complex(*p)-complex(*q))
    if abs(direction.imag) <= abs(direction)*1e-6 and direction.real > 0:
        return "forward"
    if abs(direction.real) <= abs(direction)*1e-6:
        return "corner"


def _blocked(g, p, q):
    for node in g.r.nodes:
        if not node.bounds or node.kind == "MARK":
            continue
        lo, hi = 0, 1
        for a, b, start, stop in zip(p, q, node.bounds[:2], node.bounds[2:]):
            if a == b:
                if not start <= a <= stop:
                    break
            else:
                x, y = (start-a)/(b-a), (stop-a)/(b-a)
                lo, hi = max(lo, min(x, y)), min(hi, max(x, y))
        else:
            if hi >= lo:
                return True
    axis = complex(*q)-complex(*p)
    for pipe in g.r.pipes:
        points = list(geo.samples(pipe.points))
        for a, b in zip(points, points[1:]):
            u, w = [(complex(*pt)-complex(*p))/axis for pt in (a, b)]
            if u.imag*w.imag > 0:
                continue
            if u.imag == w.imag:
                if max(u.real, w.real) > 1e-8 and min(u.real, w.real) < 1-1e-8:
                    return True
            elif 1e-8 < u.real-u.imag*(w.real-u.real)/(w.imag-u.imag) < 1-1e-8:
                return True
    return False


def _source(g, group):
    return any(g.kind[x] == "OUTDOOR" or x[0] == "n" and x[1] in g.r.shafts for x in group)


def short_path(g, verts, edges):
    """원본 선 한두 개로 이뤄진 독립 경로의 두 끝을 찾는다."""
    if len(edges) != len(verts)-1 or not g.ambiguous_contacts.isdisjoint(verts):
        return ()
    tips = []
    for v in verts:
        if len(g.adj[v]) == 1 and g.kind[v] in ("OPEN", "PENDING_UNIT"):
            tips.append(v)
        elif len(g.adj[v]) != 2 or g.kind[v] != "JOIN":
            return ()
    if len(tips) != 2 or any(g.edges[e][2][0] != "pipe" for e in edges):
        return ()
    pipes = [g.r.pipes[g.edges[e][2][1]] for e in edges]
    if (any(p.bad for p in pipes) or len({p.source for p in pipes}) > 2
            or len({p.group for p in pipes}) != 1):
        return ()
    if g.r.frames and not any(all(contains([frame], *g.at[v]) for v in verts) for frame in g.r.frames):
        return ()
    return tips


def recoverable(g, fragments, visible):
    """장비 쪽을 보호한 경로나 양쪽 상대가 분명한 중간 배관만 표시한다."""
    radius = 500*g.port_tol
    owners = visible.copy()
    for i, (_, _, verts, _) in enumerate(fragments, 1):
        owners.update((v, -i) for v in verts)
    index = geo.BoxIndex(radius)
    scope = {}
    for v, kind in g.kind.items():
        if kind not in ("OPEN", "PENDING_UNIT", "PASS") or len(g.adj[v]) != 1:
            continue
        _, _, (what, i) = g.edges[g.adj[v][0]]
        if what != "pipe":
            continue
        p = g.at[v]
        scope[v] = g.r.pipes[i].group, tuple(f for f in g.r.frames if contains([f], *p))
        index.add((*p, *p), v)

    def neighbors(v):
        return {w for w in index.near(g.at[v], radius) if owners.get(w) != owners[v] and scope[w] == scope[v]}

    def partner(v):
        near = neighbors(v)
        if len(near) != 1:
            return None
        w, = near
        if w not in visible or neighbors(w) != {v}:
            return None
        p, q = g.at[v], g.at[w]
        if math.dist(p, q) <= g.port_tol:
            return None
        for tip, target in ((v, q), (w, p)):
            end = _end(g, tip, g.adj[tip][0])
            if not end or _direction(end, target) != "forward":
                return None
        return w

    for row in fragments:
        tips = short_path(g, *row[2:])
        if not tips:
            continue
        a, b = tips
        if g.kind[a] != g.kind[b]:
            yield row
        elif g.kind[a] == "OPEN":
            x, y = partner(a), partner(b)
            if (x is not None and y is not None and visible[x] != visible[y]
                    and not _blocked(g, g.at[a], g.at[x]) and not _blocked(g, g.at[b], g.at[y])):
                yield row


def gaps(g, *, offer=True):
    """두 배관 끝이 서로의 유일한 연결 후보인지 확인한다. 한쪽만 실외기나 입상에 이어져 있어야 한다."""
    if not g.r.frames:
        return
    radius = 500*g.port_tol
    index = geo.BoxIndex(radius)
    scope = {}
    for v, kind in g.kind.items():
        if kind in ("OPEN", "PENDING_UNIT") and len(g.adj[v]) == 1 and v not in g.recorded_riser_ends:
            what, i = g.edges[g.adj[v][0]][2]
            frames = [f for f in g.r.frames if contains([f], *g.at[v])]
            if what != "pipe" or len(frames) != 1:
                continue
            pipe = g.r.pipes[i]
            scope[v] = frames[0], pipe.layer, pipe.group
            index.add((*g.at[v], *g.at[v]), v)

    def neighbors(v):
        return {w for w in index.near(g.at[v], radius) if w != v and scope[w] == scope[v]}

    for v in sorted(scope):
        near = neighbors(v)
        if len(near) != 1:
            continue
        w, = near
        if w <= v or g.kind[v] != "OPEN" or g.kind[w] != "OPEN" or neighbors(w) != {v}:
            continue
        p, q = g.at[v], g.at[w]
        if math.dist(p, q) <= g.port_tol:
            continue
        a, b = _end(g, v, g.adj[v][0]), _end(g, w, g.adj[w][0])
        if not a or not b:
            continue
        directions = {_direction(a, q), _direction(b, p)}
        if None in directions or "forward" not in directions:
            continue
        left, right = g.component(v)[0], g.component(w)[0]
        if w in left or any(n.bounds and min(geo.box_distance(x, n.bounds) for x in (p, q)) <= 15*g.port_tol
                            for i, n in enumerate(g.r.nodes) if i in g.r.hp_units):
            continue
        supply = _source(g, left)
        if supply == _source(g, right):
            continue
        tail = right if supply else left
        # 장비 쪽에 열린 끝이 더 있으면 서로 다른 실외기를 잇는 경로가 될 수 있다.
        if (sum(g.kind[x] in ("OPEN", "PENDING_UNIT") for x in tail) != 1
                or not any(g.kind[x] in ("INDOOR", "UNIT") for x in tail)
                or any(x[0] == "n" and x[1] in g.r.hp_units for x in tail)
                or any(min(math.dist(pt, p), math.dist(pt, q)) <= g.port_tol for pt in g.r.manual_points)
                or _blocked(g, p, q)):
            continue
        if confirm(g, v, "GAP", [(p, q)], offer=offer):
            g.kind[v] = g.kind[w] = "PASS"
            g.unmeasured.add(g._edge(v, w, ("riser", 0)))
