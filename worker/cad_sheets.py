"""도곽과 제목으로 신설 냉난방배관 평면도를 구분한다. 좌표는 도면 단위다."""
import math
import re
from collections import defaultdict

from ezdxf import bbox
from ezdxf.math import Matrix44, Vec3, is_axes_aligned_rectangle_2d

from . import cad_geometry as geo


_FLOOR = r"지하\d+층|(?:지상)?\d+층|옥상층?|옥탑층?|지붕층"
_TITLE = re.compile(rf"({_FLOOR})냉난방(배관철거|배관|철거|설치)평면도")
_REVISION = re.compile(r"\(?((?:\d+차)?변경(?:전|후))\)?")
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
                # 형상이 없는 삽입점은 장비나 배관의 위치 근거가 될 수 없다.
                return False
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
    rectangles = [list(e.vertices_in_wcs()) for e in block if e.dxftype() == "LWPOLYLINE"
                  and len(e) == 4 and e.closed and not e.has_arc]
    lines, vertical = set(), defaultdict(set)
    for entity in block.query("LINE"):
        a, b = sorted(tuple(round(value, 6) for value in (p.x, p.y)) for p in (entity.dxf.start, entity.dxf.end))
        if a == b or a[0] != b[0] and a[1] != b[1]:
            continue
        lines.add((a, b))
        if a[0] == b[0]:
            vertical[a].add(b[1])
            vertical[b].add(a[1])
    for a, b in lines:
        if a[1] != b[1]:
            continue
        for y in vertical[a] & vertical[b]:
            c, d = (a[0], y), (b[0], y)
            if (c, d) in lines:
                rectangles.append([Vec3(p) for p in (a, b, d, c)])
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


def _drawn_borders(doc, texts):
    """도곽 블록 대신 바깥 사각형과 안쪽 사각형을 반복해 그린 시트를 찾는다."""
    rectangles = set()

    def collect(entities, transform):
        for entity in entities:
            if entity.dxftype() != "LWPOLYLINE" or len(entity) != 4 or not entity.closed or entity.has_arc:
                continue
            points = list(transform.transform_vertices(entity.vertices_in_wcs()))
            if not is_axes_aligned_rectangle_2d(points):
                continue
            box = geo.box([(p.x, p.y) for p in points])
            if any(contains([box], x, y) and box[2]-box[0] > 10*h and box[3]-box[1] > 10*h
                   for _, x, y, h in texts):
                rectangles.add(box)

    collect(doc.modelspace(), Matrix44())
    for ref in doc.modelspace().query("INSERT"):
        if ref.mcount == 1 and ref.block():
            collect(ref.block(), ref.matrix44())
    if len(rectangles) > 1024:
        return []
    templates = defaultdict(set)
    for outer in rectangles:
        x, y, xx, yy = outer
        width, height = xx-x, yy-y
        for inner in rectangles:
            a, b, c, d = inner
            margins = ((a-x)/width, (b-y)/height, (xx-c)/width, (yy-d)/height)
            if all(0 < margin < .1 for margin in margins):
                template = (round(width/height, 3), *(round(margin, 3) for margin in margins))
                templates[template].add(outer)
    viable = [boxes for boxes in templates.values() if len(boxes) >= 2
              and any("배관계통도" in t and contains(boxes, x, y) for t, x, y, _ in texts)
              and any(_plan_title(t, True) and contains(boxes, x, y) for t, x, y, _ in texts)]
    if not viable:
        return []
    # 같은 종이의 축척은 달라도 여백의 비율은 같다. 겹치는 다른 양식은 확정하지 않는다.
    boxes = max(viable, key=len)
    if any(other != boxes and not other <= boxes for other in viable):
        return []
    return sorted(boxes)


