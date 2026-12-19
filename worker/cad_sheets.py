"""도곽과 제목으로 신설 냉난방배관 평면도를 구분한다. 좌표는 도면 단위다."""
import math
import re
from collections import defaultdict

from ezdxf import bbox
from ezdxf.math import is_axes_aligned_rectangle_2d

from . import cad_geometry as geo


_TITLE = re.compile(r"(지하\d+층|(?:지상)?\d+층|옥상층?)냉난방(배관철거|배관|철거)평면도")
_OTHER_PLANS = ("제어평면도", "코아평면도", "보양작업평면도", "임시시설평면도", "가스배관철거평면도", "장비기초평면도", "부대공사평면도")
MAX_CACHED_BOUNDS = 120_000


def contains(frames, x, y):
    return any(a <= x <= c and b <= y <= d for a, b, c, d in frames)


def contains_box(frames, box):
    x, y, xx, yy = box
    return any(a <= x <= xx <= c and b <= y <= yy <= d for a, b, c, d in frames)


def _local_bounds(key, entities, cache):
    # 같은 원본도 삽입 위치마다 다른 평면도에 놓이므로 변환 전 범위만 공유한다.
    if cache is not None and key in cache:
        return cache[key]
    extent = bbox.extents(entities, fast=True)
    if not extent.has_data:
        raise ValueError("도형의 범위를 알 수 없음")
    if not all(math.isfinite(v) for v in (*extent.extmin, *extent.extmax)):
        raise ValueError("도형 좌표가 유효하지 않음")
    if cache is not None and len(cache) < MAX_CACHED_BOUNDS:
        cache[key] = extent
    return extent


def includes(frames, borders, entity, matrix, block_bounds, bounds_cache=None):
    """삽입점은 장비에서 멀 수 있어 블록 안의 실제 도형 범위를 사용한다."""
    if entity.dxftype() == "INSERT":
        if entity.mcount != 1:
            raise ValueError("반복 배치된 장비의 소속을 확인해야 함")
        name = entity.dxf.name
        if name not in block_bounds:
            block = entity.block()
            if not block:
                raise ValueError("장비 블록을 확인해야 함")
            if _border(block):
                block_bounds[name] = None
            else:
                block_bounds[name] = _local_bounds(block.block_record, block, bounds_cache).cube_vertices()
        corners = block_bounds[name]
        if corners is None:
            return False
        matrix = entity.matrix44() @ matrix
    elif entity.dxftype() == "LINE":
        corners = (entity.dxf.start, entity.dxf.end)
    else:
        corners = _local_bounds(entity, [entity], bounds_cache).cube_vertices()
    points = [(v.x, v.y) for v in matrix.transform_vertices(corners)]
    if not all(math.isfinite(v) for p in points for v in p):
        raise ValueError("도형 좌표가 유효하지 않음")
    bounds = geo.box(points)
    if not any(geo.box_gap(frame, bounds) == 0 for frame in frames):
        return False
    if not contains_box(frames, bounds) or sum(geo.box_gap(box, bounds) == 0 for box in borders) != 1:
        raise ValueError("평면도 경계를 지나는 도형")
    return True


def _border(block):
    if not any(e.dxftype() == "TEXT" and "".join(e.dxf.text.split()).upper() in
               ("TITLE", "도면명", "NAMEOFDRAWING", "DRAWINGTITLE") for e in block):
        return None
    rectangles = (list(e.vertices_in_wcs()) for e in block if e.dxftype() == "LWPOLYLINE"
                  and len(e) == 4 and e.closed and not e.has_arc)
    return max((r for r in rectangles if is_axes_aligned_rectangle_2d(r)),
               key=lambda r: r[0].distance(r[2]), default=None)


def _borders(doc, inserts):
    for name, refs in inserts.items():
        if len(refs) < 2:
            continue
        block = doc.blocks.get(name)
        if not block or not (outer := _border(block)):
            continue
        for ref in refs:
            if (ref.dxf.rotation or ref.mcount != 1 or ref.dxf.xscale <= 0 or ref.dxf.yscale <= 0
                    or ref.dxf.extrusion != (0, 0, 1)):
                raise ValueError("도곽의 방향이나 반복 배치를 확인해야 함")
            yield geo.box([(v.x, v.y) for v in ref.matrix44().transform_vertices(outer)])


def _plan_title(text):
    if match := _TITLE.fullmatch(text):
        floor, purpose = match.groups()
        return floor.removeprefix("지상").replace("옥상층", "옥상"), "철거" in purpose
    return None


def _titles(texts, *, strict=True):
    for text, x, y, h in texts:
        if text.endswith(_OTHER_PLANS):
            continue
        if "냉난방배관" not in text and "냉난방철거" not in text:
            if strict and text.endswith("평면도") and text not in ("평면도", "철거평면도") and not text.endswith(_OTHER_PLANS):
                raise ValueError("평면도 용도를 알 수 없음")
            continue
        if text.endswith("냉난방배관"):
            # 지하층이나 옥상의 긴 제목은 표제란에서 두 줄로 나뉜다.
            below = [t for t, a, b, height in texts if abs(x - a) < h and 0 < y - b <= 3 * h and height == h]
            if len(below) == 1:
                text += below[0]
            elif strict:
                raise ValueError("두 줄로 나뉜 평면도 제목을 확인해야 함")
            else:
                continue
        if "평면도" in text:
            heading = _plan_title(text)
            if not heading and strict:
                raise ValueError("냉난방배관 평면도 용도가 모호함")
            if heading:
                yield (*heading, x, h)


