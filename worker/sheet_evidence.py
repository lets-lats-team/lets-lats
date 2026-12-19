"""일반 CAD 도면의 도곽, 제목과 실제 객체 위치를 레이어 판정에 전달한다."""
from collections import Counter, defaultdict
import math
import re

from . import cad, cad_geometry as geo, cad_graph, cad_sheets, cad_text


_CONTROL_TEXT = re.compile(r"리모[컨콘]|제어기|전등|스위치|통신선|전선관|결선|REMOTE|CONTROL", re.I)
_INDOOR_MARK = re.compile(r"^(?:IAC|IDU)(?:[-_\s].*)?$", re.I)
_OUTDOOR_MARK = re.compile(r"^(?:OAC|ODU)(?:[-_\s].*)?$", re.I)
_SCALE = re.compile(r"^(?:SCALE|축척)\s*[:：]", re.I)
_NUMBER = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")
_PATHS = ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE")
_EQUIPMENT_HEADERS = {
    "equipment": re.compile(r"^(?:장비번호|기기번호|EQUIPMENTNO\.?)$"),
    "model": re.compile(r"^(?:모델명|모델|MODEL|MODELNO\.?)$"),
    "quantity": re.compile(r"^(?:" + "|".join(map(re.escape, cad_text._QTY_WORDS)) + r")$"),
    "capacity": re.compile(r"^(?:(?:정격)?(?:냉방|난방|냉난방)(?:능력|용량|성능)|(?:COOLING|HEATING)CAPACITY)$"),
}


def title_samples(doc):
    counts = defaultdict(Counter)
    representatives = defaultdict(dict)
    headers = defaultdict(dict)
    layers_with_titles = set()
    for entity in doc.modelspace().query("TEXT MTEXT"):
        text = cad._clean(entity.plain_text())
        layer = cad._clean(entity.dxf.layer).casefold() or "0"
        kind = cad_sheets.title_kind(text)
        if kind:
            layers_with_titles.add(layer)
        elif _SCALE.match(text):
            kind = "scale"
        elif _INDOOR_MARK.match(text):
            kind = "indoorMark"
        elif _OUTDOOR_MARK.match(text):
            kind = "outdoorMark"
        else:
            kind = "numericText" if _NUMBER.fullmatch(text) else "otherText"
        if text:
            counts[layer][kind] += 1
            if kind != "otherText":
                representatives[layer].setdefault(kind, text)
            head = cad_text._head_text(text).upper()
            head = head[1:-1] if head.startswith("(") and head.endswith(")") else head.split("(", 1)[0]
            for column, pattern in _EQUIPMENT_HEADERS.items():
                if pattern.fullmatch(head):
                    headers[layer].setdefault(column, text)
    samples = {layer: list(representatives[layer].values()) for layer in layers_with_titles}
    equipment_headers = {layer: values for layer, values in headers.items() if len(values) == len(_EQUIPMENT_HEADERS)}
    return {layer: counts[layer] for layer in layers_with_titles}, samples, equipment_headers


def _bounds(entity, cache):
    kind = entity.dxftype()
    if kind == "INSERT":
        if entity.mcount != 1 or not entity.block():
            return None
        block = entity.block()
        extent = cad_sheets._local_bounds(block.block_record, block, cache)
        points = entity.matrix44().transform_vertices(extent.cube_vertices())
    elif kind == "LINE":
        points = (entity.dxf.start, entity.dxf.end)
    elif kind == "LWPOLYLINE" and not entity.has_arc:
        points = entity.vertices_in_wcs()
    elif kind in _PATHS:
        points = cad_sheets._local_bounds(entity, [entity], cache).cube_vertices()
    elif kind in ("TEXT", "MTEXT"):
        point = entity.ocs().to_wcs(entity.get_placement()[1]) if kind == "TEXT" else entity.dxf.insert
        points = (point,)
    else:
        return None
    xy = [(p.x, p.y) for p in points]
    return geo.box(xy) if xy and all(math.isfinite(v) for p in xy for v in p) else None


def _sheet(box, regions):
    matches = [region for region in regions if cad_sheets.contains_box((region,), box)]
    return matches[0] if len(matches) == 1 else None


