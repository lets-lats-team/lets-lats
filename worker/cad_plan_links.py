"""신설 평면도의 분지관과 입상 번호, 조합 실외기의 접속을 대조한다."""
from collections import Counter, defaultdict
import math
import re

from . import cad_geometry as geo
from . import cad_connections
from .cad_sheets import contains


_CAPACITY = re.compile(r"(?<![A-Z0-9.])(?:(\d{1,3})\s*[~-]\s*)?(\d{1,3})\s*HP(?![A-Z0-9])", re.I)
_ROW = re.compile(r"(\d{1,3})\((B?[1-9]\d?)F(?:-([1-9]\d?))?\)-(\d{1,3})HP")


def _shaft(block, transform, center, tol):
    """RL/RG 표기와 중심이 같은 원을 가로지르는 두 직선을 확인한다."""
    if not any(e.dxftype() == "TEXT" and e.dxf.text.strip().upper() == "RL/RG" for e in block):
        return False
    circles = list(block.query("CIRCLE"))
    if len(circles) != 1:
        return False
    origin = transform.transform(circles[0].dxf.center)
    radius = transform.transform_direction((circles[0].dxf.radius, 0, 0)).magnitude
    if radius <= tol or math.dist((origin.x, origin.y), center) > tol:
        return False
    vectors = []
    for line in block.query("LINE"):
        a, b = transform.transform_vertices((line.dxf.start, line.dxf.end))
        if ((a+b)/2).distance(origin) <= tol and min(a.distance(origin), b.distance(origin)) >= radius:
            vectors.append((b-a).normalize())
    return len(vectors) == 2 and abs(vectors[0].dot(vectors[1])) < 1e-6


def classify(reader, node, insert, transform):
    if node.role != "UNIT_LABEL" or node.group or node.kind == "MARK":
        return
    block = insert.block()
    if not block:
        return
    i = len(reader.nodes)
    if _shaft(block, transform, node.at, 1e-6):
        reader.shafts.add(i)
        node.hint = "PASS"
        node.ports = [node.at]
    elif (re.search(r"입상|입하|단면|RISER|SECTION", insert.dxf.name, re.I)
          or any(e.dxftype() == "TEXT" and e.dxf.text.strip().upper() == "RL/RG" for e in block)):
        node.hint = "PASS"
    elif node.bounds and (values := _CAPACITY.findall(insert.dxf.name)):
        ranges = {(int(low or high), int(high)) for low, high in values}
        reader.hp_units[i] = ranges.pop() if len(ranges) == 1 else None
        # 삽입점이나 상자 내부 장식선이 실외기 접속으로 쓰이지 않게 한다.
        node.ports = []


def exterior(reader, i, point, tol):
    """실제 외곽의 직선에 닿았을 때만 장비에 배관을 연결한다."""
    node = reader.nodes[i]
    insert = reader.doc.entitydb[node.handle]
    transform = insert.matrix44()
    # 상자는 블록 좌표계에서 검사하고 실제 선분까지의 거리는 도면 좌표계에서 잰다.
    a, b, c, d = geo.box([(p.x, p.y) for p in reader.bounds[insert.dxf.name]])
    inverse = transform.copy()
    inverse.inverse()
    local = inverse.transform(point)
    if min(min(abs(local.x-a), abs(local.x-c))*abs(insert.dxf.xscale),
           min(abs(local.y-b), abs(local.y-d))*abs(insert.dxf.yscale)) > tol:
        return False
    for e in insert.block():
        if e.dxftype() not in ("LINE", "LWPOLYLINE", "POLYLINE"):
            continue
        points, bad = geo.polyline_points(e, transform)
        if not bad and any(not p[2] and geo.project(point, p, q)[0] <= tol for p, q in zip(points, points[1:])):
            return True
    return False


def common_edge(g, v):
    """분지관에서 공통 쪽 입구로 향하는 선분을 찾는다."""
    common = g.r.junctions[v[1]]
    cut = g.at[v]
    hits = []
    for e in g.adj[v]:
        a, _, (kind, i) = g.edges[e]
        if kind != "pipe":
            continue
        pts = g.r.pipes[i].points
        p, q = (pts[0], pts[1]) if a == v else (pts[-1], pts[-2])
        if math.dist(p[:2], cut) <= g.port_tol and sum((y-x)*(z-x) for x, y, z in zip(p, q, common)) > 0:
            hits.append(e)
    return hits[0] if len(hits) == 1 else None


def assemble(g, root, opened=()):
    """각 접속부에서 따라간 두 배관이 Y자 가지 쪽에 닿으면 공통 쪽으로 계속한다."""
    if len(g.adj[root])+len(opened) < 2 or any(v in g.note_terminal_kinds for v in opened):
        return False
    pending = [(v, e) for v in (root, *opened) for e in g.adj[v]]
    waiting, seen, contacts, feeds = set(), set(), [], []
    while len(pending) > 1 or waiting:
        if not pending:
            return False
        start, e = pending.pop()
        v = g.other(e, start)
        a, _, (kind, i) = g.edges[e]
        if kind != "pipe" or g.r.pipes[i].bad or v == root or v in seen:
            return False
        feeds.append(i)
        if start == root or start in opened:
            p = g.r.pipes[i].points[0 if a == start else -1][:2]
            if any(math.dist(p, q) <= g.port_tol for q in contacts):
                return False
            contacts.append(p)
        if g.kind[v] == "BRANCH":
            if v[0] != "n" or v[1] not in g.r.junctions or len(g.adj[v]) != 3:
                return False
            out = common_edge(g, v)
            if out is None or out == e:
                return False
            if v not in waiting:
                waiting.add(v)
                continue
            waiting.remove(v)
        elif g.kind[v] == "JOIN" and len(g.adj[v]) == 2:
            out = next(k for k in g.adj[v] if k != e)
        else:
            return False
        seen.add(v)
        pending.append((v, out))
    last, outlet = pending[0]
    if g.other(outlet, last) in seen or g.other(outlet, last) in (root, *opened) or g.edges[outlet][2][0] != "pipe":
        return False
    if opened:
        gaps = cad_connections.contacts(g, root, opened)
        if gaps is None:
            return False
        if gaps:
            if not cad_connections.confirm(g, root, "CONTACT", gaps):
                return False
            g.unmeasured.add(outlet)
        for v in opened:
            g.adj[v].clear()
    a, b, what = g.edges[outlet]
    g.module_feeds[what[1]] = (g.r.nodes[last[1]].handle, tuple(feeds))
    g.module_ports[root] = [g.at[v] for v in sorted(seen) if g.kind[v] == "BRANCH"]
    for v in seen:
        g.adj[v].clear()
    g.adj[root][:] = [outlet]
    g.edges[outlet] = (root if a == last else a, root if b == last else b, what)
    return True