def _expand_borders(doc, borders, texts, mm_per_unit):
    """오른쪽 표제란과 같은 높이의 바깥 네 직선으로 전체 도곽을 복원한다."""
    if not borders or all(contains(borders, x, y) for _, x, y, _ in texts):
        return borders
    lines = set()
    threshold = min((10*h for _, _, _, h in texts if h > 0), default=math.inf)
    digits = max(0, math.ceil(math.log10(mm_per_unit/.01)))

    def collect(entities, matrix):
        for entity in entities.query("LINE"):
            start, end = matrix.transform_vertices((entity.dxf.start, entity.dxf.end))
            if start.distance(end) < threshold:
                continue
            a, b = sorted((round(v.x, digits), round(v.y, digits)) for v in (start, end))
            if a != b and (a[0] == b[0] or a[1] == b[1]):
                lines.add((a, b))

    collect(doc.modelspace(), Matrix44())
    for ref in doc.modelspace().query("INSERT"):
        if ref.mcount == 1 and ref.block():
            collect(ref.block(), ref.matrix44())
    vertical = defaultdict(set)
    for a, b in lines:
        if a[0] == b[0]:
            vertical[a].add(b[1])
            vertical[b].add(a[1])
    rectangles = set()
    for a, b in lines:
        if a[1] == b[1]:
            for y in vertical[a] & vertical[b]:
                if ((a[0], y), (b[0], y)) in lines:
                    rectangles.add((a[0], min(a[1], y), b[0], max(a[1], y)))
    expanded = []
    for x, y, xx, yy in borders:
        # 표제란 안쪽으로 여백이 조금 있고 오른쪽 끝이 같은 바깥 사각형을 고른다.
        width, height = xx-x, yy-y
        choices = [r for r in rectangles if r[0] < x and r[1] <= y+.01/mm_per_unit and xx <= r[2]+.01/mm_per_unit
                   and yy <= r[3]+.01/mm_per_unit and r[2]-xx < width and y-r[1] < .1*height and r[3]-yy < .1*height]
        # 하나의 바깥 사각형이 다른 표제란까지 감싸면 시트 구역을 확정할 수 없다.
        choices = [r for r in choices if sum(contains_box([r], b) for b in borders) == 1]
        expanded.append(min(choices, key=lambda r: (r[2]-r[0])*(r[3]-r[1])) if choices else (x, y, xx, yy))
    return expanded


def _plan_title(text, installation=False):
    text = text.replace("냉.난방", "냉난방").replace("냉,난방", "냉난방").replace("냉난방기", "냉난방")
    text = re.sub(rf"^냉난방({_FLOOR})", r"\1냉난방", text)
    if installation:
        text = re.sub(rf"^({_FLOOR})(설치|철거)평면도", r"\1냉난방\2평면도", text)
    revisions = _REVISION.findall(text)
    if len(revisions) > 1:
        return None
    if match := _TITLE.fullmatch(_REVISION.sub("", text)):
        floor, purpose = match.groups()
        floor = "옥상" if floor in ("옥상층", "옥탑층", "옥탑", "지붕층") else floor.removeprefix("지상")
        return floor, "철거" in purpose or any(
            revision.endswith("전") for revision in revisions)
    return None


def _auxiliary(text):
    return text.endswith(_OTHER_PLANS) or bool(re.search(
        r"(?:도시가스배관|환기배관|타공및점검구위치|천장마감재수선범위)(?:설치)?평면도$", text))


def _titles(texts, *, strict=True, installation=False):
    for text, x, y, h in texts:
        text = text.replace("냉.난방", "냉난방").replace("냉,난방", "냉난방").replace("냉난방기", "냉난방")
        if _auxiliary(text):
            continue
        if _plan_title(text, installation):
            yield (*_plan_title(text, installation), x, h)
            continue
        if "냉난방배관" not in text and "냉난방철거" not in text:
            if strict and text.endswith("평면도") and text not in ("평면도", "철거평면도", "설치평면도") and not _auxiliary(text):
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
            heading = _plan_title(text, installation)
            if not heading and strict:
                raise ValueError("냉난방배관 평면도 용도가 모호함")
            if heading:
                yield (*heading, x, h)


