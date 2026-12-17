"""같은 층과 계통의 장비 기호를 신설 평면도와 장비일람표에서 대조한다."""
from collections import Counter, defaultdict
from decimal import Decimal
import math
import re

from ezdxf.math import Vec2, is_point_in_polygon_2d

from .cad_sheets import contains


_HP = re.compile(r"(\d{1,3}(?:\.\d{1,3})?)HP")


def _floor(frames, x, y):
    hits = [floor for box, floor in frames.items() if contains([box], x, y)]
    return hits[0] if len(hits) == 1 else None


def _pair(choices):
    """후보가 하나인 항목부터 짝을 정한다. 같은 후보가 두 번 선택되거나 남은 짝을 정할 수 없으면 결과를 모두 버린다."""
    pairs = {}
    while choices:
        fixed = {k: next(iter(v)) for k, v in choices.items() if len(v) == 1}
        used = set(fixed.values())
        if not fixed or len(fixed) != len(used):
            return {}
        pairs.update(fixed)
        choices = {k: v - used for k, v in choices.items() if k not in fixed}
    return pairs


def _aligned(x, y, tag, reach, offset):
    a, b, width = tag
    dx, dy = abs(a-x), abs(b-y)
    return min(dx, dy) <= width*offset and max(dx, dy) <= width*reach


def _symbols(reader):
    texts, shapes = defaultdict(list), defaultdict(list)
    for e in reader.doc.modelspace():
        if e.dxftype() not in ("TEXT", "LWPOLYLINE") or reader.role_of(e) != "UNIT_LABEL":
            continue
        layer = e.dxf.layer.casefold()
        if e.dxftype() == "TEXT":
            p = e.ocs().to_wcs(e.get_placement()[1])
            if floor := _floor(reader.frames, p.x, p.y):
                texts[floor, layer].append((p.x, p.y, "".join(e.dxf.text.upper().split())))
        elif e.closed and len(e) in (6, 8) and not e.has_arc:
            points = [Vec2(p) for p in e.vertices_in_wcs()]
            xs, ys = zip(*points)
            width = max(xs)-min(xs)
            x, y = (max(xs)+min(xs))/2, (max(ys)+min(ys))/2
            lengths = [math.dist(a, b) for a, b in zip(points, points[1:]+points[:1])]
            if width <= 0 or min(lengths) < .98*max(lengths) or not .8*width < max(ys)-min(ys) < 1.2*width:
                continue
            if floor := _floor(reader.frames, x, y):
                shapes[floor, layer].append((points, (x, y, width)))

    for key, polygons in shapes.items():
        numbers, powers = [], []
        for points, tag in polygons:
            sides = len(points)
            x, y, width = tag
            cells = [(b-y, s) for a, b, s in texts[key] if abs(x-a) < width/2
                     and is_point_in_polygon_2d(Vec2(a, b), points) == 1]
            if sides == 6 and len(cells) == 1 and re.fullmatch(r"\d{1,3}", cells[0][1]):
                numbers.append((tag, cells[0][1]))
            if sides == 8 and len(cells) == 2:
                (bottom, label), (top, power) = sorted(cells)
                if bottom < 0 < top and label == "EHP" and (match := _HP.fullmatch(power)):
                    powers.append((tag, Decimal(match[1])))
        choices = {i: {j for j, ((x, y, size), _) in enumerate(numbers)
                       if .4*tag[2] <= size <= .8*tag[2] and _aligned(x, y, tag, 2, .07)}
                   for i, (tag, _) in enumerate(powers)}
        if any(len({numbers[j][1] for j in options}) != 1 for options in choices.values()):
            continue
        for i, j in _pair(choices).items():
            tag, hp = powers[i]
            yield key[0], numbers[j][1], tag, hp


def assign(reader, systems, rows, result):
    """장비의 고유 핸들로 검토 항목과 문서 대조에 같은 일람표 행을 넘긴다."""
    table = defaultdict(list)
    for row in rows:
        mark = "".join((row.mark or "").upper().split())
        if mark.endswith("EHP") and (match := _HP.fullmatch(mark[:-3])):
            table[row.kind, Decimal(match[1])].append(row)
    if not table:
        return
    tags, counts = defaultdict(list), Counter()
    for floor, number, tag, hp in _symbols(reader):
        tags[floor, number].append((tag, hp))
        counts["OUTDOOR_UNIT" if floor == "옥상" else "INDOOR_UNIT", hp] += 1

    handles = Counter(n.handle for n in reader.nodes)
    matched = {}

    def bind(unit, hp):
        key = unit["kind"] + "_UNIT", hp
        result.setdefault("planHp", {})[unit["handle"]] = float(hp)
        rows = table[key]
        if len(rows) == 1 and rows[0].quantity == counts[key] and rows[0].cooling_kw and rows[0].cooling_kw > 0:
            matched[unit["handle"]] = rows[0]

    for system in systems:
        if "plan" not in system:
            continue
        number, floor, hp = system["plan"]
        roof = tags["옥상", number]
        if len(roof) != 1 or roof[0][1] != hp:
            continue
        units = [n for n in system["graph"]["nodes"] if n["kind"] in ("OUTDOOR", "INDOOR")]
        if any(not n["handle"] or handles[n["handle"]] != 1 for n in units):
            continue
        outdoor, *indoor = units
        if outdoor["kind"] != "OUTDOOR" or _floor(reader.frames, outdoor["x"], outdoor["y"]) != "옥상":
            continue
        bind(outdoor, hp)
        group = tags[floor, number]
        if len(indoor) != len(group) or any(_floor(reader.frames, u["x"], u["y"]) != floor for u in indoor):
            continue
        choices = {i: {j for j, (tag, _) in enumerate(group) if _aligned(u["x"], u["y"], tag, 5, .25)}
                   for i, u in enumerate(indoor)}
        for i, j in _pair(choices).items():
            bind(indoor[i], group[j][1])

    result["planEquipment"] = matched
    for unit in result.get("comparisonUnits", []):
        row = matched.get(unit["location"]["handle"])
        if row and not unit["model"]:
            unit["capacityKw"] = row.cooling_kw
            unit["model"] = row.model