def title_kind(text):
    """명시된 제목의 용도를 확인한다. 본문에 들어 있는 단어 하나로 분류하지 않는다."""
    text = "".join(text.split()).upper()
    if match := _TITLE.fullmatch(text):
        return "demolitionPlan" if "철거" in match[2] else "newPlan"
    if text.endswith(_OTHER_PLANS):
        return "auxiliaryPlan"
    if text.endswith("계통도"):
        return "diagram"
    if text.endswith("상세도"):
        return "detail"
    if text.endswith("도면목록표"):
        return "index"
    if text.endswith(("일람표", "범례표", "기호표")):
        return "table"
    if text.endswith("평면도"):
        return "otherPlan"
    return None


def hint_points(hints, mm_per_unit):
    for unit in hints.get("units", []):
        yield unit["x"]/mm_per_unit, unit["y"]/mm_per_unit
    for link in hints.get("links", []):
        if link.get("candidate") is not None:
            continue
        for x, y in (link["from"], link["to"]):
            yield x/mm_per_unit, y/mm_per_unit


def select_plans(doc, hints, mm_per_unit):
    selection = classify_sheets(doc, hints, mm_per_unit)
    return selection[:2] if selection else ()


def classify_sheets(doc, hints, mm_per_unit):
    """신설과 철거의 층 목록, 도면 제목과 표제란이 모두 맞을 때만 분리한다."""
    inserts = defaultdict(list)
    texts = []
    for e in doc.modelspace():
        if e.dxftype() == "INSERT":
            inserts[e.dxf.name].append(e)
        elif e.dxftype() in ("TEXT", "MTEXT"):
            text = "".join(e.plain_text().split())
            if "냉난방배관" in text or text.endswith(("평면도", "계통도", "상세도", "일람표", "범례표", "목록표")):
                if e.dxftype() == "TEXT":
                    at = e.ocs().to_wcs(e.get_placement()[1])
                    texts.append((text, at.x, at.y, e.dxf.height))
                else:
                    texts.append((text, e.dxf.insert.x, e.dxf.insert.y, e.dxf.char_height))
    if not any("철거평면도" in t for t, *_ in texts):
        return ()
    borders = list(_borders(doc, inserts))
    if not borders or len(borders) > 512 or len(texts) > 4096:
        return ()
    sheets = defaultdict(list)
    for text, x, y, height in texts:
        matches = [box for box in borders if contains([box], x, y)]
        if len(matches) != 1:
            return ()
        sheets[matches[0]].append((text, x, y, height))
    new, old, kinds = {}, {}, {}
    for box in borders:
        local = sheets[box]
        if not local:
            return ()
        if any(t.endswith("도면목록표") for t, *_ in local):
            # 실제 평면도 제목 두 개가 같은 도곽에 있으면 목록표로 단정할 수 없다.
            headings = defaultdict(list)
            for floor, demolition, x, height in _titles(local, strict=False):
                headings[floor, demolition].append((height, x))
            if any(h1 < h2 and x1 > x2 for values in headings.values() for h1, x1 in values for h2, x2 in values):
                return ()
            kinds[box] = "index"
            continue
        titles = list(_titles(local))
        if not titles:
            if any(t in ("철거평면도", "평면도") for t, *_ in local):
                return ()
            if any(t.endswith(_OTHER_PLANS) for t, *_ in local):
                kinds[box] = "auxiliaryPlan"
            elif any(t.endswith("계통도") for t, *_ in local):
                kinds[box] = "diagram"
            elif any(t.endswith("상세도") for t, *_ in local):
                kinds[box] = "detail"
            elif any(t.endswith(("일람표", "기호표", "범례표")) for t, *_ in local):
                kinds[box] = "table"
            else:
                kinds[box] = "other"
            continue
        # 맞닿은 도곽의 변환 오차는 0.01 mm까지 허용한다.
        if len(titles) != 2 or any(other != box and all(
                min(box[i + 2], other[i + 2]) - max(box[i], other[i]) > 0.01 / mm_per_unit
                for i in (0, 1)) for other in borders):
            return ()
        small, large = sorted(titles, key=lambda t: t[3])
        floor, demolition, x, height = small
        if small[:2] != large[:2] or height >= large[3] or x <= large[2]:
            return ()
        if any(t.endswith(_OTHER_PLANS) and h >= height and re.match(r"(?:지하|지상)?\d+층|옥상", t)
               for t, _, _, h in local):
            return ()
        if any(t.endswith("계통도") and h >= height for t, _, _, h in local):
            return ()
        plans = old if demolition else new
        if floor in plans:
            return ()
        plans[floor] = box
        kinds[box] = "demolitionPlan" if demolition else "newPlan"
    if not new or new.keys() != old.keys():
        return ()
    frames = {box: floor for floor, box in new.items()}
    for e in doc.entitydb.values():
        if e.xdata and any(app.startswith("LATS_") or app == "DVM" and e.dxftype() == "INSERT" for app in e.xdata.data):
            return ()
    if hints and not all(contains(frames, x, y) for x, y in hint_points(hints, mm_per_unit)):
        return ()
    return frames, borders, kinds