def title_kind(text):
    """명시된 제목의 용도를 확인한다. 본문에 들어 있는 단어 하나로 분류하지 않는다."""
    text = "".join(text.split()).upper()
    if heading := _plan_title(text):
        return "demolitionPlan" if heading[1] else "newPlan"
    title = re.sub(r"(?:\([^()]+\))?(?:-\d+)?$", "", text)
    if _auxiliary(title):
        return "auxiliaryPlan"
    if title.endswith("계통도"):
        return "diagram"
    if title.endswith("상세도"):
        return "detail"
    if title.endswith("도면목록표"):
        return "index"
    if title.endswith(("일람표", "범례표", "기호표")):
        return "table"
    if title.endswith("평면도"):
        return "otherPlan"
    return None


def hint_points(hints, mm_per_unit):
    for unit in hints.get("units", []):
        yield unit["x"]/mm_per_unit, unit["y"]/mm_per_unit
    for link in hints.get("links", []):
        if link.get("candidate") is not None and not str(link["candidate"]).startswith("AGENT-"):
            continue
        for x, y in (link["from"], link["to"]):
            yield x/mm_per_unit, y/mm_per_unit


def select_plans(doc, hints, mm_per_unit, details=False, floor_names=None, deadline_check=None):
    selection = classify_sheets(doc, hints, mm_per_unit, floor_names, deadline_check=deadline_check)
    return (selection if details else selection[:2]) if selection else ()


def _placed_contracts(doc, deadline_check=None):
    lats, dvm, attributes = False, False, False
    pending, visited = [doc.modelspace()], set()
    while pending:
        for e in pending.pop():
            if deadline_check:
                deadline_check()
            if e.xdata:
                lats |= any(app.startswith("LATS_") for app in e.xdata.data)
                if e.dxftype() == "INSERT" and e.has_xdata("DVM"):
                    keys = {value for code, value in e.get_xdata("DVM") if code == 1000}
                    dvm |= bool(keys & {"OBJECT_ID", "objectId", "OWNER_ID", "objectidOD", "SYSTEM_ID",
                                        "SCHK_SYSTEM_ID", "MARK_HANDLE", "markHandle", "PIT_ID"})
            if e.dxftype() == "INSERT":
                attributes |= {"CAP", "MNAME", "NO"} <= {a.dxf.tag.upper() for a in e.attribs}
                if e.dxf.name not in visited and (block := e.block()):
                    visited.add(e.dxf.name)
                    pending.append(block)
    return lats, dvm, attributes


