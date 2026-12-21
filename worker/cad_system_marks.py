"""평면도와 배관 계통도의 이름표가 가리키는 장비 소속을 읽는다."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from hashlib import sha256
from itertools import combinations
import math
import re
from statistics import median
from ezdxf.math import Matrix44

from . import cad_geometry as geo
from .cad_sheets import contains
from .cad_text import Label


@dataclass(frozen=True)
class Mark:
    name: str
    kind: str
    capacity: float | None
    quantity: int
    at: tuple
    height: float
    handles: tuple
    room: str | None = None
    group: str = ""
    existing: bool = False
    ports: tuple = ()
    direct_name_capacity: bool = field(default=False, compare=False)


def _kind(text, model_kinds=None):
    # OAC와 IAC는 장비의 종류 표기다. 계통 번호는 주변의 다른 칸에서 찾는다.
    kinds = geo.unit_kinds(text) | (model_kinds or {}).get(text, set())
    if text in ("OAC", "GHPS"):
        kinds.add("OUTDOOR")
    if text == "IAC" or geo.indoor_form(text):
        kinds.add("INDOOR")
    return next(iter(kinds)) if len(kinds) == 1 else None


def _number(text):
    return re.fullmatch(r"[A-Z0-9]+(?:[-_/][A-Z0-9]+)*", text) and any(c.isdigit() for c in text)


def _capacity(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:KW|HP)?", text)
    if match and math.isfinite(value := float(match[1])) and value > 0:
        return value
    return None


def consensus(votes):
    """복사된 같은 이름은 호출부에서 한 근거로 합친다."""
    counts = Counter(votes.values())
    winners = [name for name, count in counts.items() if count >= 2 and len(votes)-count <= 1]
    return winners[0] if len(winners) == 1 else None


def _stacked_cells(local, model_kinds):
    result = []
    local = list({(label.group, round(label.x, 6), round(label.y, 6), round(label.height, 6),
                   "".join(label.text.upper().split())): label for label in local}.values())
    for anchor in local:
        text = "".join(anchor.text.upper().split())
        kind = _kind(text, model_kinds)
        if not kind:
            continue
        h = anchor.height
        cells = [(label.y-anchor.y, label, "".join(label.text.upper().split())) for label in local
                 if label.group == anchor.group and label != anchor and abs(label.x-anchor.x) <= .6*h
                 and .4*h < abs(label.y-anchor.y) <= 6*h and .8*h <= label.height <= 1.2*h]
        above = sorted((cell for cell in cells if cell[0] > 0), key=lambda cell: cell[0])
        below = sorted((cell for cell in cells if cell[0] < 0), key=lambda cell: -cell[0])
        if any(abs(a[0]-b[0]) <= .1*h and a[2] != b[2]
               for line in (above, below) for a, b in zip(line, line[1:])):
            continue
        if above and below and _number(above[0][2]) and _capacity(above[0][2]) is None and _capacity(below[0][2]) is not None:
            identifier, capacity = above[0], below[0]
        elif len(below) >= 2 and _capacity(below[0][2]) is not None and _number(below[1][2]):
            capacity, identifier = below[:2]
        elif above and below and _number(above[0][2]) and _capacity(below[0][2]) is not None:
            identifier, capacity = above[0], below[0]
            if _capacity(identifier[2]) is not None:
                # 용량 코드 / 종류 / 번호도 쓰인다. 같은 두 칸을 용량과 번호로 중복 해석하지 않는다.
                identifier, capacity = below[0], above[0]
        else:
            continue
        if not _number(identifier[2]) or _capacity(capacity[2]) is None:
            continue
        result.append(Mark(identifier[2], kind, _capacity(capacity[2]), 1,
                           (anchor.x, anchor.y), h, (anchor.handle, identifier[1].handle, capacity[1].handle),
                           group=anchor.group, direct_name_capacity=True))
    usage = Counter(handle for mark in result for handle in mark.handles)
    return [mark for mark in result if all(usage[handle] == 1 for handle in mark.handles)]


def stacked_marks(labels, box, model_kinds=None):
    local = [label for label in labels if contains([box], label.x, label.y) and label.height > 0]
    return _quantities(_stacked_cells(local, model_kinds), local)


def _quantities(result, local):
    quantities = defaultdict(list)
    for label in local:
        match = re.fullmatch(r"[X×](\d{1,4})(?:EA|대)?", "".join(label.text.upper().split()))
        if not match or int(match[1]) <= 0:
            continue
        near = [(label.x-mark.at[0], i) for i, mark in enumerate(result)
                if 0 < label.x-mark.at[0] <= 7*mark.height and abs(label.y-mark.at[1]) <= 2.2*mark.height]
        if near:
            distance = min(d for d, _ in near)
            closest = [i for d, i in near if abs(d-distance) < .01*label.height]
            if len(closest) == 1:
                quantities[closest[0]].append((int(match[1]), label.handle))
    confirmed = []
    for i, mark in enumerate(result):
        values = {qty for qty, _ in quantities[i]}
        if len(values) > 1:
            continue
        confirmed.append(replace(mark, quantity=next(iter(values)),
                                 handles=(*mark.handles, *(handle for _, handle in quantities[i]))) if values else mark)
    return confirmed


def _attrs_mark(attrs, node, handles):
    group, number = attrs.get("OAC_GRP", ""), attrs.get("OAC_ID", "")
    if group and number:
        # 두 속성을 함께 쓰는 도면에서 그룹명만으로는 조합 실외기를 구별할 수 없다.
        return Mark(f"{group}/{number}", node.kind, None, 1, node.at, 0, handles)
    if attrs.get("NO") and attrs.get("CAP") and _number(attrs["NO"]):
        return Mark(attrs["NO"], node.kind, _capacity(attrs["CAP"]), 1, node.at, 0, handles, attrs.get("INAME"),
                    direct_name_capacity=True)
    return None


def attribute_names(reader, marks=None):
    """장비와 이름표의 참조만 사용한다. 실외기와 실내기의 연결 참조는 사용하지 않는다."""
    by_handle = defaultdict(list)
    for i, node in enumerate(reader.nodes):
        if node.kind in ("OUTDOOR", "INDOOR", "UNIT") and node.role == "UNIT_LABEL":
            by_handle[node.handle.upper()].append(i)
    found = defaultdict(list)
    for indices in by_handle.values():
        for i in indices:
            node = reader.nodes[i]
            if mark := _attrs_mark((marks or {}).get(i, node.attribs), node, (node.handle,)):
                found[i].append(mark)
    inserts = reader.doc.modelspace().query("INSERT") if by_handle and "LATS_PARENT" in reader.doc.appids else ()
    for insert in inserts:
        if not insert.has_xdata("LATS_PARENT") or reader.role_of(insert) == "DEMOLITION":
            continue
        parents = [str(value).upper() for code, value in insert.get_xdata("LATS_PARENT") if code == 1005]
        if len(parents) != 1 or len(indices := by_handle.get(parents[0], ())) != 1:
            continue
        i = indices[0]
        attrs = {a.dxf.tag.upper(): a.dxf.text.strip() for a in insert.attribs if not a.is_invisible}
        if mark := _attrs_mark(attrs, reader.nodes[i], (insert.dxf.handle,)):
            found[i].append(mark)
    return {i: values[0] for i, values in found.items() if len({mark.name for mark in values}) == 1}


def attribute_membership(g, names):
    roots = defaultdict(list)
    for i, mark in names.items():
        if g.r.nodes[i].kind == "OUTDOOR":
            roots[mark.name].append(i)
    return {i: roots[mark.name][0] for i, mark in names.items()
            if g.r.nodes[i].kind == "INDOOR" and len(roots[mark.name]) == 1}


def _labels(reader, labels):
    # 가운데 정렬 TEXT는 삽입점 대신 정렬점을 써야 한다.
    direct = []
    for entity in reader.doc.modelspace().query("TEXT"):
        if reader.role_of(entity) == "DEMOLITION":
            continue
        p = entity.ocs().to_wcs(entity.get_placement()[1])
        h = entity.dxf.height
        if h > 0 and math.isfinite(p.x) and math.isfinite(p.y):
            direct.append(Label(entity.dxf.handle, "", entity.dxf.layer, reader.role_of(entity),
                                p.x, p.y, h, entity.dxf.text, "OTHER"))
    handles = {label.handle for label in direct}
    return direct + [label for label in labels if label.handle not in handles]


def schedule_powers(rows):
    powers = defaultdict(set)
    for row in rows:
        if row.kind in ("OUTDOOR_UNIT", "INDOOR_UNIT") and row.mark:
            if match := re.fullmatch(r"(\d+(?:\.\d+)?)HPEHP", "".join(row.mark.upper().split())):
                powers[float(match[1])].add(row.kind.removesuffix("_UNIT"))
    return powers


def scoped_ehp_schedule(reader, labels, kinds, rows):
    from . import cad_text

    current = schedule_powers(rows)
    if {kind for types in current.values() for kind in types} == {"INDOOR", "OUTDOOR"}:
        return rows
    tables = [box for box, kind in kinds.items() if kind == "table"]
    if not tables:
        return rows
    local = [replace(label, role="ANNOTATION") if label.role == "TITLE_BLOCK" and contains(tables, label.x, label.y) else label
             for label in _labels(reader, labels)]
    recovered = [row for row in cad_text.equipment_schedule(local) if schedule_powers([row]) and row not in rows]
    # 한 도곽에 실내기와 실외기 표가 함께 있으면 각 표 제목 아래의 장비 기호 열도 확인한다.
    for box in tables:
        cells = [label for label in local if contains([box], label.x, label.y)]
        titles = [(label, cad_text._title_kind(label.text)) for label in cells
                  if "히트펌프" in "".join(label.text.split()) or "EHP" in re.sub(r"[^A-Z]", "", label.text.upper())]
        for anchor in cells:
            if anchor.text.strip().upper() != "EHP":
                continue
            headers = [(title.y-anchor.y, kind) for title, kind in titles
                       if kind and title.y > anchor.y and abs(title.x-anchor.x) <= 2*title.height]
            values = [label.text.strip().upper() for label in cells
                      if label.layer == anchor.layer and abs(label.x-anchor.x) <= anchor.height
                      and .4*anchor.height < abs(label.y-anchor.y) <= 3*anchor.height
                      and re.fullmatch(r"\d+(?:\.\d+)?HP", label.text.strip().upper())]
            if len(values) == 1 and headers:
                distance, kind = min(headers)
                if sum(d == distance for d, _ in headers) != 1:
                    continue
                mark = values[0]+" EHP"
                if not any(row.kind == kind and row.mark and "".join(row.mark.split()) == "".join(mark.split())
                           for row in (*rows, *recovered)):
                    recovered.append(cad_text.ScheduleRow(kind, mark, None, None, None, None))
    return [*rows, *recovered]


def _numbered_ehp(reader, local, box, powers):
    if not powers:
        return []
    if reader.ehp_symbols is None:
        reader.ehp_symbols = []
        for entity in reader.doc.modelspace().query("CIRCLE"):
            if reader.role_of(entity) == "DEMOLITION":
                continue
            point = entity.ocs().to_wcs(entity.dxf.center)
            if entity.dxf.radius > 0:
                reader.ehp_symbols.append((entity.dxf.layer, (point.x, point.y), entity.dxf.radius, None, entity.dxf.handle))
        for entity in reader.doc.modelspace().query("LWPOLYLINE POLYLINE"):
            size = len(entity) if entity.dxftype() == "LWPOLYLINE" else len(entity.vertices)
            if size not in (5, 6, 7) or reader.role_of(entity) == "DEMOLITION":
                continue
            points, bad = geo.polyline_points(entity, Matrix44())
            if bad or len(points) not in (6, 7) or points[0][:2] != points[-1][:2] or any(p[2] for p in points):
                continue
            bounds = geo.box(points)
            center = ((bounds[0]+bounds[2])/2, (bounds[1]+bounds[3])/2)
            radius = max(bounds[2]-bounds[0], bounds[3]-bounds[1])/2
            reader.ehp_symbols.append((entity.dxf.layer, center, radius, [p[:2] for p in points], entity.dxf.handle))
    symbols = [symbol for symbol in reader.ehp_symbols if contains([box], *symbol[1])]
    result = []
    for anchor in local:
        if "".join(anchor.text.upper().split()) != "EHP":
            continue
        near = [label for label in local if label.group == anchor.group and label.layer == anchor.layer
                and abs(label.x-anchor.x) <= anchor.height
                and .4*anchor.height < abs(label.y-anchor.y) <= 3*anchor.height
                and re.fullmatch(r"\d+(?:\.\d+)?HP", "".join(label.text.upper().split()))]
        if len(near) != 1:
            continue
        capacity = _capacity("".join(near[0].text.upper().split()))
        kinds = powers.get(capacity, ())
        if not kinds:
            ranges = {kind: [value for value, types in powers.items() if types == {kind}]
                      for kind in ("INDOOR", "OUTDOOR")}
            # 용량의 표기가 달라도 일람표에서 두 장비 종류의 범위가 분리된 경우 종류만 읽는다.
            if all(ranges.values()) and max(ranges["INDOOR"]) < min(ranges["OUTDOOR"]):
                kinds = {kind for kind, values in ranges.items() if min(values) <= capacity <= max(values)}
        if len(kinds) != 1:
            continue
        ids = []
        mid = ((anchor.x+near[0].x)/2, (anchor.y+near[0].y)/2)
        for layer, center, radius, polygon, handle in symbols:
            if layer != anchor.layer or radius > 2*anchor.height or math.dist(center, mid) > 6*anchor.height:
                continue
            numbers = [label for label in local if label.layer == layer and
                       (geo.outline_distance((label.x, label.y), [polygon], True) == 0 if polygon else
                        math.dist((label.x, label.y), center) < radius)
                       and _number("".join(label.text.upper().split()))]
            if len(numbers) == 1:
                ids.append((math.dist(center, mid), numbers[0], handle))
        chosen = geo.nearest([(dist, i) for i, (dist, _, _) in enumerate(ids)], tie=anchor.height/10)
        handles = (anchor.handle, near[0].handle)
        name = ""
        if chosen is not None:
            _, identifier, handle = ids[chosen]
            name = "".join(identifier.text.upper().split())
            handles += (identifier.handle, handle)
        elif ids:
            continue
        existing = any(abs(label.x-anchor.x) <= anchor.height
                       and min(abs(label.y-anchor.y),abs(label.y-near[0].y)) <= 6*anchor.height and
                       "".join(label.text.split()).strip("[]()") == "기존"
                       for label in local)
        result.append(Mark(name, next(iter(kinds)), capacity, 1, (anchor.x, anchor.y), anchor.height,
                           handles, existing=existing))
    used = Counter(h for mark in result for h in mark.handles)
    return [mark for mark in result if all(used[h] == 1 for h in mark.handles)]


def _attribute_marks(reader, model_kinds):
    attributes = []
    has_attributes = {}

    def visit(entities, matrix, group, inherited, depth):
        if depth > 8:
            return
        for insert in entities.query("INSERT"):
            layer = inherited if insert.dxf.layer == "0" else insert.dxf.layer
            if reader.role.get(layer.casefold()) == "DEMOLITION" or insert.mcount != 1:
                continue
            cells = {a.dxf.tag.upper(): a for a in insert.attribs if not a.is_invisible}
            if {"NO", "CAP", "MNAME"} <= cells.keys():
                name, cap, form = ("".join(cells[key].dxf.text.upper().split()) for key in ("NO", "CAP", "MNAME"))
                kind = _kind(form, model_kinds)
                anchor = cells["MNAME"]
                at = matrix.transform(anchor.ocs().to_wcs(anchor.get_placement()[1]))
                height = matrix.transform_direction((0, anchor.dxf.height, 0)).magnitude
                if kind and _number(name) and _capacity(cap) is not None and height > 0:
                    handles = tuple(cells[key].dxf.handle for key in ("NO", "CAP", "MNAME"))
                    attributes.append(Mark(name, kind, _capacity(cap), 1, (at.x, at.y), height, handles,
                                           cells["INAME"].dxf.text if "INAME" in cells else None,
                                           group or insert.dxf.handle, direct_name_capacity=True))
            if reader._block_any(insert.dxf.name, has_attributes,
                                 lambda entity: entity.dxftype() == "INSERT" and bool(entity.attribs)) and (block := insert.block()):
                visit(block, insert.matrix44() @ matrix, group or insert.dxf.handle, layer, depth+1)
    visit(reader.doc.modelspace(), Matrix44(), "", "0", 0)
    return attributes


def _sheet_marks(reader, labels, box, model_kinds, powers, attribute_marks):
    attributes = [mark for mark in attribute_marks if contains([box], *mark.at)]
    used = {handle for mark in attributes for handle in mark.handles}
    local = [label for label in labels if contains([box], label.x, label.y) and label.height > 0]
    plain = _stacked_cells([label for label in local if label.handle not in used], model_kinds)
    # 속성 이름표의 수량도 같은 시트의 가장 가까운 왼쪽 이름표에서만 읽는다.
    return _quantities(attributes + plain + _numbered_ehp(reader, local, box, powers), local)


def _diagram_regions(borders, labels):
    for box in borders:
        titles = [(label, "".join(label.text.split())) for label in labels if contains([box], label.x, label.y)
                  and "계통도" in "".join(label.text.split())]
        pipe = [label for label, text in titles if re.fullmatch(
            r"(?:(?:냉[.,]?난방기?|냉매))?배관계통도(?:-\d+|\([^()]+\))?", text)]
        control = [label for label, text in titles if re.fullmatch(
            r"(?:냉[.,]?난방기?)?제어계통도(?:-\d+|\([^()]+\))?", text)]
        if not pipe:
            continue
        if not control:
            yield box
            continue
        # 같은 높이로 나란히 붙인 두 소제목은 두 패널의 중심을 가리킨다.
        if len(pipe) != 1 or len(control) != 1 or pipe[0].height != control[0].height:
            continue
        a, b = pipe[0], control[0]
        x, y, xx, yy = box
        if abs(a.y-b.y) <= a.height and abs(a.x-b.x) >= (xx-x)/3:
            cut = (a.x+b.x)/2
            yield (x, y, cut, yy) if a.x < b.x else (cut, y, xx, yy)
        elif abs(a.x-b.x) <= a.height and abs(a.y-b.y) >= (yy-y)/3:
            # 한 제목이 도곽 아래에 있을 때 위쪽 제목은 상단 패널의 시작점이다.
            bottom, top = sorted((a, b), key=lambda label: label.y)
            if bottom.y-y <= (yy-y)/8:
                cut = top.y+top.height
                yield (x, y, xx, cut) if a == bottom else (x, cut, xx, yy)
            elif yy-top.y <= (yy-y)/4:
                # 각 패널의 상단에 같은 제목 블록이 놓인 경우다.
                cut = bottom.y+bottom.height
                yield (x, cut, xx, yy) if a == top else (x, y, xx, cut)


def _diagram_marks(reader, labels, model_kinds, powers, borders, attribute_marks):
    marks = [mark for box in _diagram_regions(borders, labels)
             for mark in _sheet_marks(reader, labels, box, model_kinds, powers, attribute_marks)]
    by_name = defaultdict(list)
    for mark in marks:
        by_name[mark.name].append(mark)
    if set(by_name) == {""}:
        outside = [m for m in marks if m.kind == "OUTDOOR" and not m.existing]
        if len(outside) == 1 and outside[0].capacity is not None and any(m.kind == "INDOOR" for m in marks):
            name = f"{outside[0].capacity:g}HP"
            return {name: [replace(m, name=name, direct_name_capacity=False) for m in marks if m.kind == "INDOOR" or m == outside[0]]}
    return {name: values for name, values in by_name.items()
            if name and sum(mark.kind == "OUTDOOR" for mark in values) == 1 and any(mark.kind == "INDOOR" for mark in values)}


def _plan_names(marks, diagram):
    if len(diagram) != 1:
        return marks
    name, values = next(iter(diagram.items()))
    if not re.fullmatch(r"\d+(?:\.\d+)?HP", name) or any(m.name not in ("", name) for m in marks):
        return marks
    capacity = next(m.capacity for m in values if m.kind == "OUTDOOR")
    return [replace(m, name=name, direct_name_capacity=False) if not m.name and (m.kind == "INDOOR" or m.capacity == capacity and not m.existing)
            else m for m in marks]


def _fill_diagram_numbers(g, labels, diagram, plan_tags, borders, powers, model_kinds, attribute_marks):
    if not powers or len(diagram) < 2:
        return {}
    plan = [m for tags in plan_tags.values() for m in tags if m.kind == "INDOOR"]
    if any(not m.name or m.name not in diagram for m in plan):
        return {}
    physical = sum(kind == "INDOOR" and contains(plan_tags,*g.at[v]) for v,kind in g.kind.items())
    if sum(m.quantity for m in plan) != physical:
        return {}
    actual, declared = Counter(), Counter()
    for mark in plan:
        actual[mark.name,mark.capacity] += mark.quantity
    for name,marks in diagram.items():
        for mark in marks:
            if mark.kind == "INDOOR":
                declared[name,mark.capacity] += mark.quantity
    if declared-actual:
        return {}
    missing = actual-declared
    if not missing:
        return {}
    blank = [m for box in _diagram_regions(borders,labels)
             for m in _sheet_marks(g.r,labels,box,model_kinds,powers,attribute_marks)
             if m.kind == "INDOOR" and not m.name]
    expected = Counter()
    for (name,capacity),quantity in missing.items():
        expected[capacity] += quantity
    found = Counter()
    for mark in blank:
        found[mark.capacity] += mark.quantity
    if expected != found:
        return {}
    assignments = {}
    for capacity in found:
        names = [name for name,value in missing if capacity == value]
        if len(names) != 1:
            return {}
        assignments[capacity] = names[0]
    reasons = {}
    for mark in blank:
        name = assignments[mark.capacity]
        diagram[name].append(replace(mark,name=name,direct_name_capacity=False))
        reasons[name] = (f"계통도의 {mark.capacity:g}HP 실내기에 번호가 없습니다. 실제 평면도 장비와 "
                         f"용량별 수량을 대조해 {name}번 소속을 확인했습니다.")
    return reasons


def _fill_plan_numbers(g,diagram,plan_tags):
    reasons = {}
    for box,tags in plan_tags.items():
        indoors = [m for m in tags if m.kind == "INDOOR"]
        names = {m.name for m in indoors if m.name}
        if len(names) != 1 or not any(not m.name for m in indoors):
            continue
        name = next(iter(names))
        if name not in diagram:
            continue
        count = sum(g.kind[v] == "INDOOR" and contains([box],*g.at[v]) for v in g.kind)
        signature = _signature(indoors)
        if (count != sum(m.quantity for m in indoors) or not signature or
                [other for other,values in diagram.items() if _signature([m for m in values if m.kind == "INDOOR"]) == signature] != [name]):
            continue
        plan_tags[box] = [replace(m,name=name,direct_name_capacity=False) if m.kind == "INDOOR" and not m.name else m for m in tags]
        reasons[name] = f"번호가 빠진 평면 이름표는 실제 장비 수와 계통도의 용량 구성이 일치해 {name}번 소속으로 확인했습니다."
    return reasons


def _inventory_corrections(g, diagram, plan_tags, inside, rows):
    """실제 장비 수와 일람표의 용량별 총계로 원본 표기의 차이를 확인한다."""
    if set(inside) != set(diagram):
        return {}
    schedule = Counter()
    for row in rows:
        if row.kind == "INDOOR_UNIT" and row.cooling_kw and row.quantity and not row.ambiguous:
            schedule[row.cooling_kw] += row.quantity
    actual = {name: sum(g.kind[v] == "INDOOR" for verts,_,_ in parts for v in verts)
              for name,parts in inside.items()}
    if sum(schedule.values()) != sum(actual.values()) or not schedule:
        return {}
    selected, differences = {}, {}
    for name, quantity in actual.items():
        plan = [m for tags in plan_tags.values() for m in tags if m.name == name and m.kind == "INDOOR"]
        declared = [m for m in diagram[name] if m.kind == "INDOOR"]
        a,b = _signature(plan), _signature(declared)
        if not a or not b:
            return {}
        choices = {signature for signature in (a,b) if sum(count for _,count in signature) == quantity}
        if not choices:
            return {}
        selected[name] = a if a in choices else b
        if a != b:
            differences[name] = (a,b,choices)
    # 수량이 같은데 용량이 다른 계통이 여러 개면 일람표 총계만으로 각각의 오기를 정할 수 없다.
    if sum(len(choices) > 1 for _,_,choices in differences.values()) > 1:
        return {}
    total = Counter()
    for signature in selected.values():
        total.update(dict(signature))
    if total != schedule:
        ambiguous = [(name,choices) for name,(_,_,choices) in differences.items() if len(choices)>1]
        if len(ambiguous)!=1:
            return {}
        name,choices = ambiguous[0]
        alternate = next(value for value in choices if value != selected[name])
        revised = total-Counter(dict(selected[name]))+Counter(dict(alternate))
        if revised != schedule:
            return {}
        selected[name] = alternate
    describe = lambda signature: ", ".join(f"{capacity:g}kW {quantity}대" for capacity,quantity in signature)
    return {name: (f"계통도 {describe(b)}와 평면 이름표 {describe(a)}가 다릅니다. "
                   f"실제 장비 {actual[name]}대와 장비일람표의 용량별 수량이 {describe(selected[name])}와 일치합니다.",
                   selected[name])
            for name,(a,b,_) in differences.items()}


def _rows(items, point, tolerance):
    rows = []
    for item in sorted(items, key=lambda item: -point(item)[1]):
        if not rows or abs(point(item)[1]-point(rows[-1][0])[1]) > tolerance:
            rows.append([])
        rows[-1].append(item)
    return [sorted(row, key=lambda item: point(item)[0]) for row in rows]


def _arrays(items, point, pitch, tolerance):
    groups = []
    for item in sorted(items, key=lambda item: point(item)[0]):
        if not groups or point(item)[0]-point(groups[-1][-1])[0] > pitch:
            groups.append([])
        groups[-1].append(item)
    return [_rows(group, point, tolerance) for group in groups]


def _outdoor_names(g, units, tags, diagram):
    from . import cad_sheets

    if not units or len(units) != len(tags):
        return {}
    if any(tag.name not in diagram or next(m.capacity for m in diagram[tag.name] if m.kind == "OUTDOOR") != tag.capacity
           for tag in tags):
        return {}
    bounds, cache = {}, {}
    for v in units:
        node = g.r.nodes[v[1]]
        body = node.bounds
        if not body and not node.group:
            entity = g.r.doc.entitydb.get(node.handle)
            if entity is not None and entity.dxftype() == "INSERT" and (block := entity.block()):
                try:
                    extent = cad_sheets._local_bounds(block.block_record,block,cache)
                    body = geo.box([(p.x,p.y) for p in entity.matrix44().transform_vertices(extent.cube_vertices())])
                except (ValueError,TypeError,AttributeError):
                    pass
        if not body:
            return {}
        bounds[v] = body
    center = lambda v: ((bounds[v][0]+bounds[v][2])/2,(bounds[v][1]+bounds[v][3])/2)
    point = lambda mark: mark.at
    widths = [max(b[2]-b[0],b[3]-b[1]) for b in bounds.values()]
    width, height = median(widths), median(tag.height for tag in tags)
    hardware = _arrays(units, center, 2.5*width, .5*width)
    callouts = _arrays(tags, point, 9*height, height)
    signature = lambda rows: tuple(map(len, rows))
    area = lambda v: (bounds[v][2]-bounds[v][0])*(bounds[v][3]-bounds[v][1])
    result = {}
    for group in hardware:
        candidates = [array for array in callouts if signature(array) == signature(group)]
        if len(candidates) != 1 or sum(signature(other) == signature(group) for other in hardware) != 1:
            continue
        pairs = [(v, mark) for row, labels in zip(group, candidates[0]) for v, mark in zip(row, labels)]
        # 다른 크기의 장비가 있을 때 용량의 순서와 반대인 배열은 확정하지 않는다.
        if any(area(v) > 1.25*area(w) and a.capacity < b.capacity for v, a in pairs for w, b in pairs):
            continue
        for row, labels in zip(group, candidates[0]):
            result.update(zip(row, labels))
    if not result:
        # 조합 실외기 기초대의 높이가 달라도 같은 열에 놓인 장비와 이름표는 열의 수와 간격으로 대조할 수 있다.
        cols = _rows(units, lambda v: (center(v)[1],center(v)[0]), .25*width)
        label_cols = _rows(tags, lambda mark: (point(mark)[1],point(mark)[0]), height)
        if len(cols) > 1 and signature(cols) == signature(label_cols):
            pairs = [(v,mark) for col,marks in zip(cols,label_cols) for v,mark in zip(col,marks)]
            offsets = [center(v)[0]-mark.at[0] for v,mark in pairs]
            if (max(offsets)-min(offsets) <= max(height,.1*width)
                    and not any(area(v) > 1.25*area(w) and a.capacity < b.capacity for v,a in pairs for w,b in pairs)):
                result.update(pairs)
    return result


def _components(g):
    seen = set()
    for v in list(g.kind):
        if v not in seen:
            verts, edges = g.component(v)
            seen.update(verts)
            yield verts, edges


def _exclude_existing(g, labels, tags, box, attrs):
    from . import cad_sheets

    candidates = {}
    cache = {}
    for v in g.kind:
        if v[0] != "n" or g.kind[v] != "INDOOR" or g.adj[v] or v[1] in attrs:
            continue
        node = g.r.nodes[v[1]]
        if node.hint or not contains([box], *node.at):
            continue
        body = node.bounds
        if body is None and not node.group and node.physical:
            entity = g.r.doc.entitydb.get(node.handle)
            if entity is not None and entity.dxftype() == "INSERT" and (block := entity.block()) is not None:
                try:
                    extent = cad_sheets._local_bounds(block.block_record, block, cache)
                    body = geo.box([(p.x,p.y) for p in entity.matrix44().transform_vertices(extent.cube_vertices())])
                except (ValueError, TypeError, AttributeError):
                    continue
        if body is not None:
            candidates[v] = body
    choices, reverse = defaultdict(list), defaultdict(list)
    markers = [label for label in labels if contains([box], label.x, label.y)
               and "".join(label.text.split()).strip("*[]()") == "기존설치"]
    for i, marker in enumerate(markers):
        for v, body in candidates.items():
            distance = geo.box_distance((marker.x, marker.y), body)
            if distance <= max(body[2]-body[0], body[3]-body[1], 3*marker.height):
                choices[i].append((distance, v))
                reverse[v].append((distance, i))
    for i, options in choices.items():
        v = geo.nearest(options, tie=g.tie)
        if v is None or geo.nearest(reverse[v], tie=g.tie) != i:
            continue
        body = candidates[v]
        distance = geo.box_distance((markers[i].x, markers[i].y), body)
        if any(tag.kind == "INDOOR" and geo.box_distance(tag.at, body) <= distance+tag.height for tag in tags):
            continue
        g.kind[v] = "EXISTING_UNIT"
        g.name_reasons[v] = "기존 설치 표시가 있고 연결 배관과 장비 이름표를 찾지 못했습니다."


def _bind_plan_marks(g, tags, box, attrs):
    """실제 배관과 닿는 장비가 이름표를 유일하게 가리킬 때 종류와 소속을 읽는다."""
    from . import cad_graph as cg

    tags = [tag for tag in tags if not (tag.kind == "OUTDOOR" and tag.existing)]
    hp_units = {i:hp for i,hp in g.r.hp_units.items() if hp and g.r.nodes[i].bounds
                and contains([box],*g.r.nodes[i].at)}
    for tag in tags:
        if tag.kind != "OUTDOOR" or tag.capacity is None:
            continue
        candidates = [i for i,hp in hp_units.items() if hp[0] <= tag.capacity <= hp[1]]
        if len(candidates) != 1:
            continue
        i = candidates[0]
        hp,node = hp_units[i],g.r.nodes[i]
        if (sum(m.kind == "OUTDOOR" and m.capacity is not None and hp[0] <= m.capacity <= hp[1] for m in tags) != 1
                or node.hint and node.hint != "OUTDOOR" or node.clues-{"OUTDOOR"}
                or i in attrs and attrs[i].name != tag.name):
            continue
        node.clues.add("OUTDOOR")
        v = g._vertex(("n",i))
        g.kind[v] = "OUTDOOR"
        if tag.name:
            attrs.setdefault(i,tag)
    by_unit, by_mark = defaultdict(list), defaultdict(list)
    def block_key(node):
        entity = g.r.doc.entitydb.get(node.handle)
        return (node.layer, entity.dxf.name) if entity is not None and entity.dxftype() == "INSERT" else None

    repeated = {block_key(node) for node in g.r.nodes if node.physical and node.kind in ("INDOOR", "UNIT")
                and contains([box], *node.at)} - {None}
    for i, node in enumerate(g.r.nodes):
        v = ("n", i)
        kind = g.kind.get(v, node.kind)
        if kind not in ("INDOOR", "OUTDOOR", "UNIT"):
            continue
        if not contains([box], *node.at) or not (node.physical or node.bounds and block_key(node) in repeated):
            continue
        for i, tag in enumerate(tags):
            if tag.quantity != 1 or kind not in ("UNIT", tag.kind):
                continue
            if node.group and tag.group not in ("", node.group, node.handle):
                continue
            distance = geo.box_distance(tag.at, node.bounds) if node.bounds else math.dist(tag.at, node.at)
            if distance <= max(cg.MARK_MM*g.port_tol, 22*tag.height):
                by_unit[v].append((distance, i))
                by_mark[i].append((distance, v))
    outdoors = {}
    for v, options in by_unit.items():
        i = geo.nearest(options, tie=g.tie)
        if i is None or geo.nearest(by_mark[i], tie=g.tie) != v:
            continue
        tag = tags[i]
        node = g.r.nodes[v[1]]
        if node.hint and node.hint != tag.kind or node.clues-{tag.kind}:
            continue
        if v[1] in attrs and attrs[v[1]].name != tag.name:
            continue
        # 실외기 이름표가 다른 배열에 모인 경우 배열 전체를 대조한 뒤 실외기에 붙인다.
        if tag.kind == "OUTDOOR" and g.kind.get(v) != "OUTDOOR":
            hp = g.r.hp_units.get(v[1])
            capacity_match = hp and tag.capacity is not None and hp[0] <= tag.capacity <= hp[1]
            if not capacity_match and (not node.bounds or geo.box_distance(tag.at, node.bounds) > 2*tag.height):
                continue
            if capacity_match:
                node.clues.add("OUTDOOR")
                g._vertex(v)
                g.kind[v] = "OUTDOOR"
        if tag.kind == "INDOOR":
            node.clues.add(tag.kind)
            g._vertex(v)
            g.kind[v] = tag.kind
            if tag.name:
                attrs.setdefault(v[1], tag)
                g.system_names[v] = tag.name
        else:
            outdoors[v] = tag
    if len(outdoors) == sum(tag.kind == "OUTDOOR" for tag in tags):
        for v, tag in outdoors.items():
            node = g.r.nodes[v[1]]
            node.clues.add("OUTDOOR")
            g._vertex(v)
            g.kind[v] = "OUTDOOR"
            if tag.name:
                attrs.setdefault(v[1], tag)
    # 속성 없는 삽입 이름표를 실제 장비로 세지 않는다.
    mark_groups = {tag.group for tag in tags if tag.group}
    for node in g.r.nodes:
        if node.kind == "UNIT" and not node.physical and not node.hint and node.handle in mark_groups:
            node.hint = "MARK"


def _component_tags(g, components, tags, box):
    from . import cad_graph as cg

    choices = defaultdict(list)
    for tag in tags:
        options = []
        for i, (verts, _) in enumerate(components):
            units = [g.r.nodes[v[1]] for v in verts if g.kind[v] == "INDOOR" and v[0] == "n"]
            if not units or not all(contains([box], *n.at) for n in units):
                continue
            distance = min(geo.box_distance(tag.at,n.bounds) if n.bounds else math.dist(tag.at,n.at) for n in units)
            if distance <= max(cg.MARK_MM*g.port_tol,22*tag.height):
                options.append((distance,i))
        chosen = geo.nearest(options,tie=g.tie)
        if chosen is not None:
            choices[chosen].append(tag)
    return choices


def _classify_component_units(g, frames, plan_tags, diagram, attrs):
    for verts, edges in _components(g):
        if not edges or len(edges) != len(verts)-1:
            continue
        candidates = [v for v in verts if v[0] == "n" and g.kind[v] in ("UNIT", "INDOOR")]
        unknown = [v for v in candidates if g.kind[v] == "UNIT"]
        if not unknown or len(unknown) == len(candidates):
            continue
        if any(len(g.adj[v]) != 1 or g.r.nodes[v[1]].hint or g.r.nodes[v[1]].clues-{"INDOOR"}
               or v[1] in g.r.hp_units or not (g.r.nodes[v[1]].physical or g.r.nodes[v[1]].bounds)
               for v in unknown):
            continue
        boxes = [box for box in frames if all(contains([box], *g.at[v]) for v in candidates)]
        if len(boxes) != 1:
            continue
        tags = [mark for mark in plan_tags[boxes[0]] if mark.kind == "INDOOR"]
        counts = Counter()
        for mark in tags:
            counts[mark.name] += mark.quantity
        names = [name for name, quantity in counts.items() if name in diagram and quantity == len(candidates)
                 and sum(mark.quantity for mark in diagram[name] if mark.kind == "INDOOR") == quantity]
        known = {attrs[v[1]].name for v in candidates if v[1] in attrs and attrs[v[1]].name}
        if len(names) != 1 or known != {names[0]}:
            continue
        for v in unknown:
            g.r.nodes[v[1]].clues.add("INDOOR")
            g.kind[v] = "INDOOR"
            g.system_names[v] = names[0]


def _explicit_inventory(g,frames,diagram,attrs):
    from . import cad_graph as cg

    owners = defaultdict(list)
    for v in g.kind:
        if (v[0] == "n" and g.kind[v] in ("OUTDOOR","INDOOR") and contains(frames,*g.at[v])
                and (owner := cg._owner(g.r.nodes[v[1]])) is not None):
            owners[owner].append(v)
    chosen = {}
    for owner,units in owners.items():
        roots = [v for v in units if g.kind[v] == "OUTDOOR"]
        indoors = [v for v in units if g.kind[v] == "INDOOR"]
        if len(roots) != 1 or not indoors or any(g.r.nodes[v[1]].owner_ambiguous for v in units):
            continue
        root = roots[0]
        options = [name for name,marks in diagram.items() if sum(m.quantity for m in marks if m.kind == "INDOOR") == len(indoors)]
        raw = getattr(g.r,"detected_marks",{}).get(root[1],{})
        if raw.get("NO") in options and any(m.kind == "OUTDOOR" and m.capacity == _capacity(raw.get("CAP",""))
                                           for m in diagram[raw["NO"]]):
            chosen[owner] = raw["NO"]
            continue
        votes = Counter(attrs[v[1]].name for v in indoors if v[1] in attrs and attrs[v[1]].name)
        if votes:
            name,count = votes.most_common(1)[0]
            if name in options and count > sum(votes.values())/2 and (len(options) == 1 or count >= 2):
                chosen[owner] = name
    counts = Counter(chosen.values())
    for owner,units in owners.items():
        if owner not in chosen or counts[chosen[owner]] != 1:
            for v in units:
                g.system_names.pop(v,None)
                g.unit_memberships.pop(v,None)
                g.name_reasons[v] = f"개체 연결 {owner}의 이름표 번호를 확인해야 합니다."
            continue
        name = chosen[owner]
        root = next(v for v in units if g.kind[v] == "OUTDOOR")
        declared = next(mark for mark in diagram[name] if mark.kind == "OUTDOOR")
        for v in units:
            floor = next((floor for box,floor in frames.items() if contains([box],*g.at[v])),None)
            original = attrs.get(v[1])
            raw = getattr(g.r,"detected_marks",{}).get(v[1],{})
            if raw.get("NO") and raw["NO"] != name:
                g.name_reasons[v] = f"이름표 번호 {raw['NO']}번과 도면의 개체 연결이 다릅니다. 실외기 소속 {name}번을 확인했습니다."
                g.r.detected_marks.pop(v[1],None)
                original = None
            tag = original if original and original.name == name else replace(declared,kind=g.kind[v],
                    capacity=declared.capacity if v==root else None,room=None,quantity=1,direct_name_capacity=False)
            attrs[v[1]] = tag
            g.system_names[v] = name
            g.unit_memberships[v] = {"handle":g.r.nodes[v[1]].handle,"kind":g.kind[v],"name":name,
                                     "floor":floor,"capacityValue":tag.capacity,"room":tag.room,"handles":list(tag.handles)}
        g.diagram_members[root] = [{"name":m.name,"kind":m.kind,"quantity":m.quantity,"capacityValue":m.capacity,
                                    "room":m.room,"x":m.at[0],"y":m.at[1],"handles":list(m.handles)}
                                   for m in diagram[name]]
    return {owner:name for owner,name in chosen.items() if counts[name] == 1}


def _signature(marks):
    counts = Counter()
    for mark in marks:
        if mark.capacity is None:
            return None
        counts[mark.capacity] += mark.quantity
    return tuple(sorted(counts.items()))


def _source_inventory(marks):
    counts, unknown = Counter(), 0
    for mark in marks:
        if mark.capacity is None or not math.isfinite(mark.capacity) or mark.capacity <= 0:
            unknown += mark.quantity
        else:
            counts[mark.capacity] += mark.quantity
    return tuple(sorted(counts.items())), unknown


def _diagram_networks(g, labels, model_kinds, powers, borders, attribute_marks):
    """계통도에서 실제 장비에 닿는 배관으로 묶인 용량별 대수를 읽는다."""
    from . import cad_graph as cg
    from . import cad_mark_roles

    networks = defaultdict(set)
    for box in _diagram_regions(borders, labels):
        tags = _sheet_marks(g.r, labels, box, model_kinds, powers, attribute_marks)
        if not tags:
            continue
        try:
            reader = cg._Reader(g.r.doc, g.r.role, {box: "계통도"}, borders)
            derived, marks = cad_mark_roles.infer(reader, labels, 1/g.port_tol, model_kinds, powers, attribute_marks)
            if derived:
                reader = cg._Reader(g.r.doc, g.r.role, {box: "계통도"}, borders,
                                    entity_roles=derived, context_marks=marks)
            diagram = cg._Graph(reader, 1/g.port_tol)
        except (ValueError, TypeError, AttributeError):
            continue
        units = [v for v in diagram.kind if v[0] == "n" and diagram.kind[v] in ("OUTDOOR", "INDOOR", "UNIT")
                 and reader.nodes[v[1]].physical and diagram.adj[v]]
        candidates = defaultdict(list)
        reverse = defaultdict(list)
        for v in units:
            node = reader.nodes[v[1]]
            for i, mark in enumerate(tags):
                distance = geo.box_distance(mark.at, node.bounds) if node.bounds else math.dist(mark.at, node.at)
                if distance <= cg.MARK_MM*g.port_tol and diagram.kind[v] in (mark.kind, "UNIT"):
                    candidates[v].append((distance, i))
                    reverse[i].append((distance, v))
        attached = {}
        for v, choices in candidates.items():
            i = geo.nearest(choices, tie=g.tie)
            if i is not None and geo.nearest(reverse[i], tie=g.tie) == v:
                attached[v] = tags[i]
        for v in units:
            if mark := reader.context_marks.get(reader.nodes[v[1]].handle):
                if mark.name:
                    attached[v] = mark
        for verts, edges in _components(diagram):
            members = [v for v in verts if v in units]
            if not members or any(v not in attached for v in members) or len(edges) != len(verts)-1:
                continue
            outside = [attached[v] for v in members if attached[v].kind == "OUTDOOR"]
            indoors = [attached[v] for v in members if attached[v].kind == "INDOOR"]
            if len(outside) == 1 and indoors and (signature := _signature(indoors)):
                networks[signature].add(outside[0].name)
    return networks


def _diagram_ratios(diagram, labels):
    ratios = {}
    for name, members in diagram.items():
        root = next(mark for mark in members if mark.kind == "OUTDOOR")
        values = [(float(match[1]), 10**-len(match[2] or "")) for label in labels
                  if abs(label.x-root.at[0]) <= root.height and abs(label.y-root.at[1]) <= 12*root.height
                  and (match := re.fullmatch(r"(\d+(?:\.(\d+))?)%+", "".join(label.text.split())))]
        if len(set(values)) == 1:
            ratio, precision = values[0]
            if root.capacity:
                ratios[name] = (root.capacity, ratio, precision)
    return ratios


def _correct_name(members, quantity, networks, diagram=None, ratios=None):
    """평면도의 같은 배관에 속한 다수 이름과 계통도의 실제 연결이 한 오기와 어긋날 때만 교정한다."""
    names = Counter()
    for mark in members:
        if mark.name:
            names[mark.name] += mark.quantity
    if len(names) != 2 or sum(mark.quantity for mark in members) != quantity:
        return None
    majority, count = names.most_common(1)[0]
    if count < 2:
        return None
    other = next(name for name in names if name != majority)
    candidates = networks.get(_signature(members), set())
    if sum(names.values())-count == 1 and candidates == {majority}:
        return majority, f"이름표 번호 {other}번과 {majority}번이 다릅니다. 같은 배관의 장비와 계통도 배관이 {majority}번에 이어집니다."
    signature = _signature(members)
    if not signature or not diagram or not ratios or majority not in diagram or candidates - {majority}:
        return None
    total = sum(capacity*count for capacity,count in signature)
    matching = {name for name,(capacity,ratio,precision) in ratios.items()
                if abs(total/capacity*100-ratio) <= precision+1e-6}
    inventory = _signature([mark for mark in diagram[majority] if mark.kind == "INDOOR"])
    if not inventory or matching != {majority}:
        return None
    actual, expected = Counter(dict(signature)), Counter(dict(inventory))
    if not expected-actual and sum((actual-expected).values()) <= sum(names.values())-count:
        _, ratio, _ = ratios[majority]
        return majority, (f"이름표 번호 {other}번과 {majority}번이 다릅니다. 실제 배관의 장비와 계통도 및 "
                          f"표기된 용량 비율 {ratio:g}%가 {majority}번에 일치합니다.")
    return None


def _complete_floor_marks(g, components, tags, box, choices, diagram, ratios):
    """수량이 모두 맞는 한 층의 이름표 중 일부가 멀리 놓였을 때 남은 용량 구성을 대조한다."""
    if not ratios or any(m.quantity != 1 for m in tags):
        return
    quantities = {}
    for i,(verts,_) in enumerate(components):
        units = [v for v in verts if g.kind[v] == "INDOOR" and v[0] == "n"]
        if units and all(contains([box],*g.at[v]) for v in units):
            quantities[i] = len(units)
    if sum(quantities.values()) != len(tags):
        return
    if any(len(choices.get(i,[])) > n for i,n in quantities.items()):
        return
    used = {mark for values in choices.values() for mark in values}
    pending = [mark for mark in tags if mark not in used]
    while pending:
        filled = False
        for i,quantity in quantities.items():
            current = choices.get(i,[])
            gap = quantity-len(current)
            if not current or gap <= 0 or gap > len(pending):
                continue
            if gap == len(pending):
                choices[i] = current+pending
                return
            if math.comb(len(pending),gap) > 10000:
                continue
            options = []
            for combo in combinations(pending,gap):
                members = current+list(combo)
                names = Counter(m.name for m in members if m.name)
                if not names or len(names) > 2:
                    continue
                name,count = names.most_common(1)[0]
                if name not in diagram or count <= len(members)/2:
                    continue
                signature = _signature(members)
                expected = _signature([m for m in diagram[name] if m.kind == "INDOOR"])
                if (signature and signature == expected and len(names) == 1) or _correct_name(
                        members,quantity,{},diagram,ratios):
                    options.append(combo)
            if len(options) == 1:
                choices[i] = current+list(options[0])
                pending = [mark for mark in pending if mark not in options[0]]
                filled = True
        if not filled:
            return


def _floor_members(g, components, tags, box, diagram, attrs, networks, ports=None, ratios=None):
    choices = _component_tags(g, components, tags, box)
    _complete_floor_marks(g,components,tags,box,choices,diagram,ratios)
    counts, label_counts, resolved, unresolved = Counter(), Counter(), {}, []
    disputed = set()
    for mark in tags:
        if mark.name:
            label_counts[mark.name] += mark.quantity
    for i, (verts, _) in enumerate(components):
        units = [v for v in verts if v[0] == "n" and g.kind[v] == "INDOOR"]
        if not units or not all(contains([box], *g.at[v]) for v in units):
            continue
        direct = [attrs[v[1]] for v in units if v[1] in attrs]
        if direct and len(direct) == len(units):
            choices[i] = list(dict.fromkeys(direct))
        names = {mark.name for mark in choices.get(i, []) if mark.name}
        attributed = {mark.name for mark in direct}
        port = _component_port(g, verts, ports or {})
        if port and port[0] in diagram and port[0] in names | attributed:
            name = port[0]
            conflicts = (names | attributed) - {name}
            if conflicts:
                correction = _correct_name(choices[i], len(units), networks(), diagram, ratios)
                if not correction or correction[0] != name:
                    disputed.update(names | attributed)
                    g.name_reasons.update((v, f"입상 P{name}과 이름표 {', '.join(sorted(conflicts))}의 소속을 확인해야 합니다.")
                                          for v in units)
                    continue
                g.name_reasons.update((v, correction[1]) for v in units)
            resolved[i] = name
            counts[name] += len(units)
        elif len(names | attributed) == 1 and (name := next(iter(names | attributed))) in diagram:
            resolved[i] = name
            counts[name] += len(units)
        elif len(names) == 2 and attributed <= names and (corrected := _correct_name(
                choices[i], len(units), networks(), diagram, ratios)) and corrected[0] in diagram:
            name, reason = corrected
            resolved[i] = name
            counts[name] += len(units)
            g.name_reasons.update((v, reason) for v in units)
        elif names or attributed:
            disputed.update(names | attributed)
            g.name_reasons.update((v, f"이름표 {', '.join(sorted(names | attributed))}의 소속을 확인해야 합니다.") for v in units)
        elif not names and not attributed:
            unresolved.append((i, len(units)))
    # 같은 층에서 두 자료의 수량이 일치하고 남은 장비가 한 계통의 부족분과 정확히 맞을 때만 소속을 채운다.
    assigned_tags = {mark for marks in choices.values() for mark in marks}
    unattached = [mark for mark in tags if mark not in assigned_tags]
    missing = {name: quantity-counts[name] for name, quantity in label_counts.items()
               if name in diagram and name not in disputed and quantity > counts[name]
               and sum(mark.quantity for mark in unattached if mark.name == name) == quantity-counts[name]
               and sum(m.quantity for m in diagram[name] if m.kind == "INDOOR") == quantity}
    if len(missing) == 1 and sum(n for _, n in unresolved) == next(iter(missing.values())):
        name = next(iter(missing))
        resolved.update((i, name) for i, _ in unresolved)
    return [(components[i][0], name, choices.get(i) or [m for m in unattached if m.name == name])
            for i, name in resolved.items()]


def _single_end(g, verts):
    ends = [v for v in verts if g.kind[v] in ("OPEN", "PASS", "JOIN") and len(g.adj[v]) == 1]
    if len(ends) == 1:
        return ends[0], None
    if len(ends) != 2 or any(g.kind[v] != "OPEN" for v in ends):
        return None, None
    # 같은 직선 위에서 겹친 두 관은 배관이 중간에서 여러 선으로 나뉘어 있어도 한 접속 위치로 다룬다.
    tails = []
    for end in ends:
        v,previous,edges,vertices = end,None,[],[end]
        while v == end or v[0] == "join" and g.kind[v] == "JOIN" and len(g.adj[v]) == 2:
            choices = [e for e in g.adj[v] if e != previous]
            if len(choices) != 1 or choices[0] in edges:
                return None,None
            e = choices[0]
            if g.edges[e][2][0] != "pipe" or e in g.parallel:
                return None,None
            edges.append(e)
            v,previous = g.other(e,v),e
            if v in vertices:
                return None,None
            vertices.append(v)
        if v[0] != "join" or len(g.adj[v]) != 3:
            return None,None
        tails.append((v,edges,vertices))
    if tails[0][0] != tails[1][0]:
        return None,None
    joint = tails[0][0]
    _,long,outer = max(tails,key=lambda item:math.dist(g.at[item[2][0]],g.at[joint]))
    _,short,inner = next(item for item in tails if item[1] is not long)
    a,b = outer[0],inner[0]
    pipes = [g.r.pipes[g.edges[e][2][1]] for e in (*long,*short)]
    if (len({(p.layer,p.group) for p in pipes}) != 1 or any(p.bad or len(p.points)!=2 or p.points[0][2]
            or p.handle in g.r.pipe_ends or p.handle in g.r.pipe_owners for p in pipes)):
        return None,None
    for path in (outer,inner):
        positions = [geo.project(g.at[v],(*g.at[joint],0),(*g.at[a],0)) for v in path]
        if any(d > g.tie for d,_ in positions) or any(t <= u for (_,t),(_,u) in zip(positions,positions[1:])):
            return None,None
    return a,(joint,a,b,long,short)


def _collapse_end(g, collapse):
    if collapse is None:
        return
    joint, end, short_end, long, short = collapse
    for e in short:
        a,b,_ = g.edges[e]
        g.adj[a].remove(e)
        g.adj[b].remove(e)
    g.kind[joint] = "JOIN"
    g.parallel[long[0]] = short
    # 긴 경로 전체 길이와 짧은 경로의 합으로 길이 평균을 계산한다.
    g.paired_lengths[long[0]] = math.dist(g.at[joint],g.at[end])
    g.end_aliases[end].append(g.at[short_end])


def normalize_ends(g):
    """겹친 같은 직선의 두 끝은 수동 연결과 자동 연결 전에 같은 자리로 정리한다."""
    for verts, edges in _components(g):
        if len(edges) == len(verts)-1 and any(g.kind[v] in ("INDOOR", "OUTDOOR") for v in verts):
            _, collapse = _single_end(g, verts)
            if collapse:
                _,a,b,_,_ = collapse
                selected = [v for v in (a,b) if any(math.dist(p,g.at[v]) <= g.tie for p in g.r.manual_link_points)]
                if len(selected) == 1:
                    _collapse_end(g, collapse)


def _floor_levels(g,frames):
    floors = set(frames.values())
    levels = {floor: int(floor[:-1]) for floor in floors if re.fullmatch(r"\d+층", floor)}
    above = sorted(levels.values())
    levels.update((floor, 1-int(floor[2:-1])) for floor in floors if re.fullmatch(r"지하\d+층", floor))
    if (above and "옥상" in floors and not g.r.unconfirmed_plan and above == list(range(min(above),max(above)+1))
            and (min(above)==1 or len(above)>1)):
        levels["옥상"] = max(above)+1
    return levels


def _riser_row(g, a, b, delta, reason, handles):
    points = [list(x/g.port_tol for x in g.at[v]) for v in (a, b)]
    key = "RISER-" + sha256(repr((points, delta, sorted(set(handles)), reason)).encode()).hexdigest()[:16]
    return {"from": points[0], "to": points[1], "floors": delta, "candidate": key}


def automatic_link_key(points):
    return "AUTO-" + sha256(repr(points).encode()).hexdigest()[:16]


def _manual_end(g, vertex, aliases=True):
    points = (g.at[vertex], *g.end_aliases.get(vertex, ())) if aliases else (g.at[vertex],)
    vertices = g.component(vertex)[0] if g.manual_link_targets else set()
    for point in g.r.manual_link_points:
        target = g.manual_link_targets.get(point)
        if target is not None:
            if target in vertices or any(math.dist(g.at[target], p) <= g.tie for p in points):
                return True
        elif any(math.dist(point, p) <= 500*g.port_tol for p in points):
            return True
    return False


def _riser_recommendation(g, root, a, b, delta, reason, handles, source=(), strong=False, collapses=(), offer=True,
                          choice_group=None, allow_confirmation=True):
    from . import cad_graph as cg

    if a in g.note_terminal_kinds or b in g.note_terminal_kinds or {a, b} & g.recorded_riser_ends:
        return False
    row = _riser_row(g, a, b, delta, reason, handles)
    key = row["candidate"]
    points = (row["from"], row["to"])
    received = [h for h in g.confirmations if h.get("candidate") == key]
    if not received and not offer:
        return False
    record = cg._link_record(g, row, a, b)
    if allow_confirmation and key not in g.blocked_riser_candidates and [cg.cad_connections.link_fields(h) for h in received] == [row] and not any(
            any(math.dist(p, q) <= 1 for p in points for q in (h["from"], h["to"]))
            for h in g.confirmations if h.get("candidate") != key
            and str(h.get("candidate", "")).startswith("RISER-")):
        for collapse in collapses:
            _collapse_end(g, collapse)
        for v in (a, b):
            if g.kind[v] in ("OPEN", "PASS"):
                g.kind[v] = "PASS"
        edge = g._edge(a, b, ("riser", delta))
        g.directed_risers.add(edge)
        g.unmeasured.add(edge)
        g.applied_links[root].append(record)
        g.confirmations.remove(received[0])
        return True
    if offer:
        g.suggestions.setdefault(root, []).append({**record, "reason": reason, "strong": strong,
                                              "choiceGroup": choice_group,
                                              "evidenceHandles": sorted({h for m in source for h in m.handles} or set(handles)),
                                              "evidence": [list(x/g.port_tol for x in m.at) for m in source],
                                              "evidenceLabels": [f"{m.name} {'실외기' if m.kind == 'OUTDOOR' else '실내기'} {m.quantity}대"
                                                                 for m in source]})
    return False


def _weak_risers(g, roots, parts, levels, diagram, reason, confirmations_only=False):
    from . import cad_graph as cg

    if len(roots) != 1:
        return
    root, mark, roof = roots[0]
    if roof not in levels or mark.existing:
        return

    def eligible(vertices, edges, allowed):
        return (len(edges) == len(vertices)-1 and not (g.directed_risers | g.auto_risers).intersection(edges)
                and not any(g.kind[v] in ("OUTDOOR", "INDOOR", "UNIT", "PENDING_UNIT") and g.kind[v] != allowed for v in vertices)
                and not any(cg._owner(g.r.nodes[v[1]]) is not None for v in vertices if v[0] == "n")
                and not any(g.edges[e][2][0] == "pipe" and g.r.pipes[g.edges[e][2][1]].handle in
                            (g.r.pipe_ends.keys() | g.r.pipe_owners.keys()) for e in edges))

    def ends(vertices):
        return [v for v in sorted(vertices) if g.kind[v] in ("OPEN", "PASS") and len(g.adj[v]) == 1]

    upper, upper_edges = g.component(root)
    if not eligible(upper, upper_edges, "OUTDOOR"):
        return
    # 끝 하나가 없는 경우 실제 실외기 기호를 직접 접속할 위치로 확인한다.
    a_ends = ends(upper) if upper_edges else [root]
    choices = []
    for verts, members, floor in parts:
        lower, lower_edges = g.component(next(iter(verts)))
        if (floor not in levels or roof == floor or upper & lower or not lower_edges or not members
                or any(m.existing for m in members) or not eligible(lower, lower_edges, "INDOOR")):
            continue
        b_ends = ends(lower)
        handles = (*mark.handles, *(h for m in members for h in m.handles), *(h for m in diagram for h in m.handles))
        for a in a_ends:
            for b in b_ends:
                if not confirmations_only and any(_manual_end(g, v) for v in (a,b)):
                    continue
                choices.append((a, b, levels[floor]-levels[roof], handles))
    keys = {_riser_row(g, a, b, delta, reason, handles)["candidate"] for a,b,delta,handles in choices}
    selected = sum(h.get("candidate") in keys for h in g.confirmations)
    choice_group = "RISER-" + sha256(repr((g.at[root], mark.handles)).encode()).hexdigest()[:16]
    for a,b,delta,handles in choices:
        if _riser_recommendation(g, root, a, b, delta, reason, handles, diagram,
                                 choice_group=choice_group, allow_confirmation=selected <= 1, offer=not confirmations_only):
            if len(parts) > 1:
                g.riser_pending_parts.append((root, g.applied_links[root][-1], [verts for verts, _, _ in parts]))
            # 같은 실외기의 다른 접속 위치는 재분석한 뒤에만 다시 고를 수 있다.
            g.suggestions[root] = [row for row in g.suggestions.get(root, ())
                                   if not row["candidate"].startswith("RISER-")]
            return


def _ehp_assemblies(g, frames, plan_tags, diagram, attrs):
    from . import cad_graph as cg

    for box, tags in plan_tags.items():
        tags = [m for m in tags if m.kind == "OUTDOOR" and m.name in diagram and not m.existing
                and (entity := g.r.doc.entitydb.get(m.handles[0])) is not None and entity.dxftype() == "TEXT"
                and entity.dxf.text.strip().upper() == "EHP"]
        if not tags:
            continue
        surfaces = geo.BoxIndex(2000*g.port_tol)
        for entity in g.r.doc.modelspace().query("LINE"):
            if g.r.role_of(entity) not in (None, "UNKNOWN", "UNIT_LABEL", "ANNOTATION"):
                continue
            points, bad = geo.polyline_points(entity, Matrix44())
            if not bad and len(points) == 2 and all(contains([box],*p[:2]) for p in points):
                if math.dist(points[0][:2],points[1][:2]) > g.port_tol:
                    surfaces.add(geo.box(points),(entity.dxf.handle,entity.dxf.layer,*points))
        candidates = []
        for verts,edges in _components(g):
            if (not edges or len(edges) != len(verts)-1 or
                    any(g.kind[v] not in ("OPEN","JOIN","BRANCH") or not contains([box],*g.at[v]) for v in verts)
                    or any(g.edges[e][2][0] != "pipe" or
                           (p := g.r.pipes[g.edges[e][2][1]]).bad or
                           p.handle in g.r.pipe_ends or p.handle in g.r.pipe_owners for e in edges)):
                continue
            ends = [v for v in verts if len(g.adj[v]) == 1 and g.kind[v] == "OPEN"]
            if len(ends) < 3:
                continue
            feeds, outlets = [], []
            for v in ends:
                p = g.at[v]
                start,_,(_,index) = g.edges[g.adj[v][0]]
                q = g.r.pipes[index].points[1 if start == v else -2][:2]
                hits = [(h,layer,a,b) for h,layer,a,b in surfaces.near(p,g.port_tol)
                        if geo.project(p,a,b)[0] <= g.port_tol and abs((q[0]-p[0])*(b[0]-a[0])+
                         (q[1]-p[1])*(b[1]-a[1])) <= 1e-6*math.dist(p,q)*math.dist(a[:2],b[:2])]
                if len(hits) == 1:
                    feeds.append((v,*hits[0]))
                elif not hits:
                    outlets.append(v)
            if len(feeds) < 2 or len({f[1] for f in feeds}) != len(feeds):
                continue
            if len({f[2] for f in feeds}) != 1:
                continue
            points = [g.at[f[0]] for f in feeds]
            axes = [i for i in (0,1) if max(p[i] for p in points)-min(p[i] for p in points) <= g.tie]
            if len(axes) != 1:
                continue
            axis = axes[0]
            exterior = [v for v in outlets if abs(g.at[v][axis]-points[0][axis]) > g.tie]
            if len(exterior) != 1 or len(ends) != len(feeds)+len(outlets):
                continue
            complete = len(outlets) == 1
            body = geo.box([p for _,_,_,a,b in feeds for p in (a,b)])
            matches = [mark for mark in tags if geo.box_distance(mark.at,body) <= 22*mark.height
                       and body[1-axis]-mark.height <= mark.at[1-axis] <= body[3-axis]+mark.height
                       and any(m.kind == "OUTDOOR" and m.capacity == mark.capacity for m in diagram[mark.name])]
            if len(matches) == 1:
                candidates.append((verts,edges,feeds,exterior[0],matches[0],complete))
        counts = Counter(mark.name for _,_,_,_,mark,_ in candidates)
        for verts,edges,feeds,outlet,mark,complete in candidates:
            if counts[mark.name] != 1 or any(
                    g.kind[v] == "OUTDOOR" and contains([box], *g.at[v]) and
                    (v[1] in attrs and attrs[v[1]].name == mark.name or
                     math.dist(g.at[v], g.at[feeds[0][0]]) <= g.port_tol)
                    for v in g.kind):
                continue
            root = ("n",len(g.r.nodes))
            first = min(feeds,key=lambda f:g.at[f[0]])
            g.r.nodes.append(cg.Node(first[1],"",first[2],"UNIT_LABEL",g.at[first[0]],{}, {},
                                     physical=True,clues={"OUTDOOR"}))
            g._vertex(root)
            attrs[root[1]] = mark
            if not complete:
                feed = first[0]
                edge, = g.adj[feed]
                a,b,what = g.edges[edge]
                g.adj[feed].clear()
                g.kind[feed] = "PASS"
                g.adj[root] = [edge]
                g.edges[edge] = (root if a == feed else a, root if b == feed else b, what)
                g.module_outlets[root] = outlet
                g.name_reasons[root] = "조합 실외기 이름표와 실제 모듈 배관을 확인했지만 일부 접속점을 확인해야 합니다."
                continue
            # 합류점에서 출구까지의 공통 배관은 길이와 굽힘 계산에 남긴다.
            common, edge, joint = set(), g.adj[outlet][0], outlet
            while True:
                common.add(edge)
                joint = g.other(edge, joint)
                if len(g.adj[joint]) != 2:
                    break
                edge = next(e for e in g.adj[joint] if e != edge)
            a,b,what = g.edges[edge]
            g.module_feeds[what[1]] = (g.r.pipes[what[1]].handle,
                                       tuple(g.edges[e][2][1] for e in sorted(edges-common)))
            g.module_ports[root] = [g.at[v] for v,*_ in feeds]
            common_verts = {v for e in common for v in g.edges[e][:2]} - {joint}
            for v in verts-common_verts:
                g.adj[v].clear()
                g.kind[v] = "PASS"
            g.adj[root] = [edge]
            g.edges[edge] = (root if a == joint else a,root if b == joint else b,what)


def _named_ports(g, frames, ambiguous=None):
    ports = defaultdict(list)
    for insert in g.r.doc.modelspace().query("INSERT"):
        if insert.mcount != 1 or g.r.role_of(insert) == "DEMOLITION":
            continue
        numbers = [(a.dxf.text.strip().upper()[1:], a.dxf.handle) for a in insert.attribs
                   if not a.is_invisible and re.fullmatch(r"P\d+", a.dxf.text.strip().upper())]
        if not numbers or (len(numbers) != 1 and ambiguous is None):
            continue
        p = insert.ocs().to_wcs(insert.dxf.insert)
        if contains(frames, p.x, p.y):
            if len(numbers) == 1:
                ports[numbers[0][0]].append(((p.x,p.y), insert.dxf.handle, numbers[0][1]))
            elif ambiguous is not None:
                ambiguous.append((p.x, p.y))
    return ports


def _component_port(g, verts, ports):
    terminals = [v for v in verts if g.kind[v] in ("OPEN", "PASS") and len(g.adj[v]) == 1]
    matches = [(number, handles) for v in terminals for number, items in ports.items()
               for p,*handles in items if math.dist(g.at[v], p) <= g.port_tol]
    return matches[0] if len(matches) == 1 else None


def _source_port(g, endpoint, ports, ambiguous):
    matches = [(number, handles) for number, items in ports.items() for p, *handles in items
               if math.dist(g.at[endpoint], p) <= g.port_tol]
    conflict = len(matches) > 1 or any(math.dist(g.at[endpoint], p) <= g.port_tol for p in ambiguous)
    return (matches[0] if len(matches) == 1 and not conflict else None), conflict


def _source_blocked(g, edges):
    recorded = g.r.pipe_ends.keys() | g.r.pipe_owners.keys()
    if (g.directed_risers | g.auto_risers).intersection(edges):
        return True
    for edge in edges:
        kind, index = g.edges[edge][2]
        if kind == "pipe":
            pipe = g.r.pipes[index]
            if recorded.intersection((pipe.handle, *pipe.duplicates)):
                return True
    return False


def _read_zones(g,labels,frames):
    zones = []
    titles = [(label, match) for label in labels if contains(frames, label.x, label.y)
              and (match := re.fullmatch(r"([A-Z0-9-]+)_(\d+(?:\.\d+)?)HP", "".join(label.text.upper().split())))]
    if not titles:
        return zones
    for entity in g.r.doc.modelspace().query("LWPOLYLINE POLYLINE"):
        if not entity.is_closed or g.r.role_of(entity) == "DEMOLITION":
            continue
        points, bad = geo.polyline_points(entity, Matrix44())
        if bad or not points or any(p[2] for p in points):
            continue
        path = [p[:2] for p in points]
        matches = [(label, match) for label, match in titles if label.layer == entity.dxf.layer
                   and geo.outline_distance((label.x,label.y), [path], True) <= g.tie]
        if len(matches) == 1:
            label, match = matches[0]
            zones.append((path, match[1], float(match[2]), (entity.dxf.handle, label.handle)))
    return zones


def _assign_zone_inventory(g,labels,frames,diagram,attrs,plan_tags):
    from . import cad_graph as cg

    if not diagram:
        return
    zones = _read_zones(g,labels,frames)
    if not zones or {name for _,name,_,_ in zones} != set(diagram):
        return
    ratios = set()
    for _,name,hp,_ in zones:
        root = next(m for m in diagram[name] if m.kind == "OUTDOOR")
        if not hp or root.capacity is None:
            return
        ratios.add(round(root.capacity/hp,8))
    if len(ratios) != 1:
        return
    matches, counts = {}, Counter()
    for v in g.kind:
        if v[0] != "n" or g.kind[v] != "INDOOR" or not contains(frames,*g.at[v]):
            continue
        body = g.r.nodes[v[1]].bounds
        point = ((body[0]+body[2])/2,(body[1]+body[3])/2) if body else g.at[v]
        choices = [(name,hp,handles) for path,name,hp,handles in zones
                   if geo.outline_distance(point,[path],True) <= g.tie]
        if len(choices) != 1 or cg._owner(g.r.nodes[v[1]]) is not None:
            return
        matches[v] = choices[0]
        counts[choices[0][0]] += 1
    expected = {name:sum(m.quantity for m in values if m.kind == "INDOOR") for name,values in diagram.items()}
    if dict(counts) != expected:
        return
    def form(text):
        match = re.search(r"(?<!\d)([124])[ _-]*WAY",text.upper())
        return match[1] if match else None

    inventory = defaultdict(list)
    for box,tags in plan_tags.items():
        for tag in tags:
            if tag.kind != "INDOOR" or tag.name not in expected:
                continue
            forms = {value for handle in tag.handles if (entity := g.r.doc.entitydb.get(handle)) is not None
                     and (value := form(entity.dxf.get("text","")))}
            if len(forms) == 1:
                inventory[frames[box],tag.name,next(iter(forms))].append(tag)
    physical = defaultdict(list)
    for v,(name,_,_) in matches.items():
        entity = g.r.doc.entitydb.get(g.r.nodes[v[1]].handle)
        floor = next((floor for box,floor in frames.items() if contains([box],*g.at[v])),None)
        value = form(entity.dxf.name) if entity is not None and entity.dxftype() == "INSERT" else None
        physical[floor,name,value].append(v)
    uniform = {}
    for key,vertices in physical.items():
        tags = inventory[key]
        capacities = {tag.capacity for tag in tags}
        if len(capacities) == 1 and sum(tag.quantity for tag in tags) == len(vertices):
            rooms = {tag.room for tag in tags}
            for v in vertices:
                uniform[v] = (next(iter(capacities)),next(iter(rooms)) if len(rooms)==1 else None,
                              tuple(dict.fromkeys(h for tag in tags for h in tag.handles)))
    for v,(name,hp,handles) in matches.items():
        original = attrs.get(v[1])
        raw = getattr(g.r,"detected_marks",{}).get(v[1],{})
        entity = g.r.doc.entitydb.get(g.r.nodes[v[1]].handle)
        device_form = form(entity.dxf.name) if entity is not None and entity.dxftype() == "INSERT" else None
        changed_mark = raw.get("NO") and raw["NO"] != name or device_form and form(raw.get("MNAME","")) not in (None,device_form)
        if changed_mark:
            g.r.detected_marks.pop(v[1],None)
            original = None
        if v in uniform:
            capacity,room,evidence = uniform[v]
            attrs[v[1]] = Mark(name,"INDOOR",capacity,1,g.at[v],0,tuple(dict.fromkeys((*handles,*evidence))),room)
        elif original and original.name == name and math.dist(original.at,g.at[v]) <= 2*original.height:
            attrs[v[1]] = replace(original,handles=tuple(dict.fromkeys((*original.handles,*handles))),direct_name_capacity=False)
        else:
            attrs[v[1]] = Mark(name,"INDOOR",None,1,g.at[v],0,handles)
        g.system_names[v] = name
        g.name_reasons[v] = f"구역 {name}_{hp:g}HP의 실제 장비 수와 배관 계통도의 소속이 일치합니다."
        if changed_mark:
            g.name_reasons[v] += " 인접한 이름표는 구역 또는 장비 형식이 달라 제외했습니다."
    return set(expected)


def _record_connection_fact(g, frames, name, endpoint, units, handles, floor, level, source_type, **inventory):
    handles = sorted(set(handles))
    if not handles:
        return
    row = {"name": name, "scope": sha256(repr(sorted(frames)).encode()).hexdigest(),
           "point": [x / g.port_tol for x in g.at[endpoint]], "floor": floor, "level": level,
           "kind": "OUTDOOR" if any(g.kind[v] == "OUTDOOR" for v in units) else "INDOOR",
           "members": sorted(g.r.nodes[v[1]].handle for v in units), "handles": handles,
           "sourceType": source_type, **inventory}
    if row not in g.source_connection_facts[endpoint]:
        g.source_connection_facts[endpoint].append(row)


def _connect_zoned_ports(g, labels, frames, plan_tags, attrs, owner, hints, allow_auto):
    """계통도가 없는 별도 묶음에서 구역 용량과 실제 입상 기호를 대조한다."""
    ambiguous_ports = []
    ports = _named_ports(g, frames, ambiguous_ports)
    if not ports:
        return
    zones = _read_zones(g,labels,frames)
    if not zones:
        return
    levels = _floor_levels(g, frames)
    ends = defaultdict(list)
    for verts, edges in _components(g):
        if getattr(g.r, "deadline_check", None):
            g.r.deadline_check()
        if not edges or len(edges) != len(verts)-1:
            continue
        units = [v for v in verts if v[0] == "n" and g.kind[v] in ("INDOOR", "OUTDOOR", "UNIT", "PENDING_UNIT")]
        if not units or any(owner(v) is not None for v in units):
            continue
        terminals = [v for v in verts if g.kind[v] in ("OPEN", "PASS") and len(g.adj[v]) == 1]
        if len(terminals) != 1:
            continue
        end = terminals[0]
        matches = [(number, handles) for number, items in ports.items() for p, *handles in items
                   if math.dist(g.at[end], p) <= g.port_tol]
        boxes = [box for box in frames if all(contains([box], *g.at[v]) for v in units)]
        if len(matches) != 1 or len(boxes) != 1:
            continue
        number, handles = matches[0]
        box = boxes[0]
        ends[number].append((verts, edges, units, end, box, handles))
        floor = frames[box]
        if floor not in levels or end in g.note_terminal_kinds or end in g.recorded_riser_ends:
            continue
        _, port_conflict = _source_port(g, end, ports, ambiguous_ports)
        blocked = _source_blocked(g, edges)
        if len(units) == 1 and g.kind[units[0]] == "OUTDOOR":
            marks = [m for m in plan_tags[box] if m.kind == "OUTDOOR" and m.name == number and m.capacity and not m.existing]
            if len(marks) == 1 and (units[0][1] not in attrs or attrs[units[0][1]].name == number):
                _record_connection_fact(g, frames, number, end, units, (*handles, *marks[0].handles), floor, levels[floor],
                                        "ZONE_PORT", capacity=marks[0].capacity, port=number, portConflict=port_conflict,
                                        recordedConnection=blocked)
        elif all(g.kind[v] == "INDOOR" for v in units):
            areas = [(path, name, hp, hs) for path, name, hp, hs in zones
                     if all(geo.outline_distance(g.at[v], [path], True) <= g.tie for v in units)]
            if len(areas) == 1:
                path, name, hp, hs = areas[0]
                marks = [m for m in plan_tags[box] if m.kind == "INDOOR" and m.name in (name, number)
                         and not m.existing and geo.outline_distance(m.at, [path], True) <= g.tie]
                physical = {("n", i) for i, node in enumerate(g.r.nodes) if g.kind.get(("n", i), node.kind) == "INDOOR"
                            and (node.physical or node.bounds) and geo.outline_distance(node.at, [path], True) <= g.tie}
                if marks and physical == set(units):
                    _record_connection_fact(g, frames, number, end, units, (*handles, *hs, *(h for m in marks for h in m.handles)),
                                            floor, levels[floor], "ZONE_PORT", hp=hp, port=number, portConflict=port_conflict,
                                            recordedConnection=blocked,
                                            planQuantity=sum(m.quantity for m in marks))
    pairs = []
    for number, items in ends.items():
        roots = [item for item in items if len(item[2]) == 1 and g.kind[item[2][0]] == "OUTDOOR"]
        parts = [item for item in items if all(g.kind[v] == "INDOOR" for v in item[2])]
        if len(items) != 2 or len(roots) != 1 or len(parts) != 1:
            continue
        upper, lower = roots[0], parts[0]
        root = upper[2][0]
        tags = [mark for mark in plan_tags[upper[4]] if mark.kind == "OUTDOOR" and mark.name == number
                and mark.capacity and not mark.existing]
        areas = [(name, hp, handles) for path,name,hp,handles in zones
                 if all(geo.outline_distance(g.at[v], [path], True) <= g.tie for v in lower[2])]
        if len(tags) != 1 or len(areas) != 1 or frames[upper[4]] == frames[lower[4]]:
            continue
        if root[1] in attrs and attrs[root[1]].name != number:
            continue
        zone, hp, handles = areas[0]
        marks = [mark for mark in plan_tags[lower[4]] if mark.kind == "INDOOR" and mark.name in (zone, number)]
        # 구역 안의 이름표와 장비 수는 별도로 확인한다. 수량 차이는 원본에 보존한다.
        paths = [path for path,name,_,_ in zones if name == zone]
        if len(paths) != 1:
            continue
        physical = {("n", i) for i, node in enumerate(g.r.nodes)
                    if g.kind.get(("n", i), node.kind) == "INDOOR" and (node.physical or node.bounds)
                    and geo.outline_distance(node.at, paths, True) <= g.tie}
        if physical != set(lower[2]):
            for v in physical-set(lower[2]):
                g._vertex(v)
                g.name_reasons[v] = f"구역 {zone}의 실내기 배관이 입상 P{number}에 모두 연결됐는지 확인해야 합니다."
            continue
        if not any(geo.outline_distance(mark.at, paths, True) <= g.tie for mark in marks) or not hp:
            continue
        pairs.append((number, upper, lower, tags[0], zone, hp, handles, marks))
    # 용량 코드와 HP 값의 대응은 여러 독립 입상에서 같은 비율이 확인될 때만 쓴다.
    ratios = {round(mark.capacity/hp, 8) for _,_,_,mark,_,hp,_,_ in pairs}
    if len(pairs) < 2 or len(ratios) != 1:
        return
    excluded = set(hints.get("excludedAutoLinks") or ())
    for number, upper, lower, mark, zone, hp, zone_handles, marks in pairs:
        root = upper[2][0]
        a, b = upper[3], lower[3]
        roof, floor = frames[upper[4]], frames[lower[4]]
        handles = list(dict.fromkeys((*mark.handles, *upper[5], *lower[5], *zone_handles,
                                      *(h for item in marks for h in item.handles))))
        reason = f"구역 {zone}_{hp:g}HP와 실외기 {number}의 용량이 일치하고 입상 P{number}에 배관이 닿습니다."
        quantity = sum(item.quantity for item in marks)
        if quantity != len(lower[2]):
            reason += f" 이름표 {quantity}대와 실제 장비 {len(lower[2])}대의 수량 차이를 확인해야 합니다."
        for v in (*upper[2], *lower[2]):
            g.system_names[v] = number
            tag = attrs.get(v[1])
            g.unit_memberships[v] = {"handle": g.r.nodes[v[1]].handle, "kind": g.kind[v], "name": number,
                                     "floor": roof if v == root else floor,
                                     "capacityValue": mark.capacity if v == root else tag.capacity if tag else None,
                                     "room": tag.room if tag else None, "handles": handles}
            g.name_reasons[v] = reason
        def hold(detail):
            for v in (*upper[2],*lower[2]):
                g.name_reasons[v] = reason+" "+detail
        if not allow_auto or roof not in levels or floor not in levels:
            hold("담당자가 지정한 연결이나 도곽의 층 차이를 확인해야 합니다.")
            continue
        if any((g.directed_risers | g.auto_risers).intersection(item[1]) for item in (upper, lower)):
            hold("기존 층 이동 연결을 확인해야 합니다.")
            continue
        if any(g.edges[e][2][0] == "pipe" and g.r.pipes[g.edges[e][2][1]].handle in
               (g.r.pipe_ends.keys() | g.r.pipe_owners.keys()) for e in upper[1] | lower[1]):
            hold("도면에 기록된 배관 연결을 확인해야 합니다.")
            continue
        if {a, b} & g.recorded_riser_ends:
            hold("도면에 기록된 입상 연결을 확인해야 합니다.")
            continue
        if any(v in g.note_terminal_kinds for v in (a,b)):
            hold("기존 접속 또는 추후 공사 배관 끝을 확인해야 합니다.")
            continue
        if any(_manual_end(g, v, aliases=False) for v in (a,b)):
            hold("담당자가 지정한 배관 끝을 확인해야 합니다.")
            continue
        points = [list(x/g.port_tol for x in g.at[v]) for v in (a,b)]
        key = automatic_link_key(points)
        delta = levels[floor]-levels[roof]
        if key in excluded:
            g.excluded_name_links[root] = {"id":key,"from":points[0],"to":points[1],"floors":delta,
                                           "reason":reason,"handles":handles}
        if _riser_recommendation(g, root, a, b, delta, reason, handles, strong=True, offer=key in excluded):
            continue
        if key in excluded:
            hold("담당자가 자동 연결을 해제했습니다.")
            continue
        g.kind[a] = g.kind[b] = "PASS"
        edge = g._edge(a, b, ("riser", delta))
        g.directed_risers.add(edge)
        g.unmeasured.add(edge)
        g.name_links[edge] = {"id": key, "from": points[0], "to": points[1], "floors": delta,
                              "reason": reason, "handles": handles}


def _floor_model_roots(labels, box):
    from . import cad_text

    local = [label for label in labels if contains([box],label.x,label.y)]
    result = []
    for anchor in local:
        name = "".join(anchor.text.split())
        if not re.fullmatch(r"\d+층",name) or geo.unit_kinds(anchor.layer) != {"OUTDOOR"}:
            continue
        below = [label for label in local if label.layer == anchor.layer and label.group == anchor.group
                 and abs(label.x-anchor.x) <= anchor.height and 0 < anchor.y-label.y <= 5*anchor.height]
        models = [label for label in below if cad_text._looks_like_model(label.text.strip())]
        capacities = [label for label in below if _capacity(label.text.strip()) is not None]
        if len(models) == len(capacities) == 1:
            result.append(Mark(name,"OUTDOOR",_capacity(capacities[0].text.strip()),1,(anchor.x,anchor.y),
                               anchor.height,(anchor.handle,models[0].handle,capacities[0].handle)))
    return result


def _floor_model_membership(g, labels, frames, borders, rows):
    """층별 실외기 기호와 장비일람표의 조합 용량으로 실제 모듈과 실내기 소속을 대조한다."""
    schedule = {row.model.strip().upper(): row for row in rows if row.kind == "INDOOR_UNIT" and row.model and row.quantity}
    if not schedule:
        return
    roof = [(box,_floor_model_roots(labels,box)) for box in frames]
    roof = [(box,marks) for box,marks in roof if marks]
    if len(roof) != 1:
        return
    box, roots = roof[0]
    names = {m.name for m in roots}
    if len(names) != len(roots) or names != set(frames.values())-{frames[box]}:
        return
    regions = list(_diagram_regions(borders,labels))
    diagram_roots = [m for region in regions for m in _floor_model_roots(labels,region)]
    if {m.name for m in diagram_roots} != names or len(diagram_roots) != len(roots):
        return
    diagram = defaultdict(list)
    for region in regions:
        local = [label for label in labels if contains([region],label.x,label.y)]
        headings = [label for label in local if "".join(label.text.split()) in names and not geo.unit_kinds(label.layer)]
        for label in local:
            row = schedule.get(label.text.strip().upper())
            if not row or geo.unit_kinds(label.layer) != {"INDOOR"}:
                continue
            options = [(abs(head.y-label.y),i) for i,head in enumerate(headings) if head.x < label.x]
            i = geo.nearest(options,tie=g.tie)
            if i is not None:
                name = "".join(headings[i].text.split())
                diagram[name].append(Mark(name,"INDOOR",row.cooling_kw,1,(label.x,label.y),label.height,(label.handle,)))
    actual = {}
    totals = Counter()
    for floor_box,floor in frames.items():
        if floor not in names:
            continue
        members = [v for v in g.kind if v[0] == "n" and g.kind[v] == "INDOOR" and contains([floor_box],*g.at[v])]
        marks = [label for label in labels if contains([floor_box],label.x,label.y)
                 and label.text.strip().upper() in schedule and geo.unit_kinds(label.layer) == {"INDOOR"}]
        counts = Counter(schedule[label.text.strip().upper()].cooling_kw for label in marks)
        expected = Counter(m.capacity for m in diagram[floor])
        if len(members) != len(marks) or counts != expected:
            return
        actual[floor] = (members,marks)
        totals.update(label.text.strip().upper() for label in marks)
    if totals != Counter({model:row.quantity for model,row in schedule.items()}):
        return
    sizes = {}
    for mark in roots:
        rows_match = [row for row in rows if row.kind == "OUTDOOR_UNIT" and row.mark and row.quantity == 1
                      and _capacity(row.mark.split()[-1]) == mark.capacity]
        if len(rows_match) != 1:
            return
        compositions = [tuple(map(int,label.text.strip().split("+"))) for label in labels
                        if re.fullmatch(r"\d+(?:\+\d+)+",label.text.strip())
                        and ("장비일람표" in "".join(label.layer.split()) or any(kind == "table" and contains([table],label.x,label.y)
                             for table,kind in g.r.sheet_kinds.items()))
                        and sum(map(int,label.text.strip().split("+"))) == mark.capacity]
        if len(set(compositions)) > 1:
            return
        sizes[mark.name] = len(compositions[0]) if compositions else 1
    modules = [v for v in g.kind if g.kind[v] == "OUTDOOR" and v[0] == "n" and contains([box],*g.at[v])
               and len(g.adj[v]) == 1 and g.r.nodes[v[1]].physical and g.r.nodes[v[1]].bounds]
    if len(modules) != sum(sizes.values()):
        return
    axes = [max(g.at[v][i] for v in modules)-min(g.at[v][i] for v in modules) for i in (0,1)]
    axis = 0 if axes[0] > axes[1] else 1
    if not axes[axis] or axes[1-axis] > .25*axes[axis]:
        return
    ordered = sorted(modules,key=lambda v:g.at[v][axis])
    assigned = {}
    index = 0
    for mark in sorted(roots,key=lambda m:m.at[axis]):
        group = ordered[index:index+sizes[mark.name]]
        index += len(group)
        if not min(g.r.nodes[v[1]].bounds[axis] for v in group)-mark.height <= mark.at[axis] <= max(
                g.r.nodes[v[1]].bounds[axis+2] for v in group)+mark.height:
            return
        assigned[mark.name] = group,mark
    for name,(group,mark) in assigned.items():
        members,marks = actual[name]
        declared = next(m for m in diagram_roots if m.name == name)
        reason = f"{name} 평면도와 계통도의 장비 {len(members)}대 및 장비일람표가 일치합니다. 실외기 {len(group)}개 모듈의 배관 끝을 확인했습니다."
        if declared.capacity != mark.capacity:
            reason += f" 계통도의 용량 {declared.capacity:g}HP와 평면도 및 일람표의 용량 {mark.capacity:g}HP가 다릅니다."
        handles = list(dict.fromkeys((*mark.handles,*declared.handles,*(m.handle for m in marks))))
        for v in (*group,*members):
            g.system_names[v] = name
            g.name_reasons[v] = reason
            g.unit_memberships[v] = {"handle":g.r.nodes[v[1]].handle,"kind":g.kind[v],"name":name,
                                     "floor":frames[box] if v in group else name,
                                     "capacityValue":mark.capacity if len(group)==1 and v in group else None,
                                     "room":None,"handles":handles}
        g.diagram_members[group[0]] = [{"name":name,"kind":m.kind,"quantity":m.quantity,"capacityValue":m.capacity,
                                       "room":None,"x":m.at[0],"y":m.at[1],"handles":list(m.handles)}
                                      for m in [declared,*diagram[name]]]
    for v in list(g.kind):
        if g.kind[v] == "OUTDOOR" and not g.adj[v] and v not in modules and contains([box],*g.at[v]):
            node = g.r.nodes[v[1]]
            if not node.hint and not node.xdata:
                g.kind[v] = "UNIT"
                node.clues.clear()
                g.name_reasons[v] = "계통의 장비 배열과 연결 배관에서 소속을 확인하지 못했습니다."


def sheet_groups(frames,borders,tolerance):
    groups = defaultdict(dict)
    repeated = len(frames) != len(set(frames.values()))
    for box,floor in frames.items():
        row = next((key for key in groups if key is not None and abs(key[0]-box[1]) <= tolerance
                    and abs(key[1]-box[3]) <= tolerance),(box[1],box[3]))
        groups[row if repeated else None][box] = floor
    for row,scope in groups.items():
        yield scope,[box for box in borders if row is None or abs(row[0]-box[1]) <= tolerance and abs(row[1]-box[3]) <= tolerance]


def connect(g, labels, marks, hints, rows=(), allow_auto=True, before_links=None):
    """소속이 확인된 성분의 유일한 열린 끝을 잇고 원문 근거를 보관한다."""
    from . import cad_graph as cg

    g.r.schedule_rows = rows
    g.r.detected_marks = marks
    attrs = attribute_names(g.r, marks)
    attrs.update((i, g.r.context_marks[node.handle]) for i, node in enumerate(g.r.nodes)
                 if node.handle in g.r.context_marks and g.r.context_marks[node.handle].name)
    # 제조사 연결로 완성된 계통에는 이름표를 별도로 대조하되 기존 그래프를 변경하지 않는다.
    if not g.r.frames:
        if before_links is not None:
            before_links()
        names = attrs
        for indoor, outdoor in attribute_membership(g, names).items():
            v, root = ("n", indoor), ("n", outdoor)
            if v not in g.kind or root not in g.kind:
                continue
            verts,_ = g.component(v)
            roots = {u for u in verts if g.kind[u] == "OUTDOOR"}
            if (roots and roots != {root} or cg._owner(g.r.nodes[indoor]) not in (None, cg._owner(g.r.nodes[outdoor]))):
                g.name_reasons[v] = f"이름표 {names[indoor].name}과 개체 연결이 달라 확인해야 합니다."
            else:
                g.system_names[v] = g.system_names[root] = names[indoor].name
        if names:
            for v in g.kind:
                if g.kind[v] == "INDOOR" and v not in g.system_names:
                    g.name_reasons.setdefault(v,"장비 이름표가 없거나 실외기 번호를 하나로 확인할 수 없습니다.")
        return
    labels = _labels(g.r, labels)
    g.diagram_frames = list(_diagram_regions(g.r.borders, labels))
    model_kinds = defaultdict(set)
    for i, mark in marks.items():
        if model := mark.get("MNAME"):
            kind = g.r.nodes[i].kind
            if kind in ("OUTDOOR", "INDOOR"):
                model_kinds["".join(model.upper().split())].add(kind)
    powers = schedule_powers(rows)
    attribute_marks = _attribute_marks(g.r, model_kinds)
    scopes = list(sheet_groups(g.r.frames,g.r.borders,g.tie))
    for frames, _ in scopes:
        levels = _floor_levels(g, frames)
        g.floor_levels.update((box, levels.get(floor)) for box, floor in frames.items())
    if before_links is None:
        for frames,borders in scopes:
            _connect_plans(g, labels, attrs, hints, model_kinds, powers, frames, borders, attribute_marks, allow_auto)
        return
    prepared = [_prepare_plans(g, labels, attrs, model_kinds, powers, frames, borders, attribute_marks)
                for frames,borders in scopes]
    def confirm_risers():
        names, reasons, memberships = g.system_names.copy(), g.name_reasons.copy(), g.unit_memberships.copy()
        prior = {root: len(records) for root, records in g.applied_links.items()}
        for (frames,borders), inventory in zip(scopes,prepared):
            _connect_plans(g, labels, attrs, hints, model_kinds, powers, frames, borders, attribute_marks,
                           True, inventory, confirmations_only=True)
        accepted = set().union(*(g.component(root)[0] for root, records in g.applied_links.items()
                                 if len(records) > prior.get(root, 0)))
        for current, previous in ((g.system_names, names), (g.name_reasons, reasons), (g.unit_memberships, memberships)):
            retained = {v: current[v] for v in accepted if v in current}
            current.clear()
            current.update(previous)
            current.update(retained)

    allow_auto = before_links(confirm_risers)
    for (frames,borders), inventory in zip(scopes,prepared):
        _connect_plans(g, labels, attrs, hints, model_kinds, powers, frames, borders, attribute_marks, allow_auto, inventory)


def _prepare_plans(g, labels, attrs, model_kinds, powers, frames, borders, attribute_marks):
    from . import cad_graph as cg

    scope = sha256(repr(sorted(frames)).encode()).hexdigest()
    diagram = _diagram_marks(g.r, labels, model_kinds, powers, borders, attribute_marks)
    if getattr(g.r, "deadline_check", None):
        g.r.deadline_check()
    plan_tags = {}
    for box in frames:
        if getattr(g.r, "deadline_check", None):
            g.r.deadline_check()
        plan_tags[box] = _plan_names(_sheet_marks(g.r, labels, box, model_kinds, powers, attribute_marks), diagram)
    for box, tags in plan_tags.items():
        if getattr(g.r, "deadline_check", None):
            g.r.deadline_check()
        _exclude_existing(g, labels, tags, box, attrs)
        _bind_plan_marks(g, tags, box, attrs)
    _ehp_assemblies(g, frames, plan_tags, diagram, attrs)
    _classify_component_units(g, frames, plan_tags, diagram, attrs)
    number_reasons = _fill_diagram_numbers(g, labels, diagram, plan_tags, borders, powers, model_kinds, attribute_marks)
    number_reasons.update(_fill_plan_numbers(g,diagram,plan_tags))
    zone_inventory = _assign_zone_inventory(g,labels,frames,diagram,attrs,plan_tags) or set()
    explicit_names = _explicit_inventory(g,frames,diagram,attrs) if diagram else {}
    for i, node in enumerate(g.r.nodes):
        if node.owner_invalid and "OWNER_ID" in node.xdata and contains(frames,*node.at):
            v = ("n", i)
            if v in g.system_names and g.system_names[v] not in zone_inventory:
                g.name_reasons[v] = f"개체 참조 {node.xdata['OWNER_ID']}의 장비 번호가 반복되고 이름표 참조가 없어 실제 배관과 계통도를 대조해야 합니다."

    def owner(v):
        return cg._owner(g.r.nodes[v[1]])

    ports = _named_ports(g, frames)
    outside = {}
    for box, floor in frames.items():
        tags = plan_tags[box]
        roof_tags = [m for m in tags if m.kind == "OUTDOOR" and m.name in diagram and not m.existing]
        units = [v for v in g.kind if v[0] == "n" and g.kind[v] in ("OUTDOOR", "UNIT")
                 and (g.r.nodes[v[1]].physical or g.r.nodes[v[1]].bounds and g.kind[v] == "OUTDOOR")
                 and contains([box], *g.at[v])]
        if roof_tags:
            attached = {}
            confirmed = {}
            for v in units:
                matches = [tag for tag in roof_tags if v[1] in attrs and tag.name == attrs[v[1]].name]
                if len(matches) == 1:
                    attached[v] = matches[0]
                verts, _ = g.component(v)
                port = _component_port(g, verts, ports)
                matches = [tag for tag in roof_tags if port and tag.name == port[0] and
                           any(m.kind == "OUTDOOR" and m.capacity == tag.capacity for m in diagram[tag.name])]
                if len(matches) == 1 and (v not in attached or attached[v].name == matches[0].name):
                    confirmed[v] = matches[0]
            for tag in roof_tags:
                candidates = [v for v in units if (hp := g.r.hp_units.get(v[1])) and hp[0] <= tag.capacity <= hp[1]]
                if len(candidates) == 1 and len([m for m in roof_tags if
                    g.r.hp_units[candidates[0][1]][0] <= m.capacity <= g.r.hp_units[candidates[0][1]][1]]) == 1:
                    confirmed[candidates[0]] = tag
            if len(attached) != len(units) or len({m.name for m in attached.values()}) != len(units):
                attached = _outdoor_names(g, units, roof_tags, diagram)
            attached.update(confirmed)
            counts = Counter(mark.name for mark in attached.values())
            for v, mark in attached.items():
                if counts[mark.name] != 1:
                    continue
                node = g.r.nodes[v[1]]
                if owner(v) is not None and explicit_names.get(owner(v)) != mark.name:
                    continue
                if (node.hint and node.hint != "OUTDOOR" or node.clues-{"OUTDOOR"}
                        or v[1] in attrs and attrs[v[1]].name != mark.name):
                    continue
                node.clues.add("OUTDOOR")
                g.kind[v] = "OUTDOOR"
                g.system_names[v] = mark.name
                if mark.name in number_reasons:
                    g.name_reasons[v] = number_reasons[mark.name]
                g.unit_memberships[v] = {"handle": node.handle, "kind": "OUTDOOR", "name": mark.name,
                                         "floor": floor, "capacityValue": mark.capacity, "room": mark.room,
                                         "handles": list(mark.handles)}
                direct = attrs.get(v[1])
                if (direct and direct.direct_name_capacity and mark.direct_name_capacity and direct.name == mark.name
                        and direct.capacity == mark.capacity and set(direct.handles).intersection(mark.handles)
                        and contains([box], *direct.at)):
                    g.unit_memberships[v]["sourceScope"] = scope
                group_members = diagram[mark.name]
                g.diagram_members[v] = [{"name": m.name, "kind": m.kind, "quantity": m.quantity,
                                         "capacityValue": m.capacity, "room": m.room,
                                         "x": m.at[0], "y": m.at[1], "handles": list(m.handles),
                                         **({"sourceScope": scope} if m.direct_name_capacity and not m.existing else {})}
                                        for m in group_members]
                outside.setdefault(mark.name, []).append((v, mark, floor))
    return diagram, plan_tags, number_reasons, zone_inventory, explicit_names, outside


def _connect_plans(g, labels, attrs, hints, model_kinds, powers, frames, borders, attribute_marks, allow_auto, prepared=None,
                   confirmations_only=False):
    from . import cad_graph as cg

    if prepared is None:
        prepared = _prepare_plans(g, labels, attrs, model_kinds, powers, frames, borders, attribute_marks)
    diagram, plan_tags, number_reasons, zone_inventory, explicit_names, outside = prepared
    scope = sha256(repr(sorted(frames)).encode()).hexdigest()
    owner = lambda v: cg._owner(g.r.nodes[v[1]])
    components = list(_components(g))
    ambiguous_ports = []
    ports = _named_ports(g, frames, ambiguous_ports)
    for verts, _ in components:
        owners = {owner(v) for v in verts if v[0] == "n"} - {None}
        if len(owners) > 1:
            for v in verts:
                if g.kind[v] == "INDOOR" and (name := g.system_names.pop(v, None)):
                    g.unit_memberships.pop(v, None)
                    g.name_reasons[v] = f"개체 연결 {', '.join(sorted(owners))}이 서로 달라 이름표 {name}의 소속을 확인해야 합니다."
    if not diagram:
        if confirmations_only:
            return
        _connect_zoned_ports(g, labels, frames, plan_tags, attrs, owner, hints, allow_auto)
        _floor_model_membership(g,labels,frames,borders,getattr(g.r,"schedule_rows",()))
        return
    diagram_networks = None
    ratios = _diagram_ratios(diagram, labels)

    def networks():
        nonlocal diagram_networks
        if diagram_networks is None:
            diagram_networks = _diagram_networks(g, labels, model_kinds, powers, borders, attribute_marks)
        return diagram_networks

    inside = defaultdict(list)
    for box, floor in frames.items():
        if getattr(g.r, "deadline_check", None):
            g.r.deadline_check()
        tags = plan_tags[box]
        for verts, name, members in _floor_members(g, components, [m for m in tags if m.kind == "INDOOR"],
                                                  box, diagram, attrs, networks, ports, ratios):
            owners = {owner(v) for v in verts if v[0] == "n"} - {None}
            unit_owners = {owner(v) for v in verts if v[0] == "n" and g.kind[v] in ("INDOOR","OUTDOOR")} - {None}
            if unit_owners and any(explicit_names.get(value) != name for value in unit_owners):
                continue
            if len(owners) > 1:
                for v in verts:
                    g.system_names.pop(v, None)
                    if g.kind[v] == "INDOOR":
                        g.name_reasons[v] = f"개체 연결 {', '.join(sorted(owners))}이 서로 달라 이름표 {name}의 소속을 확인해야 합니다."
                continue
            inside[name].append((verts, members, floor))
            for v in verts:
                if v[0] != "n" or g.kind[v] != "INDOOR":
                    continue
                g.system_names[v] = name
                if name in number_reasons:
                    g.name_reasons[v] = number_reasons[name]
                mark = attrs.get(v[1])
                g.unit_memberships[v] = {"handle": g.r.nodes[v[1]].handle, "kind": "INDOOR", "name": name,
                                         "floor": floor, "capacityValue": mark.capacity if mark else None,
                                         "room": mark.room if mark else None,
                                         "handles": list(mark.handles) if mark else list(dict.fromkeys(
                                             h for m in members for h in m.handles))}
                if (mark and mark.direct_name_capacity and mark.name == name and mark.kind == "INDOOR"
                        and mark.quantity == 1 and contains([box], *mark.at)):
                    g.unit_memberships[v]["sourceScope"] = scope
    levels = _floor_levels(g,frames)
    for name, roots in outside.items():
        if getattr(g.r, "deadline_check", None):
            g.r.deadline_check()
        declared = [m for m in diagram[name] if m.kind == "INDOOR"]
        signature, unknown = _source_inventory(declared)
        for root, mark, floor in roots:
            vertices, edges = g.component(root)
            if floor not in levels or mark.existing or owner(root) is not None or any(
                    g.kind[v] in ("INDOOR", "UNIT", "PENDING_UNIT") for v in vertices) or len(edges) != len(vertices) - 1:
                continue
            end, _ = _single_end(g, vertices) if edges else (root, None)
            if end is None or end in g.note_terminal_kinds:
                continue
            port, port_conflict = _source_port(g, end, ports, ambiguous_ports)
            _record_connection_fact(g, frames, name, end, [root], (*mark.handles, *(port[1] if port else ()), *(h for m in diagram[name] for h in m.handles)),
                                    floor, levels[floor], "DIAGRAM_INVENTORY", capacity=mark.capacity,
                                    diagramQuantity=sum(m.quantity for m in declared), diagramSignature=signature, diagramUnknownQuantity=unknown,
                                    diagramCapacities=sorted({m.capacity for m in diagram[name] if m.kind == "OUTDOOR" and m.capacity}),
                                    port=port[0] if port else None, requirePort=name in zone_inventory, directEnd=bool(edges),
                                    portConflict=port_conflict, recordedConnection=_source_blocked(g, edges))
    for name, parts in inside.items():
        for vertices, marks, floor in parts:
            units = [v for v in vertices if g.kind[v] == "INDOOR"]
            _, edges = g.component(next(iter(vertices)))
            if (not units or floor not in levels or any(m.existing for m in marks) or len(edges) != len(vertices) - 1
                    or any(g.kind[v] in ("OUTDOOR", "UNIT", "PENDING_UNIT") for v in vertices)
                    or any(owner(v) is not None for v in units)):
                continue
            end, _ = _single_end(g, vertices)
            if end is None or end in g.note_terminal_kinds:
                continue
            port, port_conflict = _source_port(g, end, ports, ambiguous_ports)
            floor_marks = [m for box, tags in plan_tags.items() if frames[box] == floor for m in tags
                           if m.kind == "INDOOR" and m.name == name and not m.existing]
            if (sum(m.quantity for m in floor_marks) == len(units)
                    and sum(other_floor == floor for _, _, other_floor in parts) == 1
                    and _signature(marks) and _signature(floor_marks)
                    and not Counter(dict(_signature(marks))) - Counter(dict(_signature(floor_marks)))):
                marks = floor_marks
            signature, unknown = _source_inventory(marks)
            _record_connection_fact(g, frames, name, end, units, (*(port[1] if port else ()), *(h for m in marks for h in m.handles)),
                                    floor, levels[floor], "DIAGRAM_INVENTORY", planQuantity=sum(m.quantity for m in marks),
                                    planSignature=signature, planUnknownQuantity=unknown, port=port[0] if port else None,
                                    requirePort=name in zone_inventory, portConflict=port_conflict, recordedConnection=_source_blocked(g, edges))
    inventory_corrections = _inventory_corrections(g, diagram, plan_tags, inside, getattr(g.r,"schedule_rows",()))
    auxiliary = [m for box,kind in g.r.sheet_kinds.items() if kind == "auxiliaryPlan" and box in borders
                 for m in _sheet_marks(g.r, labels, box, model_kinds, powers, attribute_marks) if m.kind == "OUTDOOR"]
    excluded = set(hints.get("excludedAutoLinks") or ())
    for name, roots in outside.items():
        if getattr(g.r, "deadline_check", None):
            g.r.deadline_check()
        parts = inside.get(name, [])
        root_owners = {owner(v) for v, _, _ in roots} - {None}
        valid_parts = []
        for verts, members, floor in parts:
            owners = {owner(v) for v in verts if v[0] == "n"} - {None}
            if owners and root_owners and owners != root_owners:
                for v in verts:
                    g.system_names.pop(v, None)
                    g.unit_memberships.pop(v, None)
                    if g.kind[v] == "INDOOR":
                        g.name_reasons[v] = f"개체 연결 {', '.join(sorted(owners))}과 실외기 {', '.join(sorted(root_owners))}가 다릅니다."
                continue
            valid_parts.append((verts, members, floor))
        parts = valid_parts
        inventory = inventory_corrections.get(name)
        copy_reasons = []
        for root, mark, _ in roots:
            if any(m.kind == "OUTDOOR" and m.capacity == mark.capacity for m in diagram[name]):
                conflicts = {m.capacity for m in auxiliary if m.name == name and m.capacity != mark.capacity}
                if conflicts:
                    values = ", ".join(f"{value:g}" for value in sorted(conflicts))
                    copy_reasons.append(f"보조 평면도의 용량은 {values}입니다. 배관 평면도와 계통도의 동일한 용량 표기에 따라 {mark.capacity:g}로 확인했습니다.")
        if name in ratios:
            members = list(dict.fromkeys(m for _,marks,_ in parts for m in marks))
            quantity = sum(g.kind[v] == "INDOOR" for verts,_,_ in parts for v in verts)
            signature = _signature(members)
            if quantity and signature and sum(n for _,n in signature) == quantity:
                capacity,ratio,precision = ratios[name]
                calculated = sum(value*n for value,n in signature)/capacity*100
                if abs(calculated-ratio) > precision+1e-6:
                    copy_reasons.append(f"이름표의 용량 비율은 {ratio:g}%이며 실제 평면도 장비의 합은 {calculated:.1f}%입니다. 비율 표기를 확인해야 합니다.")
        source_reason = " ".join(([inventory[0]] if inventory else [])+copy_reasons)
        if name in number_reasons:
            source_reason = " ".join((number_reasons[name],source_reason)).strip()
        corrected = {g.name_reasons[v] for verts,_,_ in parts for v in verts
                     if v in g.name_reasons and ("이름표" in g.name_reasons[v] and "다릅니다." in g.name_reasons[v]
                                                or "개체 참조" in g.name_reasons[v])}
        if corrected:
            source_reason = " ".join([*sorted(corrected),source_reason]).strip()
        if source_reason:
            for root,_,_ in roots:
                g.name_reasons[root] = source_reason
            for verts,_,_ in parts:
                for v in verts:
                    if g.kind[v] == "INDOOR":
                        g.name_reasons[v] = source_reason
        def hold(detail):
            if confirmations_only:
                return
            for root, _, _ in roots:
                prior = g.name_reasons.get(root,"")
                g.name_reasons[root] = " ".join(dict.fromkeys(part for part in (prior,source_reason,f"이름표 {name}: {detail}") if part))
            for verts, _, _ in parts:
                for v in verts:
                    if g.kind[v] == "INDOOR":
                        prior = g.name_reasons.get(v,"")
                        g.name_reasons[v] = " ".join(dict.fromkeys(part for part in (prior,source_reason,f"이름표 {name}: {detail}") if part))

        if not allow_auto:
            hold("담당자가 지정한 연결을 먼저 확인해야 합니다.")
            continue
        if len(roots) != 1 or len(parts) != 1:
            _weak_risers(g, roots, parts, levels, diagram[name],
                         f"계통도와 이름표 {name}의 소속은 확인했습니다. 실제 이을 배관 끝을 확인해 주세요.", confirmations_only)
            hold(f"실외기 {len(roots)}대와 실내기 배관 {len(parts)}묶음을 확인했습니다. 이을 배관을 지정해야 합니다.")
            continue
        root, mark, roof = roots[0]
        verts, members, floor = parts[0]
        if not g.adj[root]:
            _weak_risers(g, roots, parts, levels, diagram[name],
                         f"계통도와 이름표 {name}의 소속이 같습니다. 실외기에 직접 이어질 끝을 확인해 주세요.", confirmations_only)
            hold("실외기에서 입상 또는 실내기 쪽으로 가는 배관을 찾지 못했습니다.")
            continue
        if any(member.existing for member in members):
            hold("기존 장비의 배관 연결을 확인해야 합니다.")
            continue
        upper, upper_edges = g.component(root)
        lower, lower_edges = g.component(next(iter(verts)))
        if upper & lower or roof not in levels or floor not in levels:
            if not upper & lower:
                hold("층 차이를 정할 도곽 또는 층 이름을 확인해야 합니다.")
            continue
        if any(g.kind[v] in ("OUTDOOR", "UNIT", "PENDING_UNIT") for v in lower) or any(
                g.kind[v] in ("INDOOR", "UNIT", "PENDING_UNIT") for v in upper):
            hold("배관에 다른 장비가 있어 소속을 확인해야 합니다.")
            continue
        if any((g.directed_risers | g.auto_risers).intersection(edges) or len(edges) != len(vertices)-1
               for vertices, edges in ((upper, upper_edges), (lower, lower_edges))):
            hold("이미 층 이동 연결이 있거나 배관이 고리로 이어져 있습니다.")
            continue
        if any(owner(v) is not None for v in upper | lower if v[0] == "n"):
            hold("도면에 기록된 개체 연결을 확인해야 합니다.")
            continue
        if any(g.edges[e][2][0] == "pipe" and (p := g.r.pipes[g.edges[e][2][1]]).handle in
               (g.r.pipe_ends.keys() | g.r.pipe_owners.keys()) for e in upper_edges | lower_edges):
            hold("도면에 기록된 배관 연결을 확인해야 합니다.")
            continue
        quantity = sum(g.kind[v] == "INDOOR" for v in lower)
        expected = sum(m.quantity for m in diagram[name] if m.kind == "INDOOR")
        if quantity < expected and not inventory:
            hold(f"계통도 실내기 {expected}대 중 배관에 이어진 장비는 {quantity}대입니다. 나머지 배관을 확인해야 합니다.")
            continue
        if name in zone_inventory and quantity != expected:
            hold(f"구역 장비 {expected}대 중 입상으로 이어진 배관에 {quantity}대가 있습니다. 나머지 배관을 확인해야 합니다.")
            continue
        plan_quantity = sum(m.quantity for m in members)
        floor_marks = [m for box,tags in plan_tags.items() if frames[box] == floor
                       for m in tags if m.kind == "INDOOR" and m.name == name and not m.existing]
        if sum(m.quantity for m in floor_marks) == quantity:
            # 단일 배관 묶음의 모든 실내기 수가 평면 이름표 수와 같으면 멀리 놓인 이름표도 함께 검산한다.
            signature = _signature(members)
            full_signature = _signature(floor_marks)
            if signature and full_signature and not Counter(dict(signature))-Counter(dict(full_signature)):
                members = floor_marks
                plan_quantity = quantity
        def group_floor(value):
            match = re.match(r"^(\d+)(?:F|층)(?:$|[-_/])", value)
            return f"{match[1]}층" if match else None

        same_floor = [n for n, values in diagram.items() if group_floor(n) == floor
                      and sum(m.quantity for m in values if m.kind == "INDOOR") == quantity]
        plan_signature = _signature(members)
        diagram_signature = _signature([m for m in diagram[name] if m.kind == "INDOOR"])
        # 이름표 수량이 일부 빠져도 읽힌 용량별 대수는 계통도 수량과 충돌하면 안 된다.
        by_floor = (same_floor == [name] and group_floor(name) == floor and plan_signature
                    and diagram_signature and not (Counter(dict(plan_signature)) - Counter(dict(diagram_signature))))
        matching_inventory = [other for other,values in diagram.items()
                              if _signature([m for m in values if m.kind == "INDOOR"]) == plan_signature
                              and (group_floor(name) != floor or group_floor(other) == floor)]
        exact_inventory = (quantity == plan_quantity == expected and plan_signature and plan_signature == diagram_signature
                           and matching_inventory == [name])
        missing_in_diagram = False
        if plan_signature and diagram_signature and plan_quantity == quantity and quantity == expected+1:
            actual = Counter(dict(plan_signature))
            matching = []
            for other, values in diagram.items():
                signature = _signature([m for m in values if m.kind == "INDOOR"])
                if group_floor(other) == floor and signature:
                    counts = Counter(dict(signature))
                    if not counts-actual and sum((actual-counts).values()) <= 1:
                        matching.append(other)
            missing_in_diagram = matching == [name]
        if not by_floor and not exact_inventory and not missing_in_diagram and not inventory and name not in zone_inventory and networks().get(_signature(members), set()) != {name}:
            hold(f"평면도의 실내기 {quantity}대와 계통도의 {expected}대를 대조했지만 소속을 구분할 근거가 부족합니다.")
            continue
        a, top_collapse = _single_end(g, upper)
        b, floor_collapse = _single_end(g, lower)
        port_handles = ()
        if name in zone_inventory:
            # 같은 이름의 입상 기호에 실제 배관이 닿은 두 끝을 확인한다.
            upper_ends = [v for v in upper if g.kind[v] in ("PASS","OPEN") and len(g.adj[v]) == 1]
            lower_ends = [v for v in lower if g.kind[v] in ("PASS","OPEN") and len(g.adj[v]) == 1]
            upper_port,lower_port = _component_port(g,upper,ports),_component_port(g,lower,ports)
            if len(upper_ends) == len(lower_ends) == 1 and upper_port and lower_port and upper_port[0] == lower_port[0] == name:
                a,b = upper_ends[0],lower_ends[0]
                top_collapse = floor_collapse = None
                port_handles = (*upper_port[1],*lower_port[1])
            else:
                hold(f"입상 P{name}의 실제 배관 끝과 이름표가 일치하는지 확인해야 합니다.")
                continue
        if a is None or b is None:
            _weak_risers(g, roots, parts, levels, diagram[name],
                         f"계통도와 이름표 {name}의 소속이 같습니다. 여러 열린 끝에서 이을 곳을 확인해 주세요.", confirmations_only)
            hold("실외기나 실내기 쪽 배관의 열린 끝을 하나로 정할 수 없습니다.")
            continue
        if {a, b} & g.recorded_riser_ends:
            hold("도면에 기록된 입상 연결을 확인해야 합니다.")
            continue
        if any(v in g.note_terminal_kinds for v in (a, b)):
            hold("기존 접속 또는 추후 공사 배관 끝을 확인해야 합니다.")
            continue
        if not confirmations_only and any(_manual_end(g, v) for v in (a, b)):
            hold("담당자가 지정한 배관 끝을 확인해야 합니다.")
            continue
        delta = levels[floor]-levels[roof]
        points = [list(x/g.port_tol for x in g.at[v]) for v in (a, b)]
        key = automatic_link_key(points)
        evidence = list(dict.fromkeys((*mark.handles,*port_handles,*(h for m in members for h in m.handles),
                                       *(h for m in diagram[name] for h in m.handles))))
        candidate_reason = f"배관 계통도와 이름표 {name}의 소속이 같습니다."
        if port_handles:
            candidate_reason = f"구역 {name}의 실제 장비 수와 계통도가 일치하고 양쪽 입상 P{name}에 배관이 닿습니다."
        if source_reason:
            candidate_reason = source_reason+" "+candidate_reason
        if key in excluded:
            g.excluded_name_links[root] = {"id":key,"from":points[0],"to":points[1],"floors":delta,
                                           "reason":candidate_reason,"handles":evidence}
        if _riser_recommendation(g, root, a, b, delta, candidate_reason, evidence, diagram[name],
                                 strong=True, collapses=(top_collapse, floor_collapse), offer=key in excluded and not confirmations_only):
            continue
        if confirmations_only:
            continue
        if key in excluded:
            hold("담당자가 자동 연결을 해제했습니다.")
            continue
        _collapse_end(g, top_collapse)
        _collapse_end(g, floor_collapse)
        g.kind[a] = g.kind[b] = "PASS"
        edge = g._edge(a, b, ("riser", delta))
        g.directed_risers.add(edge)
        g.unmeasured.add(edge)
        reason = f"배관 계통도와 이름표 {name}의 소속이 같아 자동으로 이었습니다."
        if port_handles:
            reason = f"구역 {name}의 실제 장비 수와 배관 계통도가 일치하고 양쪽 입상 P{name}에 배관이 닿아 자동으로 이었습니다."
        if source_reason:
            reason = source_reason+" "+reason
        if not inventory and (quantity != expected or quantity != plan_quantity):
            reason += f" 실제 평면도 장비 {quantity}대, 계통도 {expected}대, 이름표 {plan_quantity}대를 대조했습니다."
        g.name_links[edge] = {"id": key, "from": points[0], "to": points[1], "floors": delta,
                              "reason": reason,
                              "handles": evidence}
        for v in upper | lower:
            g.name_reasons.pop(v, None)