def _numbers(reader):
    """층별 표에서 입상 번호를 찾는다. 다른 도곽에 있는 글자는 쓰지 않는다."""
    if len(reader.frames) != len(set(reader.frames.values())):
        return
    labels, rows = defaultdict(list), defaultdict(list)
    for e in reader.doc.modelspace():
        if e.dxftype() != "TEXT":
            continue
        text = "".join(e.dxf.text.upper().split())
        row = _ROW.fullmatch(text)
        if not row and not re.fullmatch(r"\d{1,3}", text):
            continue
        p = e.ocs().to_wcs(e.get_placement()[1])
        for box, floor in reader.frames.items():
            if contains([box], p.x, p.y):
                if row:
                    number, level, suffix, hp = row.groups()
                    rows[floor, number].append((1-int(level[1:]) if level.startswith("B") else int(level), suffix, int(hp)))
                else:
                    labels[floor].append((text, p.x, p.y, e.dxf.height, e.dxf.handle))
    numbered = defaultdict(list)
    usage = Counter()
    for i in reader.shafts:
        x, y = reader.nodes[i].at
        for box, floor in reader.frames.items():
            if not contains([box], x, y):
                continue
            hits = [(s, h) for s, a, b, height, h in labels[floor]
                    if abs(x-a) < height/4 and height < abs(y-b) < 2.5*height]
            if len(hits) == 1:
                number, handle = hits[0]
                numbered[number].append((floor, ("n", i), handle))
            usage.update(h for _, h in hits)
    levels = {f: int(f[:-1]) for f in reader.frames.values() if re.fullmatch(r"[1-9]\d?층", f)}
    levels.update((f, 1-int(f[2:-1])) for f in reader.frames.values() if re.fullmatch(r"지하[1-9]\d?층", f))
    if not levels:
        return
    if "옥상" in reader.frames.values():
        highest = max([*levels.values(), *(row[0] for entries in rows.values() for row in entries)])
        levels["옥상"] = highest + 1
    for number, matches in numbered.items():
        group = {floor: v for floor, v, h in matches if usage[h] == 1}
        if len(group) != len(matches) or len(group) < 2 or not group.keys() <= levels.keys():
            continue
        floors = sorted(group, key=levels.get)
        first, last = floors[0], floors[-1]
        table = rows[last, number]
        if len(table) != 1 or any(rows[f, number] != table for f in floors):
            continue
        level, _, hp = table[0]
        if not hp or level != levels[first] or levels[last]-level != len(group)-1:
            continue
        yield group[last], group[first], [group[f] for f in floors[1:-1]], hp, len(group)-1, number, first


def connect(g):
    # 실외기 종류가 이미 확인된 장비는 입상표가 없는 같은 층에서도 합류할 수 있다.
    if g.r.junctions:
        for v, kind in g.kind.items():
            if kind == "OUTDOOR" and len(g.adj[v]) > 1:
                assemble(g, v)
    if not g.r.shafts:
        return
    for source, target, through, hp, levels, number, floor in _numbers(g.r):
        if (source in g.note_terminal_kinds or target in g.note_terminal_kinds or
                {source, target} & g.recorded_riser_ends or
                any(g.adj.get(v) for v in through) or any(g.kind.get(v) != "PASS" or len(g.adj[v]) != 1
                                                      for v in (source, target))):
            continue
        verts, edges = g.component(source)
        roots = [v for v in verts if v[0] == "n" and v[1] in g.r.hp_units]
        if len(roots) != 1 or not g.r.hp_units[roots[0][1]]:
            continue
        root = roots[0]
        low, high = g.r.hp_units[root[1]]
        if (not low <= hp <= high or g.kind[root] not in ("UNIT", "OUTDOOR")
                or not g.r.nodes[root[1]].clues <= {"OUTDOOR"}):
            continue
        rest = verts - {source, root}
        opened = {v for v in rest if g.kind[v] == "OPEN" and len(g.adj[v]) == 1}
        if len(g.adj[root]) > 1 or opened:
            if any(g.kind[v] not in ("JOIN", "BRANCH") for v in rest-opened) or not assemble(g, root, sorted(opened)):
                continue
        elif len(edges) != len(verts)-1 or any(g.kind[v] not in ("JOIN", "BRANCH", "INDOOR") for v in rest):
            continue
        g.r.nodes[root[1]].clues.add("OUTDOOR")
        g.kind[root] = "OUTDOOR"
        edge = g._edge(source, target, ("riser", levels))
        g.riser_waypoints[edge] = [g.r.nodes[v[1]].at for v in reversed(through)]
        g.auto_risers.add(edge)
        g.plan_risers[root] = (edge, number, floor, hp)