def summarize(doc, selection, mm_per_unit):
    """확인된 도곽 안의 객체 외곽과 반복 배치된 장비의 주변 표기를 집계한다."""
    if not selection:
        return {}
    _, _, regions = selection
    out = defaultdict(lambda: defaultdict(Counter))
    positions = defaultdict(list)
    texts = defaultdict(list)
    control_labels = defaultdict(set)
    cache = {}
    border_blocks = {}
    for entity in doc.modelspace():
        kind = entity.dxftype()
        if kind not in (*_PATHS, "INSERT", "TEXT", "MTEXT"):
            continue
        layer = cad._clean(entity.dxf.layer).casefold() or "0"
        if kind == "INSERT":
            name = entity.dxf.name
            if name not in border_blocks:
                border_blocks[name] = cad_sheets._border(entity.block()) if entity.block() else None
            if outer := border_blocks[name]:
                frame = geo.box([(p.x, p.y) for p in entity.matrix44().transform_vertices(outer)])
                if frame in regions:
                    out[layer]["references"]["sheetBorders"] += 1
                    continue
        try:
            bounds = _bounds(entity, cache)
        except (ValueError, TypeError, AttributeError):
            continue
        if bounds is None or (region := _sheet(bounds, regions)) is None:
            continue
        purpose = regions[region]
        if kind in _PATHS:
            out[layer]["sheetPaths"][purpose] += 1
            continue
        center = ((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)
        if kind != "INSERT":
            out[layer]["sheetTexts"][purpose] += 1
            text = cad._clean(entity.plain_text())
            if purpose == "newPlan" and text:
                texts[region].append((center, text))
            continue
        out[layer]["sheetInserts"][purpose] += 1
        if purpose == "newPlan":
            name = entity.dxf.name
            if not cad._excluded(name):
                kinds = geo.unit_kinds(name)
                if kinds == {"OUTDOOR"}:
                    out[layer]["sheetUnits"]["outdoor"] += 1
                elif kinds == {"INDOOR"} or (not kinds and geo.indoor_form(name)):
                    out[layer]["sheetUnits"]["indoor"] += 1
            # 같은 도곽의 동등한 위치를 도면 경계 비교와 같은 0.01 mm 단위로 비교한다.
            relative = tuple(round(v * mm_per_unit, 2) for v in
                             (center[0] - region[0], center[1] - region[1], region[2] - region[0], region[3] - region[1]))
            positions[(layer, entity.dxf.name.casefold(), relative)].append((region, center, bounds))
    for (layer, _, _), instances in positions.items():
        if len({region for region, _, _ in instances}) < 2:
            continue
        contexts = []
        for region, center, bounds in instances:
            # 장비 표기의 기존 탐색 거리 안에 있는 글자만 상세도 문맥 단서로 삼는다.
            nearby = sorted((item for item in texts[region]
                             if geo.box_distance(item[0], bounds) * mm_per_unit <= cad_graph.MARK_MM
                             and (cad_sheets.title_kind(item[1]) == "detail" or _CONTROL_TEXT.search(item[1]))),
                            key=lambda item: math.dist(item[0], center))[:4]
            context = set()
            for point, text in nearby:
                category = "detailText" if cad_sheets.title_kind(text) == "detail" else "controlText" if _CONTROL_TEXT.search(text) else None
                if category:
                    offset = tuple(round((a - b) * mm_per_unit, 2) for a, b in zip(point, center))
                    context.add((category, text, offset))
            contexts.append(context)
        out[layer]["repeatContexts"]["samePlacement"] += len(instances)
        shared = set.intersection(*contexts)
        for category in {item[0] for item in shared}:
            out[layer]["repeatContexts"][category] += len(instances)
        clues = {item[1] for item in shared if item[0] == "controlText"}
        control_labels[layer].update(clues)
        if len(clues) >= 2:
            out[layer]["repeatContexts"]["multipleControlTexts"] += len(instances)
    for layer, clues in control_labels.items():
        if clues:
            out[layer]["repeatContexts"]["controlClues"] = len(clues)
    return out
