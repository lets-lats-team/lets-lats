"""설치 도면의 배관 끝과 지시 글씨를 대조한다. 글씨로 선이나 길이를 만들지 않는다."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, replace

from ezdxf.math import Matrix44

from . import cad_floor_view, cad_geometry, cad_sheets, cad_text

_ACTION = re.compile(r"연결|접속|분기|분지|재사용|기존.*배관.*사용|배관변경|추가|코아|코어|타공|(?:추후|향후|후속)공사|철거|막음|마개")
_DOMAIN = re.compile(r"배관|실외기|냉매|드레인|배수|기존|층|코아|코어|타공|추후|제어선|제어기|통신선|공사")
_CONTROL = re.compile(r"중앙제어|자동제어|PC제어|제어기|제어선|컨트롤러|전원선|통신선|도시가스|(?<!냉매)가스배관|분전반|전선|전기공사|트레이|장비기초|실외기받침|[스슬]리브", re.I)
_NON_COLD_SHEET = re.compile(r"도시가스|(?<!냉매)가스배관|제어평면|제어계통|환기배관|소화배관|위생배관|(?<!냉)난방배관")
_NON_COLD_TEXT = re.compile(r"소화배관|위생배관|급수|오수|오배수|고가수조|(?<!냉)난방배관|도시가스|가스메타기|가스계량기")
_FLOOR = re.compile(r"(?:지하)?\d+층|옥상|옥탑|입상|바닥코[아어]|슬라브타공|바닥타공")
_GLOBAL_SCOPE = re.compile(r"재사용을원칙|재사용하되|철거후(?:신규.{0,30}설치(?:하는)?|재설치)공사|시방서.*공사")
_PIPE = r"(?:배관|드레인|배수관)"
_ACCESSORY = re.compile(r"트레이|커버|[스슬]리브|가대|기초|받침|방진|마감재|텍스|천[장정]틀|천[장정]재|전등|분전함|디퓨[저져]|보양|석면|H-BEAM", re.I)
_REFERENCE = re.compile(r"(?:길이|치수|크기|구경|관경|용량|표준|위치|점검구)(?:확인|검토|협의|표)?[.)：:]*$|(?:필요시|상이하면|상이함).*?(?:공사에포함|보고|보수)|(?:작업|시공|착공).*?(?:협의|확인).*?(?:시공|착공|진행)|(?:보온재|마감재).*?사용할것")
_PIPE_JOIN = re.compile(_PIPE + r"(?:\([^)]*\))?(?:에서|에|과|와|으로|을|를)?(?:절단후)?(?:연결|접속|분기(?!관)|분지(?!관))")
_DIRECT_REUSE = re.compile(_PIPE + r"(?:\([^)]*\)|[,，][^,.]{1,12})?(?:은|는|을|를)?(?:기존)?(?:재사용|사용하(?:되|므로))|재사용(?:하는)?배관")
_DIRECT_DEMO = re.compile(r"(?:실내기|실외기|배관)(?:\([^)]*\))?(?:을|를|은|는|등)?철거|철거(?:후신설)?배관")
_OUTDOOR_JOIN = re.compile(r"실외기(?:\([^)]*\))?(?:에|로|와|과)(?:연결|접속|배관변경|추가)")
_FLOOR_JOIN = re.compile(r"(?:\d+층|옥상|옥탑|입상배관)(?:에|으로|과|와)?(?:연결|접속|분기|분지)")
END_KINDS = ("EXISTING_PIPE", "FUTURE_END")


def compact(text):
    return re.sub(r"\s+", "", text)


def relevant(text):
    text = compact(text)
    return bool(_ACTION.search(text) and _DOMAIN.search(text) and not cad_sheets.title_kind(text))


def classify(text, sheet=None):
    """원문 자체의 뜻과 배관 종류. 혼합 원문과 판단 근거 없는 용도는 따로 남긴다."""
    t = compact(text)
    cold, drain = "냉매" in t, bool(re.search(r"드레인|배수배관|배수관", t))
    mixed = cold and drain or (cold or drain) and (_CONTROL.search(t) or _NON_COLD_TEXT.search(t))
    medium = "MIXED" if mixed else "REFRIGERANT" if cold else "DRAIN" if drain else "UNKNOWN"
    if sheet and _NON_COLD_SHEET.search(compact(sheet)):
        return "UNRELATED", "OTHER"
    if _GLOBAL_SCOPE.search(t) and re.search(r"냉난방|냉매배관|실내기|실외기", t) and "철거" in t:
        return "DEMOLITION", medium
    if not cold and _NON_COLD_TEXT.search(t):
        return "UNRELATED", "OTHER"
    if re.search(r"(?:철거한|철거된).*(?:반납|운반|보관|폐기)", t):
        return "UNRELATED", medium
    if _DIRECT_DEMO.search(t):
        return ("UNKNOWN" if "재사용" in t else "DEMOLITION"), medium
    join, reuse = _PIPE_JOIN.search(t), _DIRECT_REUSE.search(t)
    if medium == "UNKNOWN" and (control := _CONTROL.search(t)):
        if not any(action and action.end() <= control.start() for action in (join, reuse)):
            return "UNRELATED", "OTHER"
        # 보조 설비 조건이 뒤따르는 일반 배관 문구는 뜻만 확인하고 냉매 접속을 보류한다.
        medium = "MIXED"
    # 행위를 직접 받는 배관 이름이 있으면 뒤의 치수나 확인 조건으로 문구의 뜻을 바꾸지 않는다.
    if re.search(r"(?:추후|향후|후속)공사.*배관.*(?:설치|막음|마개)|배관(?:은|는|을|를)?(?:막음|마개)", t):
        return "FUTURE_END", medium
    if join:
        prefix = t[:join.start()]
        if ("기존" in prefix and not re.search(r"실외기|실내기|장비|가대|기초|제어선", prefix.rsplit("기존", 1)[-1])
                and not re.search(r"(?:연결|접속)(?:되어|되는|된)(?:있는지|여부|상태)", t)):
            return "EXISTING_CONNECTION", medium
    if reuse:
        return "REUSE", medium
    if _ACCESSORY.search(t) and not _FLOOR.search(t):
        return "UNRELATED", medium if cold or drain else "OTHER"
    if re.search(r"벽체(?:코[아어]|타공)", t):
        return "UNRELATED", medium
    if re.search(r"보(?:[,/·]|및|와|과)슬라브|슬라브(?:[,/·]|및|와|과)보", t) and not re.search(r"바닥|입상|\d+층", t):
        return "UNKNOWN", medium
    if _OUTDOOR_JOIN.search(t):
        return "OUTDOOR_CONNECTION", medium
    if _FLOOR_JOIN.search(t):
        return "FLOOR_TRANSFER", medium
    if re.search(r"(?:분지관|분기관)(?:\([^)]*\))?$", t) and not re.search(r"설치|철거|재사용|교체|변경|추가|접속|(?:에|로)연결", t):
        return "UNRELATED", medium
    if _REFERENCE.search(t) or re.fullmatch(r"\W*연결배관\W*", t) or re.search(r"타공부위(?:마감|치수)|(?:공사|작업)시.*(?:일정|순서).*협의", t):
        return "UNRELATED", medium
    if "철거" in t and re.search(r"배관|실외기|실내기|냉난방", t) and not _ACCESSORY.search(t):
        return "DEMOLITION", medium
    if "실외기" in t and re.search(r"연결|접속|배관변경|추가", t):
        return "OUTDOOR_CONNECTION", medium
    if _FLOOR.search(t) and re.search(r"연결|접속|분기|분지|코[아어]|타공", t):
        return "FLOOR_TRANSFER", medium
    if re.search(r"(?:코[아어]|타공)", t):
        return "UNKNOWN", medium
    return "UNKNOWN", medium


@dataclass(frozen=True)
class Leader:
    handle: str
    group: str
    layer: str
    tail: tuple
    tip: tuple
    annotation: str | None = None


def _leaders(doc, roles, labels):
    layers = {l.layer.casefold() for l in labels if l.layer != "0"}
    groups = {l.group for l in labels if l.group}
    role_map = {name.casefold(): role for name, role in roles.items()}
    hidden = {layer.dxf.name.casefold() for layer in doc.layers if layer.is_off() or layer.is_frozen()}
    result = []

    def visit(entities, matrix, group="", inherited="0", depth=0):
        for entity in entities:
            layer = entity.dxf.layer if entity.dxf.layer != "0" else inherited
            kind = entity.dxftype()
            if layer.casefold() in hidden or entity.dxf.get("invisible", 0):
                continue
            if kind == "INSERT" and depth < cad_text.MAX_NEST and (group or entity.dxf.handle in groups):
                if entity.mcount == 1 and (block := entity.block()) is not None:
                    visit(block, entity.matrix44() @ matrix, group or entity.dxf.handle, layer, depth + 1)
            if kind == "LEADER":
                if len(entity.vertices) >= 2:
                    points = [(p.x, p.y) for p in matrix.transform_vertices(entity.vertices)]
                    result.append(Leader(entity.dxf.handle, group, layer, points[-1], points[0],
                                         entity.dxf.get("annotation_handle")))
            elif kind in ("LWPOLYLINE", "POLYLINE") and (layer.casefold() in layers or
                    role_map.get(layer.casefold()) in ("ANNOTATION", "PIPE_TAG")):
                points, bad = cad_geometry.polyline_points(entity, matrix)
                if bad or entity.is_closed or len(points) < 5 or any(p[2] for p in points):
                    continue
                pts = [p[:2] for p in points]
                tip, a, b, end = pts[-4:]
                if tip != end or a == b or a == tip or b == tip:
                    continue
                # 지시선 화살촉은 축의 끝과 화살촉 양쪽이 이루는 삼각형이다.
                base = ((a[0]+b[0])/2, (a[1]+b[1])/2)
                if math.dist(tip, base) < math.dist(a, b) or math.dist(pts[-5], tip) <= math.dist(tip, base):
                    continue
                result.append(Leader(entity.dxf.handle, group, layer, pts[0], tip))
    visit(doc.modelspace(), Matrix44())
    return result


def _leader_for(label, leaders):
    direct = [l for l in leaders if l.group == label.group and l.annotation == label.handle]
    if direct:
        return (direct[0], False) if len(direct) == 1 else (None, True)
    point = (label.x, label.y)
    half = cad_text._text_width(label.text, label.height) / 2
    matches = []
    for l in leaders:
        if l.group != label.group or l.layer.casefold() != label.layer.casefold():
            continue
        dx, dy = abs(l.tail[0]-point[0]), abs(l.tail[1]-point[1])
        if dy <= label.height and -label.height <= dx-half <= 2*label.height:
            matches.append(l)
    return (matches[0], False) if len(matches) == 1 else (None, len(matches) > 1)


def _sheet_at(label, sheet_kinds, headings, regions):
    point = (label.x, label.y)
    region = cad_floor_view.region_at(regions, point)
    boxes = [box for box in sheet_kinds if cad_sheets.contains([box], *point)]
    if len(boxes) != 1:
        title = region["label"] if region else None
        return region, "unconfirmed" if sheet_kinds else None, title, title
    box = boxes[0]
    titles = headings[box]
    # 보조 배관 평면과 제어 평면은 제목 자체가 배관 종류의 근거다.
    non_cold = next((title for title in titles if _NON_COLD_SHEET.search(compact(title))), None)
    cold = next((title for title in titles if not _NON_COLD_SHEET.search(compact(title)) and
                 re.search(r"냉난방.*(?:배관|설치|철거)|냉매배관", compact(title))), None)
    if non_cold and cold:
        return region, "unconfirmed", f"{cold} / {non_cold}", None
    title = (cold if region else non_cold) or (titles[0] if titles else (region["label"] if region else None))
    return region, sheet_kinds[box], title, title


def _terminal_match(label, note, leader, region, terminals, regions, scale, pipes, drain_paths):
    if (not region or region["purpose"] not in ("INSTALLATION", "FLOOR") or label.role == "DEMOLITION"
            or note["medium"] not in ("REFRIGERANT", "UNKNOWN")):
        return None
    if not leader and note["medium"] != "REFRIGERANT":
        return None
    tip = leader.tip if leader else (label.x, label.y)
    if cad_floor_view.region_at(regions, tip) != region:
        return None
    # 냉매가 명시된 지시선은 글자 크기에 따른 화살촉 주변 오차를 허용한다.
    # 용도가 명시되지 않은 지시선은 실제 냉매 끝과 맞닿아야 한다.
    radius = ((2 if leader else 1) * label.height if note["medium"] == "REFRIGERANT" else 10 / scale)
    candidates = [(key, end) for key, end in terminals
                  if math.dist(tip, (end["x"], end["y"])) <= radius
                  and cad_floor_view.region_at(regions, (end["x"], end["y"])) == region]
    if len(candidates) != 1 or candidates[0][1]["kind"] != "OPEN":
        return None
    _, end = candidates[0]
    distance = math.dist(tip, (end["x"], end["y"]))
    if any(min((cad_geometry.project(tip, a, b)[0] for a, b in zip(path, path[1:])), default=math.inf)
           + 10 / scale < distance for path in pipes):
        return None
    for path, bad in drain_paths:
        drain_distance = (cad_geometry.box_distance(tip, cad_geometry.box(path)) if bad else
                          min((cad_geometry.project(tip, a, b)[0] for a, b in zip(path, path[1:])), default=math.inf))
        if drain_distance <= 10 / scale or drain_distance + 10 / scale < distance:
            return None
    return candidates[0]


def _point(point, scale):
    return [v*scale for v in point]


def _note_parts(label):
    # 시방서 한 개체의 여러 조항은 원문과 개체 좌표를 유지하되 끝 위치로 해석하지 않는다.
    parts = re.split(r"\n(?=[ \t]*(?:[-*※]|\d+[.)])\s*)", label.text)
    if len(parts) == 1:
        return [(label, False)]
    return [(replace(label, text=part.strip()), True) for part in parts if part.strip()]


def _drain_paths(doc, roles):
    drain_layers = {name.casefold() for name, role in roles.items() if role == "DRAIN_PIPE"}
    drain_layers.update(layer.dxf.name.casefold() for layer in doc.layers
                        if re.search(r"드레인|배수|DRAIN|CONDENSATE", layer.dxf.name, re.I))
    cache = {}
    paths = []

    def contains_drain(block, seen):
        if block.name in cache:
            return cache[block.name]
        if block.name in seen:
            return False
        seen = seen | {block.name}
        found = any(e.dxf.layer.casefold() in drain_layers or
                    (e.dxftype() == "INSERT" and (child := e.block()) is not None and contains_drain(child, seen))
                    for e in block)
        cache[block.name] = found
        return found

    def visit(entities, matrix, inherited="0", depth=0):
        for e in entities:
            layer = inherited if e.dxf.layer == "0" else e.dxf.layer
            drain = layer.casefold() in drain_layers
            if e.dxftype() == "INSERT" and depth < cad_text.MAX_NEST:
                block = e.block()
                if block is not None and (drain or contains_drain(block, set())):
                    for insert in e.multi_insert() if e.mcount > 1 else [e]:
                        visit(block, insert.matrix44() @ matrix, layer, depth+1)
            elif drain and e.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "SPLINE"):
                points, bad = cad_geometry.polyline_points(e, matrix)
                if len(points) >= 2:
                    paths.append((points, bad))
    if drain_layers:
        visit(doc.modelspace(), Matrix44())
    return paths


def collect(doc, roles, labels, systems, regions, sheet_kinds, scale):
    candidates = [(part, clause) for l in labels if l.height > 0 and math.isfinite(l.x+l.y+l.height)
                  for part, clause in _note_parts(l) if relevant(part.text)]
    if not candidates:
        return []
    leaders = _leaders(doc, roles, [label for label, clause in candidates if not clause])
    headings = defaultdict(list)
    for label in sorted(labels, key=lambda l: -l.height):
        if cad_sheets.title_kind(label.text):
            for box in sheet_kinds:
                if cad_sheets.contains([box], label.x, label.y) and label.text not in headings[box]:
                    headings[box].append(label.text)
    terminals = [(s["key"], end) for s in systems for end in s["graph"].get("terminals", ()) if end["kind"] in ("OPEN", "PENDING_UNIT")]
    units = [(s["key"], unit) for s in systems for unit in s["graph"].get("candidates", ())]
    pipes = [[p if len(p) == 3 else [*p, 0] for p in pipe["points"]] for s in systems for pipe in s["graph"].get("pipes", ())]
    drain_paths = _drain_paths(doc, roles) if any(classify(l.text)[0] in ("EXISTING_CONNECTION", "FUTURE_END")
                                                  for l, clause in candidates if not clause) else []
    notes, attachments = [], defaultdict(list)
    seen = set()
    for label, clause in candidates:
        loc = (label.x, label.y)
        key = (label.handle, loc, label.text)
        if key in seen:
            continue
        seen.add(key)
        region, sheet_kind, title, context_title = _sheet_at(label, sheet_kinds, headings, regions)
        kind, medium = classify(label.text, context_title)
        if label.role == "DRAIN_PIPE" and medium != "OTHER":
            medium = "MIXED" if medium == "REFRIGERANT" else "DRAIN"
        global_condition = bool(not region and _GLOBAL_SCOPE.search(compact(label.text)) and kind in ("REUSE", "DEMOLITION"))
        note = {"id": f"note-{len(notes)+1}", "handle": label.handle, "text": label.text, "point": _point(loc, scale),
                "layer": label.layer, "floor": region["floor"] if region else None, "sheet": title, "kind": kind,
                "medium": medium, "status": "CLASSIFIED", "terminal": None, "systemKey": None,
                "globalCondition": global_condition, "reason": None, "source": "CODE"}
        if kind == "UNRELATED" or medium in ("DRAIN", "OTHER"):
            note["status"] = "IGNORED"
            note["reason"] = "냉매 배관 접속에 반영하지 않는 문구입니다."
        elif kind == "UNKNOWN":
            note.update(status="HELD", reason="문구의 뜻을 확인해야 합니다.")
        elif kind in ("EXISTING_CONNECTION", "FUTURE_END") and not global_condition:
            note.update(status="HELD", reason="설치 평면의 냉매 배관 끝을 확인해야 합니다.")
            if not clause and (sheet_kind == "newPlan" or (sheet_kind is None and region and region["purpose"] == "FLOOR")):
                leader, ambiguous = _leader_for(label, leaders)
                if not ambiguous and (match := _terminal_match(label, note, leader, region, terminals, regions, scale, pipes, drain_paths)):
                    system, terminal = match
                    point = (terminal["x"], terminal["y"])
                    attachments[(system, point)].append((note, terminal))
                    if leader:
                        note["leaderHandle"] = leader.handle
        if kind == "UNKNOWN" and not global_condition:
            near = []
            for system, node in terminals + units:
                point = (node["x"], node["y"])
                if region and cad_floor_view.region_at(regions, point) == region:
                    near.append((math.dist(loc, point), system, node))
            near.sort(key=lambda row: row[0])
            note["nearby"] = [{"systemKey": system, "kind": node["kind"], "point": _point((node["x"], node["y"]), scale),
                               "handle": node["handle"]} for _, system, node in near[:6]]
        notes.append(note)
    confirmed = set()
    for (system, point), rows in attachments.items():
        if len({note["kind"] for note, _ in rows}) != 1:
            continue
        for note, terminal in rows:
            existing = note["kind"] == "EXISTING_CONNECTION"
            terminal["kind"] = "EXISTING_PIPE" if existing else "FUTURE_END"
            note.update(status="ATTACHED", medium="REFRIGERANT", terminal=_point(point, scale), systemKey=system,
                        terminalHandle=terminal["handle"], reason="기존 배관 구간 길이 확인 필요" if existing else "추후 공사를 위한 배관 끝")
        confirmed.add(tuple(_point(point, scale)))
    if confirmed:
        rejected = {row["candidate"] for s in systems for row in s["graph"].get("suggestions", ())
                    if any(math.dist(row[side], point) <= .01 for side in ("from", "to") for point in confirmed)}
        for system in systems:
            graph = system["graph"]
            if "suggestions" in graph:
                graph["suggestions"] = [row for row in graph["suggestions"] if row["candidate"] not in rejected]
    construction = {n["kind"] for n in notes if n["globalCondition"] and n["medium"] not in ("DRAIN", "OTHER")}
    for note in notes:
        if note["kind"] != "UNKNOWN" or note["status"] != "HELD" or not construction:
            continue
        condition = ("기존 배관 재사용" if construction == {"REUSE"} else "철거 후 설치" if construction == {"DEMOLITION"}
                     else "위치별 재사용 또는 철거")
        note["reason"] = f"공사 조건은 {condition}입니다. 해당 위치의 문구를 확인해야 합니다."
    return notes


def finalize(notes, systems, protected, scale):
    """실제 연결을 판독한 뒤 문구에서 짚은 끝이 남아 있는지 대조한다."""
    visible = [(s["key"], end) for s in systems for end in s["graph"].get("terminals", ())
               if end["kind"] in END_KINDS]
    for note in notes:
        if note["status"] != "ATTACHED":
            continue
        def matches(end):
            return end["handle"] == note["terminalHandle"] and math.dist(_point((end["x"], end["y"]), scale), note["terminal"]) <= .01
        if not any(matches(end) for end in protected):
            note.update(status="HELD", terminal=None, systemKey=None, reason="원문 위치의 실제 배관 연결을 확인해야 합니다.")
            continue
        keys = {key for key, end in visible if matches(end)}
        note["systemKey"] = next(iter(keys)) if len(keys) == 1 else None