def classify_sheets(doc, hints, mm_per_unit, floor_names=None, deadline_check=None):
    """신설과 철거의 층 목록, 도면 제목과 표제란이 모두 맞을 때만 분리한다."""
    inserts = defaultdict(list)
    texts = []
    for e in doc.modelspace():
        if deadline_check:
            deadline_check()
        if e.dxftype() == "INSERT":
            inserts[e.dxf.name].append(e)
        elif e.dxftype() in ("TEXT", "MTEXT"):
            text = "".join(e.plain_text().split())
            if "냉난방배관" in text or title_kind(text):
                if e.dxftype() == "TEXT":
                    at = e.ocs().to_wcs(e.get_placement()[1])
                    texts.append((text, at.x, at.y, e.dxf.height))
                else:
                    texts.append((text, e.dxf.insert.x, e.dxf.insert.y, e.dxf.char_height))
    if not any("철거평면도" in t or _REVISION.search(t) or
               title_kind(t) == "diagram" and ("냉난방" in t or "배관,제어" in t) for t, *_ in texts):
        return ()
    borders = list(_borders(doc, inserts))
    drawn = not borders
    if drawn:
        borders = _drawn_borders(doc, texts)
    else:
        borders = _expand_borders(doc, borders, texts, mm_per_unit)
    if deadline_check:
        deadline_check()
    if not borders or len(borders) > 512 or len(texts) > 4096:
        return ()
    sheets = defaultdict(list)
    for text, x, y, height in texts:
        matches = [box for box in borders if contains([box], x, y)]
        if len(matches) != 1:
            return ()
        sheets[matches[0]].append((text, x, y, height))
    new, old, kinds = defaultdict(list), {}, {}
    installation = any("냉난방" in t and "배관계통도" in t for t, *_ in texts)
    # 별도의 계통도가 확인돼야 제목을 알 수 없는 나머지 시트를 보류할 수 있다.
    partial = any(any(title_kind(t) == "diagram" for t, *_ in local)
                  and not any(_plan_title(t, installation) for t, *_ in local)
                  for local in sheets.values())
    for box in borders:
        if deadline_check:
            deadline_check()
        local = sheets[box]
        if not local:
            if partial:
                kinds[box] = "unconfirmed"
                continue
            return ()
        if any(title_kind(t) == "index" for t, *_ in local):
            # 실제 평면도 제목 두 개가 같은 도곽에 있으면 목록표로 단정할 수 없다.
            headings = defaultdict(list)
            for floor, demolition, x, height in _titles(local, strict=False, installation=installation):
                headings[floor, demolition].append((height, x))
            if any(h1 < h2 and x1 > x2 for values in headings.values() for h1, x1 in values for h2, x2 in values):
                return ()
            kinds[box] = "index"
            continue
        if not any(_plan_title(t, installation) for t, *_ in local):
            if any(_auxiliary(t) for t, *_ in local):
                kinds[box] = "auxiliaryPlan"
                continue
            if any(title_kind(t) == "diagram" for t, *_ in local):
                kinds[box] = "diagram"
                continue
        titles = list(_titles(local, installation=installation))
        if len(titles) == 1 and installation:
            floor, demolition, x, height = titles[0]
            generic = [(a, h) for text, a, _, h in local
                       if text in (("철거평면도",) if demolition else ("평면도", "설치평면도"))
                       and a > x and h < height]
            if len(generic) == 1:
                titles.append((floor, demolition, *generic[0]))
        if not titles:
            if any(t in ("철거평면도", "평면도", "설치평면도") for t, *_ in local) and not any(_auxiliary(t) for t, *_ in local):
                return ()
            if any(title_kind(t) == "auxiliaryPlan" for t, *_ in local):
                kinds[box] = "auxiliaryPlan"
            elif any(title_kind(t) == "diagram" for t, *_ in local):
                kinds[box] = "diagram"
            elif any(title_kind(t) == "detail" for t, *_ in local):
                kinds[box] = "detail"
            elif any(title_kind(t) == "table" for t, *_ in local):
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
            if partial and small[:2] != large[:2]:
                kinds[box] = "unconfirmed"
                continue
            return ()
        if any(t.endswith(_OTHER_PLANS) and h >= height and re.match(r"(?:지하|지상)?\d+층|옥상", t)
               for t, _, _, h in local):
            return ()
        if any(t.endswith("계통도") and h >= height for t, _, _, h in local):
            return ()
        if demolition:
            if floor in old:
                return ()
            old[floor] = box
        else:
            if any(abs(box[1]-other[1])*mm_per_unit <= .01 for other in new[floor]):
                return ()
            new[floor].append(box)
        kinds[box] = "demolitionPlan" if demolition else "newPlan"
    if not new or (old and ((new.keys() != old.keys() and not (partial and installation and new.keys() <= old.keys()))
                            or any(len(boxes) != 1 for boxes in new.values()))):
        return ()
    frames = {box: floor for floor, boxes in new.items() for box in boxes}
    # 층 이름을 재사용한 묶음은 같은 도곽 높이로 정렬된 행에서만 따로 읽는다.
    for boxes in new.values():
        if len(boxes) > 1 and any(not any(other != box and abs(box[1]-other[1])*mm_per_unit <= .01
                                         and abs(box[3]-other[3])*mm_per_unit <= .01 for other in frames) for box in boxes):
            return ()
    if floor_names is not None:
        floor_names.update((box, (floor, "INSTALLATION")) for box, floor in frames.items())
        floor_names.update((box, (floor, "DEMOLITION")) for floor, box in old.items())
    lats, dvm, attributes = _placed_contracts(doc, deadline_check)
    if lats or dvm and not (attributes and "diagram" in kinds.values()):
        return ()
    if (hints and "diagram" not in kinds.values()
            and not all(contains(frames, x, y) for x, y in hint_points(hints, mm_per_unit))):
        return ()
    return frames, borders, kinds
