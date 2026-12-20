"""도면에서 확인한 층 경계와 입상 위치를 화면에 전달한다."""
import re
from collections import Counter

from .cad_geometry import outline_distance, samples

UNKNOWN = "층 확인 필요"


def _name(raw):
    value = raw.strip().upper()
    if match := re.fullmatch(r"B(\d+)F?", value):
        return f"지하{int(match[1])}층"
    if match := re.fullmatch(r"(\d+)F", value):
        return f"{int(match[1])}층"
    return "옥상" if value in ("RF", "ROOF") else raw.strip()


def _level(name):
    if match := re.fullmatch(r"(지하)?(\d+)층", name):
        return 1-int(match[2]) if match[1] else int(match[2])
    return None


def regions(reader, sheets, levels):
    rows = []
    if not reader.floor_unusable:
        for number, outline in reader.floor_bounds:
            names = {_name(raw) for raw in reader.floor_names[number]}
            if len(names) == 1:
                rows.append({"floor": names.pop(), "level": number, "purpose": "FLOOR", "outline": outline})
            else:
                rows.append({"floor": UNKNOWN, "level": number, "purpose": "UNKNOWN", "outline": outline})
    if not any(r["purpose"] != "UNKNOWN" for r in rows):
        rows = []
        for box, (name, purpose) in sheets.items():
            x, y, xx, yy = box
            level = levels.get(box)
            rows.append({"floor": name, "level": _level(name) if level is None else level, "purpose": purpose,
                         "outline": [(x, y), (xx, y), (xx, yy), (x, yy), (x, y)]})
    rows.sort(key=lambda r: (r["purpose"] == "UNKNOWN", r["level"] is None, r["level"] or 0, r["floor"],
                             r["purpose"] == "DEMOLITION", min(r["outline"])))
    totals = Counter(row["floor"] for row in rows)
    kinds = Counter((row["floor"], row["purpose"]) for row in rows)
    seen = Counter()
    for i, row in enumerate(rows, 1):
        name, purpose = row["floor"], row["purpose"]
        key = name, purpose
        seen[key] += 1
        suffix = {"INSTALLATION": "설치", "DEMOLITION": "철거", "FLOOR": "평면", "UNKNOWN": ""}[purpose]
        if kinds[key] > 1:
            suffix += f" {seen[key]}"
        label = f"{name} ({suffix})" if purpose == "DEMOLITION" or (purpose != "UNKNOWN" and totals[name] > 1) else name
        row.update(id=f"floor-{i}", label=label)
    return rows


def region_at(regions, point):
    matches = [r for r in regions if outline_distance(point, [r["outline"]], True) == 0]
    return matches[0] if len(matches) == 1 and matches[0]["purpose"] != "UNKNOWN" else None


def segment_metadata(g, start, path):
    if not g.display_regions:
        return {}

    def step(point):
        region = region_at(g.display_regions, point)
        return {"point": list(point), "floorId": region["id"] if region else None,
                "floor": region["floor"] if region else None}

    v = start
    names = [step(g.at[v])["floor"] or UNKNOWN]
    transitions = []
    levels = {r["id"]: r["level"] for r in g.display_regions}
    def endpoint(v, adjacent):
        if adjacent is not None:
            a, _, (kind, index) = g.edges[adjacent]
            if kind == "pipe":
                return g.r.pipes[index].points[0 if a == v else -1][:2]
        return g.at[v]

    for i, e in enumerate(path):
        u = g.other(e, v)
        kind, span = g.edges[e][2]
        if kind == "riser" and span != 0:
            begin = step(endpoint(v, path[i-1] if i else None))
            end = step(endpoint(u, path[i+1] if i+1 < len(path) else None))
            a, b = levels.get(begin["floorId"]), levels.get(end["floorId"])
            through = []
            if a is not None and b is not None and span is not None and a != b and abs(a-b) == abs(span):
                for point in g.riser_waypoints.get(e, ()):
                    mid = step(point)
                    level = levels.get(mid["floorId"])
                    if level is not None and min(a, b) < level < max(a, b):
                        through.append(mid)
                through.sort(key=lambda r: levels[r["floorId"]], reverse=a > b)
            transitions.append({"from": begin, "to": end, "through": through})
            names.extend(s["floor"] or UNKNOWN for s in (begin, *through, end))
        v = u
    names.append(step(g.at[v])["floor"] or UNKNOWN)
    result = {"floorPath": [name for i, name in enumerate(names) if i == 0 or name != names[i-1]],
              "floorTransitions": transitions}
    if transitions:
        result["floorLines"] = [list(samples(g.r.pipes[index].points)) for e in path
                                for kind, index in (g.edges[e][2],) if kind == "pipe"]
    return result


def profile_rise(g, start, path, metadata, heights, common):
    """연결된 두 층과 입상 정보가 일치할 때 지나가는 층고를 더한다."""
    transitions = iter(metadata.get("floorTransitions", ()))
    levels = {r["id"]: r["level"] for r in g.display_regions}
    net = total = 0.0
    v = start
    for e in path:
        edge_start, _, (kind, span) = g.edges[e]
        if kind == "riser" and span != 0:
            transition = next(transitions, None)
            if transition is None or span is None:
                return None, None
            a = levels.get(transition["from"]["floorId"])
            b = levels.get(transition["to"]["floorId"])
            if a is None or b is None or abs(b-a) != abs(span):
                return None, None
            if e in g.directed_risers and b-a != (span if v == edge_start else -span):
                return None, None
            values = [heights.get(level, common) for level in range(min(a, b), max(a, b))]
            if None in values:
                return None, None
            rise = sum(values)
            total += rise
            net += rise if b > a else -rise
        v = g.other(e, v)
    return net, total


def decorate_systems(systems, regions):
    if not regions:
        return
    counts = Counter()
    seen = set()
    for system in systems:
        graph = system["graph"]
        names = set()
        for row in graph.get("candidates", ()):
            region = region_at(regions, (row["x"], row["y"]))
            if not region:
                names.add(UNKNOWN)
                continue
            names.add(region["floor"])
            key = row["kind"], row["handle"], row["x"], row["y"]
            if key not in seen:
                seen.add(key)
                counts[region["id"], row["kind"]] += 1
        for segment in graph["segments"]:
            names.update(segment.get("floorPath", ()))
        graph["floorRegions"] = regions
        graph["floorNames"] = list(dict.fromkeys(r["floor"] for r in regions if r["floor"] in names and r["purpose"] != "UNKNOWN"))
        if UNKNOWN in names:
            graph["floorNames"].append(UNKNOWN)
    for r in regions:
        if r["purpose"] not in ("DEMOLITION", "UNKNOWN"):
            r.update(indoorCount=counts[r["id"], "INDOOR"], outdoorCount=counts[r["id"], "OUTDOOR"])
