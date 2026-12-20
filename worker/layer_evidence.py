"""레이어 역할 판정에 쓰는 도면 내부 근거를 요약한다."""
from collections import Counter, defaultdict
import logging
import math
import re

from ezdxf.math import Vec2, is_point_in_polygon_2d

from . import cad, cad_geometry, cad_graph, cad_sheets, cad_system_marks, cad_text, sheet_evidence

log = logging.getLogger(__name__)

# 제조사 CAD의 구조를 알려 주는 확장 데이터 이름만 전달한다. 값과 핸들은 보내지 않는다.
_APPS = frozenset({
    "LATS_IDUEXDATA", "LATS_ODUTEMPERATURE", "LATS_MODELDATA", "LATS_NODELINK", "LATS_LINKER",
    "LATS_PIPEINDEX", "LATS_PARENT", "LATS_ANNOTATION", "LATS_RELATIONOBJECT", "LATS_PORTLINK",
    "LATS_RISEROBJ", "LATS_RISERPIPE", "LATS_RISERHOLE", "LATS_BOUNDARY", "LATS_BORDER",
    "LATS_LEGEND", "LATS_TABLE", "LATS_TABLE_NAME", "DVM",
})
_DVM_TYPES = frozenset({"INDOOR", "OUTDOOR", "BRANCH", "JOINT", "PIPE", "DRAIN", "REFNET", "HEADER"})
_DVM_FITTINGS = frozenset({"BRANCH", "JOINT", "REFNET", "HEADER"})
_DVM_MARKS = ("INDOOR_HANDLE", "OUTDOOR_HANDLE", "PIT_ID", "OWNER_ID", "OBJECT_ID", "MARK_HANDLE",
              "SCHK_PIPE_ID", "SCHK_SYSTEM_ID", "PIPE_ORDER", "SCHK_DRAIN_ID", "SCHK_DRAIN_DIR")
_DIAGRAM_APPS = ("LATS_RISEROBJ", "LATS_RISERPIPE")
_PLAN_APPS = ("LATS_IDUEXDATA", "LATS_ODUTEMPERATURE", "LATS_PIPEINDEX")
_NON_PLAN = re.compile(
    r"기존|철거|범례|기호표|일람표|리모컨|제어|계통도|결선도|보고서|"
    r"EXIST|DEMO|LEGEND|TABLE|SCHEDULE|REMOTE|CONTROL|REPORT|DIAGRAM|SCHEMATIC|_DIA$", re.I)
_PATH_TYPES = frozenset({"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE"})


def _non_plan(entity):
    if any(entity.has_xdata(app) for app in _DIAGRAM_APPS) or _NON_PLAN.search(entity.dxf.layer.strip()):
        return True
    if entity.dxftype() != "INSERT":
        return False
    if entity.has_xdata("LATS_LEGEND") or entity.has_xdata("LATS_TABLE"):
        return True
    return bool(_NON_PLAN.search(entity.dxf.name.strip()))


def _block_contexts(doc, excluded_entity=_non_plan):
    """공유 블록이 평면과 계통도 양쪽에 쓰일 때도 그 소속을 보존한다."""
    pending = [(name, excluded_entity(e)) for e in doc.modelspace() if (name := cad._block_name(e))]
    contexts = defaultdict(set)
    for name, excluded in pending:
        block = doc.blocks.get(name)
        if block is None or excluded in contexts[block.block_record_handle]:
            continue
        contexts[block.block_record_handle].add(excluded)
        pending.extend((inner, excluded or excluded_entity(e)) for e in block if (inner := cad._block_name(e)))
    return contexts


def control_detail_layers(doc, layers):
    """제어 블록에서만 사용하는 레이어를 찾는다. 다른 곳에 쓰이는 공유 정의는 제외한다."""
    possible = {row["name"]: sum(row["entityCounts"].values()) for row in layers
                if row["name"] != "0" and row.get("cadEvidence", {}).get("modelspaceCounts") == {}
                and any(row["entityCounts"].get(kind) for kind in _PATH_TYPES)}
    if not possible:
        return set()
    contexts = _block_contexts(doc, lambda e: e.dxftype() == "INSERT" and bool(
        sheet_evidence._CONTROL_TEXT.search(e.dxf.name + " " + e.dxf.layer)))
    counts = Counter(cad._clean(e.dxf.layer).casefold() for e in cad._block_entities(doc)
                     if contexts.get(e.dxf.owner) == {True})
    return {name for name, count in possible.items() if counts[name.casefold()] == count}


def auxiliary_reason(row):
    """층 경계 표기와 설치 받침 도형을 실제 설비 역할과 구분한다."""
    hints = row.get("cadEvidence", {})
    counts = row["entityCounts"]
    if (set(counts) <= {"TEXT", "MTEXT"} and counts == hints.get("modelspaceCounts")
            and hints.get("xdata", {}).get("LATS_BORDER") == sum(counts.values())):
        return "SURE", "제조사 도면에 기록된 층 경계 보조 표기입니다"
    if (row["textSamples"] and all(cad_geometry.equipment_support(text) or re.search(
            r"(?:실외기|OUTDOOR|ODU).*(?:패드|PAD)", text, re.I) for text in row["textSamples"])
            and any(counts.get(kind) for kind in _PATH_TYPES)
            and not any(hints.get(key) for key in ("blocks", "sheetUnits", "paths", "dvmTypes"))):
        return "UNSURE", "실외기 설치용 받침을 설명하는 도형입니다"
    return None


def auxiliary_area_layer(doc, row):
    """부대공사 평면에만 배치된 면적 문자와 범위 도형을 확인한다."""
    hints, counts = row.get("cadEvidence", {}), row["entityCounts"]
    paths = sum(counts.get(kind, 0) for kind in ("LWPOLYLINE", "POLYLINE"))
    texts = sum(counts.get(kind, 0) for kind in ("TEXT", "MTEXT"))
    if (not paths or not texts or paths + texts != sum(counts.values()) or counts != hints.get("modelspaceCounts")
            or hints.get("sheetPaths") != {"auxiliaryPlan": paths}
            or hints.get("sheetTexts") != {"auxiliaryPlan": texts}
            or any(hints.get(key) for key in ("paths", "blocks", "dvmTypes", "dvmFields", "xdata"))):
        return False
    try:
        values = [cad._clean(e.plain_text()) for e in doc.modelspace() if e.dxftype() in ("TEXT", "MTEXT")
                  and cad._clean(e.dxf.layer).casefold() == row["name"].casefold()]
    except Exception:
        log.warning("부대공사 면적 문자를 확인하지 못함", exc_info=True)
        return False
    area = r"(?:㎡|M²|M2)"
    number = r"\d+(?:\.\d+)?"
    return len(values) == texts and all(re.fullmatch(
        rf"(?:{area}\s*[:=]?\s*{number}|{number}\s*{area})", value, re.I) for value in values)


def equipment_text_layers(doc, layers, graph, candidates):
    """실제 장비 옆에서 반복되는 종류와 용량 문자 묶음을 확인한다."""
    possible = {}
    for row in layers:
        name, hints = row["name"], row.get("cadEvidence", {})
        c = candidates.get(name)
        kinds = cad_geometry.unit_kinds(name)
        if (c and c["role"] in ("UNKNOWN", "ANNOTATION") and c["status"] != "HELD"
                and "DEMOLITION" not in (c.get("disagreedRoles") or ()) and len(kinds) == 1 and not _NON_PLAN.search(name)
                and row["entityCounts"] == hints.get("modelspaceCounts")
                and set(row["entityCounts"]) <= {"TEXT", "MTEXT"}
                and set(hints.get("sheetTexts", {})) <= {"newPlan"}):
            possible[name] = next(iter(kinds))
    if not possible:
        return set()
    physical = set(map(tuple, graph.get("physicalUnitCandidates", ())))
    units = {(c["x"], c["y"], c["kind"]) for s in graph.get("systems", ()) for c in s["graph"].get("candidates", ())
             if (c.get("handle"), c["x"], c["y"], c["kind"]) in physical}
    if not units:
        return set()
    labels = defaultdict(list)
    names = {name.casefold(): name for name in possible}
    for label in cad_text.labels(doc, {}):
        if not label.group and label.height > 0 and label.layer.casefold() in names:
            labels[names[label.layer.casefold()]].append(label)
    result = set()
    for name, kind in possible.items():
        matches = []
        local = labels[name]
        capacities = [label for label in local if cad_system_marks._capacity("".join(label.text.upper().split())) is not None]
        for anchor in local:
            text = "".join(anchor.text.upper().split())
            if not (re.fullmatch(r"(?:EHP|EHPS|GHP)", text) or cad_system_marks._kind(text) == kind):
                continue
            h = anchor.height
            near = [label for label in capacities if abs(label.x-anchor.x) <= h
                    and .4*h < abs(label.y-anchor.y) <= 3*h and .8*h <= label.height <= 1.2*h]
            if len(near) != 1:
                continue
            mid = ((anchor.x+near[0].x)/2, (anchor.y+near[0].y)/2)
            nearby = sorted((math.dist(mid, unit[:2]), unit) for unit in units if math.dist(mid, unit[:2]) <= 6*h)
            if nearby and nearby[0][1][2] == kind and (len(nearby) == 1 or nearby[0][0] < nearby[1][0]):
                matches.append((near[0].handle, nearby[0][1]))
        usage = Counter(handle for handle, _ in matches)
        if len({unit for handle, unit in matches if usage[handle] == 1}) >= 2:
            result.add(name)
    return result


def equipment_tag_layers(doc, layers):
    """실제 장비 이름표와 그 이름표에 붙은 속성의 소속을 확인한다."""
    if not any(set(row.get("cadEvidence", {}).get("dvmFields", {})) & {"INDOOR_HANDLE", "OUTDOOR_HANDLE", "OBJECT_ID"}
               for row in layers):
        return set()
    diagram_only = {row["name"].casefold() for row in layers
                    if (hints := row.get("cadEvidence", {})).get("sheetInserts")
                    and not hints["sheetInserts"].get("newPlan")
                    and hints["sheetInserts"].get("diagram", 0) == row["entityCounts"].get("INSERT")}
    marker_inserts = []
    definitions = set()
    for entities in (doc.modelspace(), cad._block_entities(doc)):
        for e in entities:
            if (e.dxftype() != "INSERT" or not e.attribs or cad._clean(e.dxf.layer).casefold() in diagram_only
                    or _NON_PLAN.search(e.dxf.layer)):
                continue
            attrs = {a.dxf.tag.upper(): a.dxf.text.strip() for a in e.attribs}
            if (not attrs.get(cad_graph.MARK_MODEL) or not attrs.get(cad_graph.MARK_NO)
                    or cad_system_marks._capacity(attrs.get(cad_graph.MARK_CAP, "")) is None):
                continue
            definition = e.dxf.name.casefold()
            marker_inserts.append((definition, e))
            if e.has_xdata("DVM") and any(k in cad_graph._xdata(e) for k in ("INDOOR_HANDLE", "OUTDOOR_HANDLE", "OBJECT_ID")):
                definitions.add(definition)
    markers, attributes = Counter(), Counter()
    for definition, e in marker_inserts:
        if definition in definitions:
            markers[cad._clean(e.dxf.layer).casefold()] += 1
            attributes.update(cad._clean(a.dxf.layer).casefold() for a in e.attribs)
    result = set()
    for row in layers:
        name, counts = row["name"], row["entityCounts"]
        key = name.casefold()
        if name == "0" or _NON_PLAN.search(name):
            continue
        if ((counts.get("INSERT") and markers[key] == counts["INSERT"])
                or (counts.get("ATTRIB") and attributes[key] == counts["ATTRIB"]
                    and row.get("cadEvidence", {}).get("modelspaceCounts") == {})):
            result.add(name)
    return result


def mixed_title_schedule_layers(doc, layers):
    """표제란과 같은 레이어의 실제 장비일람표 행을 읽어 혼합 용도를 확인한다."""
    possible = {row["name"] for row in layers if (hints := row.get("cadEvidence", {})).get("titleKinds", {}).get("table")
                and hints.get("sheetTexts", {}).get("newPlan") and hints["sheetTexts"].get("table")}
    if not possible:
        return set()
    labels = defaultdict(list)
    for label in cad_text.labels(doc, {}):
        labels[label.layer.casefold()].append(label)
    return {name for name in possible if any(r.kind in ("INDOOR_UNIT", "OUTDOOR_UNIT") and r.quantity
                                             for r in cad_text.equipment_schedule(labels[name.casefold()]))}


def outside_unit_layers(layers):
    """기록된 배관 접속 장비가 층 범위 안에 있고 다른 장비가 모두 바깥에 있는 경우다."""
    if not any(row.get("cadEvidence", {}).get("blocks", {}).get("verifiedUnits")
               and row["cadEvidence"].get("anchors", {}).get("inside") for row in layers):
        return set()
    return {row["name"] for row in layers if (hints := row.get("cadEvidence", {})).get("blocks", {}).get("typedUnits")
            and (count := hints.get("modelspaceCounts", {}).get("INSERT"))
            and row["entityCounts"] == {"INSERT": count} and hints["blocks"]["typedUnits"] == count
            and hints.get("anchors") == {"outside": count} and not hints.get("sheetInserts", {}).get("newPlan")
            and not hints.get("references", {}).get("planObjects")}


def unrelated_demolition(row):
    """다른 설비의 철거 문구만 확인된 레이어는 공사 범위를 확인해야 한다."""
    hints = row.get("cadEvidence", {})
    texts = [text for text in row["textSamples"] if "철거" in text]
    return (bool(texts) and all(re.search(r"소화전|소화펌프|스프링클러|소방|위생|급수", text) for text in texts)
            and not hints.get("sheetPaths", {}).get("demolitionPlan") and not hints.get("paths") and not hints.get("blocks"))


def pipe_specification_layer(row):
    hints = row.get("cadEvidence", {})
    return (bool(row["textSamples"]) and all(cad_text._parse_diameter(text)[0] for text in row["textSamples"])
            and not hints.get("paths") and not hints.get("sheetPaths", {}).get("newPlan"))


def drain_path_role(row):
    """드레인 용어와 신설 평면에 직접 놓인 배관 선 또는 제조사 기록을 함께 확인한다."""
    hints = row.get("cadEvidence", {})
    recorded = hints.get("paths", {})
    if (recorded.get("dvmDrain") and not recorded.get("dvmRefrigerant") and not _mixed(row)
            and (not hints.get("sheetPaths") or hints["sheetPaths"].get("newPlan"))):
        return True
    paths, direct = hints.get("sheetPaths", {}), hints.get("modelspaceCounts", {})
    return (bool(re.search(r"드레인|배수|(?<![A-Z])DRAIN(?![A-Z])", row["name"].upper())) and paths.get("newPlan")
            and paths.get("diagram") and direct == row["entityCounts"] and set(direct) <= _PATH_TYPES
            and sum(paths.values()) == sum(direct.values()))


def _positive_id(value, base=16):
    try:
        number = int(str(value), base)
        return number if number > 0 else None
    except (TypeError, ValueError):
        return None


def _linked_entity(doc, handle):
    entity = doc.entitydb.get(str(handle).upper()) if _positive_id(handle) else None
    return entity if entity is not None and entity.is_alive else None


def _parent_kind(doc, entity):
    """부모를 따라 평면과 계통도 중 무엇의 표기인지 확인한다."""
    seen = set()
    while entity.has_xdata("LATS_PARENT"):
        handle = next((str(v).upper() for c, v in entity.get_xdata("LATS_PARENT") if c == 1005), None)
        if handle is None or handle in seen or len(seen) >= 8:
            break
        seen.add(handle)
        entity = doc.entitydb.get(handle)
        if entity is None:
            break
        if any(entity.has_xdata(app) for app in _DIAGRAM_APPS):
            return "diagramParents"
        if any(entity.has_xdata(app) for app in _PLAN_APPS):
            return "planParents"
    return None


def _typed_unit(entity, data):
    if entity.dxftype() != "INSERT" or entity.has_xdata("LATS_PARENT") or _non_plan(entity) or cad._excluded(entity.dxf.name):
        return False
    if any(k in data for k in ("PIT_ID", "INDOOR_HANDLE", "OUTDOOR_HANDLE")):
        return False
    if data.get("OBJECT_TYPE") in ("INDOOR", "OUTDOOR"):
        return True
    return bool(data.get("MODEL") and ("LATS_IDUEXDATA" in data or "LATS_ODUTEMPERATURE" in data))


def _typed_branch(entity, data):
    height = data.get(cad_graph.VERLOC_KEY)
    return (entity.dxftype() == "INSERT" and not _non_plan(entity) and not entity.has_xdata("LATS_PARENT")
            and not any(entity.has_xdata(app) for app in ("LATS_RISERHOLE", "LATS_IDUEXDATA", "LATS_ODUTEMPERATURE"))
            and bool(data.get("MODEL")) and height is not None and height[0] == 5)


def recorded_riser_hole_role(row):
    count = row["entityCounts"].get("INSERT", 0)
    return bool(count and row["entityCounts"] == {"INSERT": count} and row["name"] != "0"
                and row.get("cadEvidence", {}).get("xdata", {}).get("LATS_RISERHOLE") == count)


def mixed_sheet_text(row):
    hints = row.get("cadEvidence", {})
    kinds = hints.get("titleKinds", {})
    marks = kinds.get("indoorMark", 0) + kinds.get("outdoorMark", 0)
    titles = sum(n for k, n in kinds.items() if k not in ("scale", "indoorMark", "outdoorMark", "numericText", "otherText"))
    return bool(kinds.get("newPlan") and kinds.get("demolitionPlan") and marks > titles
                and not hints.get("references", {}).get("sheetBorders"))


def repeated_control_detail(row):
    hints = row.get("cadEvidence", {})
    counts = hints.get("modelspaceCounts", {})
    count = counts.get("INSERT", 0)
    repeat = hints.get("repeatContexts", {})
    return bool(count and counts == {"INSERT": count} and hints.get("sheetInserts") == {"newPlan": count}
                and repeat.get("samePlacement") == count and repeat.get("multipleControlTexts") == count
                and not hints.get("blocks", {}).get("typedUnits")
                and not row["textSamples"])


def plan_equipment_hint(row):
    """신설 도곽에서 실내외기 종류가 함께 확인되는 삽입 레이어의 주된 용도다."""
    hints = row.get("cadEvidence", {})
    counts, kinds = hints.get("modelspaceCounts", {}), hints.get("sheetUnits", {})
    count = counts.get("INSERT", 0)
    placed = hints.get("sheetInserts", {}).get("newPlan", 0)
    known = kinds.get("indoor", 0) + kinds.get("outdoor", 0)
    return bool(count and row["name"] != "0" and not cad._excluded(row["name"]) and not _NON_PLAN.search(row["name"])
                and not row["textSamples"] and not hints.get("references", {}).get("sheetBorders")
                and counts == {"INSERT": count} and kinds.get("indoor") and kinds.get("outdoor")
                and 0 < known <= placed and known > placed - known and not repeated_control_detail(row))


def connected_fitting_hint(row):
    hints = row.get("cadEvidence", {})
    blocks = hints.get("blocks", {})
    count = row["entityCounts"].get("INSERT", 0)
    if (not count or row["name"] == "0" or _NON_PLAN.search(row["name"]) or row["textSamples"]
            or blocks.get("typedUnits") or hints.get("tables") or hints.get("references", {}).get("diagramContext")
            or hints.get("xdata", {}).get("LATS_RISERHOLE")):
        return False
    if row["entityCounts"] == hints.get("modelspaceCounts") == {"INSERT": count}:
        if count == blocks.get("connectedFittings") and blocks.get("typedConnectedBranches", 0) * 2 > count:
            return True
    return (set(row["entityCounts"]) <= _PATH_TYPES | {"INSERT"}
            and bool(hints.get("dvmTypes")) and set(hints["dvmTypes"]) <= _DVM_FITTINGS
            and blocks.get("dvmFittingSymbols") == count
            and blocks.get("matchedDvmFittings", 0) * 2 > sum(row["entityCounts"].values()))


def _unit_definitions(doc, units):
    """실제 장비 INSERT 내부에 포함된 형상 블록 정의까지 확인한다."""
    names = [e.dxf.name for e in units]
    seen = set()
    for name in names:
        block = doc.blocks.get(name)
        if block is None or block.block_record_handle in seen:
            continue
        seen.add(block.block_record_handle)
        names.extend(e.dxf.name for e in block if e.dxftype() == "INSERT")
    return seen


def _mixed(row):
    hints = row.get("cadEvidence", {})
    return (any(cad._excluded(t) or _NON_PLAN.search(t) for t in (row["name"], *row["textSamples"]))
            or hints.get("references", {}).get("diagramParents")
            or hints.get("references", {}).get("diagramContext")
            or hints.get("references", {}).get("nonPlanInserts")
            or any(hints.get("xdata", {}).get(app) for app in _DIAGRAM_APPS)
            or hints.get("tables"))


def typed_unit_role(row):
    """장비 형상 내부의 삽입은 제외하고 실제 장비 종류가 기록된 레이어만 판정한다."""
    hints = row.get("cadEvidence", {})
    blocks = hints.get("blocks", {})
    if not blocks.get("typedUnits") or _mixed(row):
        return False
    kind = cad_geometry.unit_kinds(row["name"])
    if kind and any(blocks.get("typed" + opposite.title()) for opposite in {"INDOOR", "OUTDOOR"} - kind):
        return False
    if hints.get("anchors", {}).get("outside") and not hints["anchors"].get("inside") and not any(
            hints.get("xdata", {}).get(app) for app in ("LATS_IDUEXDATA", "LATS_ODUTEMPERATURE")):
        return False
    if not blocks.get("otherOuterInserts") and not blocks.get("otherOuterGeometry"):
        return True
    # 제조사 장비 레이어의 이름과 원본 장비 종류 및 식별값이 모두 일치하면 주변 형상과 구분할 수 있다.
    opposite = {"INDOOR": "outdoor", "OUTDOOR": "indoor"}
    return (len(kind) == 1 and set(hints.get("dvmTypes", {})) == kind
            and blocks.get("identifiedDvmUnits") == blocks.get("typedUnits")
            and blocks.get("matchedDvmMarks", 0) > 0
            and not blocks.get(opposite[next(iter(kind))]))


def verified_unit_role(row):
    blocks = row.get("cadEvidence", {}).get("blocks", {})
    return typed_unit_role(row) and (blocks.get("verifiedUnits") == blocks.get("typedUnits") or (
        blocks.get("identifiedDvmUnits") == blocks.get("typedUnits") and blocks.get("matchedDvmMarks", 0) > 0))


def _refrigerant_handles(entity):
    if not entity.has_xdata("LATS_NODELINK") or not cad_graph._pipe_index(entity) or any(
            entity.has_xdata(app) for app in _DIAGRAM_APPS):
        return ()
    handles = [str(v).upper() for c, v in entity.get_xdata("LATS_NODELINK") if c == 1005]
    if len(handles) != 2 or len(set(handles)) != 2 or not all(_positive_id(h) for h in handles):
        return ()
    return handles


def _linked_refrigerant(doc, entity, contexts):
    # 일부 입상 구멍 핸들이 빠져도 관경과 한쪽 실제 접속 기록으로 배관 종류를 확인할 수 있다.
    if entity.dxftype() not in _PATH_TYPES or _non_plan(entity) or True in contexts.get(entity.dxf.owner, ()):
        return ()
    handles = _refrigerant_handles(entity)
    return tuple(h for h in handles if (target := _linked_entity(doc, h)) is not None
                 and not _non_plan(target) and True not in contexts.get(target.dxf.owner, ())
                 and target.dxftype() == "INSERT" and (
                     any(target.has_xdata(app) for app in ("LATS_MODELDATA", "LATS_PORTLINK", "LATS_RISERHOLE"))
                     or _typed_unit(target, cad_graph._xdata(target))))


def _fitting_links(doc, entity, data, contexts):
    if (_non_plan(entity) or not data.get("MODEL") or not data.get(cad_graph.VERLOC_KEY)
            or _typed_unit(entity, data)
            or any(entity.has_xdata(app) for app in ("LATS_PARENT", "LATS_RISERHOLE", "LATS_IDUEXDATA", "LATS_ODUTEMPERATURE"))
            or not entity.has_xdata("LATS_PORTLINK")):
        return 0
    return len({target.dxf.handle.upper() for c, v in entity.get_xdata("LATS_PORTLINK")
                if c == 1005 and (target := _linked_entity(doc, v)) is not None
                and target.dxf.owner == entity.dxf.owner
                and entity.dxf.handle.upper() in _linked_refrigerant(doc, target, contexts)})


def verified_refrigerant_role(row):
    hints = row.get("cadEvidence", {})
    counts = hints.get("modelspaceCounts", {})
    paths = sum(v for k, v in counts.items() if k in _PATH_TYPES)
    path_hints = hints.get("paths", {})
    return bool(paths and paths == path_hints.get("typedRefrigerant") and path_hints.get("linkedRefrigerant")
                and row["name"] != "0" and row["entityCounts"] == counts
                and set(counts) <= _PATH_TYPES and not _mixed(row))


def recorded_dvm_pipe_role(row):
    """DVM의 냉매 시스템 및 배관 식별 데이터와 배관 선 전용 레이어를 함께 확인한다."""
    hints = row.get("cadEvidence", {})
    paths = hints.get("paths", {})
    return bool(paths.get("dvmRefrigerant") and not paths.get("dvmDrain")
                and set(row["entityCounts"]) <= _PATH_TYPES and not _mixed(row)
                and re.search(r"(?<![A-Z0-9])DVM[_ -]?PIPE(?![A-Z0-9])", row["name"], re.I))


def _table_kind(doc, entity):
    if entity.dxftype() == "INSERT":
        name = entity.dxf.name.upper()
        if entity.has_xdata("LATS_LEGEND") and "INDEX" in name:
            return "legendBlocks"
        return None
    if entity.dxftype() != "ACAD_TABLE":
        return None
    # 표의 제목과 열 머리글을 확인한다. 장비명이나 셀 원문은 보내지 않는다.
    try:
        block = doc.blocks.get(entity.get_block_name())
    except (AttributeError, ValueError, TypeError):
        return "otherTables"
    cells = {"".join(e.plain_text().split()).upper() for e in block or () if e.dxftype() in ("TEXT", "MTEXT")}
    text = " ".join(cells)
    if "제어솔루션" in text or ("통신선" in text and "제어기" in text):
        return "controlTables"
    if ("모델" in text or "MODEL" in text) and ("수량" in text or "QTY" in text):
        return "equipmentTables" if "장비" in text or "실내기" in text or "실외기" in text else "quantityTables"
    if "길이" in text or "수량" in text or "QTY" in text:
        return "quantityTables"
    if ("관경" in text or "배관경" in text) and ("기호" in text or "INDEX" in text):
        return "legendTables"
    return "otherTables"


def _plan_regions(doc, selection=None):
    """명시된 층 경계 또는 기존 평면도 선별이 성공한 경우에만 위치 단서를 쓴다."""
    polygons = []
    for e in doc.modelspace():
        if not e.has_xdata("LATS_BOUNDARY"):
            continue
        ints = [v for code, v in e.get_xdata("LATS_BOUNDARY") if code == 1070]
        if ints[:1] != [1]:
            continue
        if len(ints) != 2 or ints[1] <= 0 or e.dxftype() != "LWPOLYLINE" or not e.closed or e.has_arc or len(e) < 3:
            return None
        points = [Vec2(v) for v in e.vertices_in_wcs()]
        if not all(math.isfinite(p.x) and math.isfinite(p.y) for p in points):
            return None
        polygons.append(points)
    if polygons:
        return lambda p: any(is_point_in_polygon_2d(Vec2(p), polygon) >= 0 for polygon in polygons)
    if selection:
        frames, _, _ = selection
        return lambda p: cad_sheets.contains(frames, p.x, p.y)
    return None


def enrich_layers(doc, layers):
    """모형 공간과 사용된 블록 정의를 따로 보고 L1에서만 쓸 단서를 더한다."""
    modelspace = defaultdict(Counter)
    evidence = defaultdict(lambda: defaultdict(Counter))
    geometry_owners = defaultdict(Counter)
    typed_units, other_inserts = [], []
    unit_data = []
    linked_units = set()
    dvm_marks = Counter()
    dvm_pipe_groups, dvm_fitting_defs = set(), set()
    dvm_fittings = []
    contexts = _block_contexts(doc)
    scale = cad_graph.INSUNITS_M.get(doc.header.get("$INSUNITS"), 0.001) * 1000
    try:
        selection = cad_sheets.classify_sheets(doc, None, scale)
    except (ValueError, TypeError, AttributeError):
        selection = ()
    in_plan = _plan_regions(doc, selection)
    titles, title_examples, equipment_headers = sheet_evidence.title_samples(doc)
    sheet_context = sheet_evidence.summarize(doc, selection, scale)
    space = doc.modelspace()
    for entities, direct in ((space, True), (cad._block_entities(doc), False)):
        for e in entities:
            layer = cad._clean(e.dxf.layer).casefold() or "0"
            kind = e.dxftype()
            hints = evidence[layer]
            if direct:
                modelspace[layer][kind] += 1
            if kind in _PATH_TYPES or kind in ("CIRCLE", "MLINE", "ELLIPSE", "HATCH", "SOLID", "POINT"):
                geometry_owners[layer][e.dxf.owner] += 1
            if e.xdata:
                hints["xdata"].update(_APPS.intersection(e.xdata.data))
                if kind == "INSERT" and e.has_xdata("LATS_RISEROBJ"):
                    hints["references"]["diagramInserts"] += 1
                if not any(e.has_xdata(app) for app in _DIAGRAM_APPS) and any(e.has_xdata(app) for app in _PLAN_APPS):
                    hints["references"]["planObjects"] += 1
                if e.has_xdata("DVM"):
                    data = cad_graph._xdata(e)
                    obj = str(data.get("OBJECT_TYPE", "")).upper()
                    if obj in _DVM_TYPES:
                        hints["dvmTypes"][obj] += 1
                    hints["dvmFields"].update(k for k in _DVM_MARKS if k in data)
                    if kind in _PATH_TYPES and True not in contexts.get(e.dxf.owner, ()):
                        if _positive_id(data.get("SCHK_PIPE_ID")) and _positive_id(data.get("SCHK_SYSTEM_ID"), 10):
                            hints["paths"]["dvmRefrigerant"] += 1
                            if not _non_plan(e):
                                dvm_pipe_groups.add((e.dxf.owner, _positive_id(data["SCHK_SYSTEM_ID"], 10)))
                        if _positive_id(data.get("SCHK_DRAIN_ID")) and data.get("SCHK_DRAIN_DIR"):
                            hints["paths"]["dvmDrain"] += 1
                    if kind == "INSERT" and True not in contexts.get(e.dxf.owner, ()) and not _non_plan(e):
                        definition = (layer, e.dxf.name.casefold())
                        if obj in _DVM_FITTINGS:
                            dvm_fitting_defs.add(definition)
                        if (not obj or obj in _DVM_FITTINGS) and (system := _positive_id(data.get("SCHK_SYSTEM_ID"), 10)):
                            dvm_fittings.append((definition, (e.dxf.owner, system)))
                        for key in ("INDOOR_HANDLE", "OUTDOOR_HANDLE"):
                            if mark := _positive_id(data.get(key)):
                                dvm_marks[(e.dxf.owner, key, mark)] += 1
                if e.has_xdata("LATS_PARENT"):
                    if parent_kind := _parent_kind(doc, e):
                        hints["references"][parent_kind] += 1
                        if kind == "INSERT" and parent_kind == "diagramParents":
                            hints["references"]["diagramParentInserts"] += 1
                    if (kind in ("INSERT", "TEXT", "MTEXT") and not _non_plan(e)
                            and True not in contexts.get(e.dxf.owner, ())):
                        parent = next((_linked_entity(doc, v) for c, v in e.get_xdata("LATS_PARENT") if c == 1005), None)
                        if (parent is not None and True not in contexts.get(parent.dxf.owner, ())
                                and _typed_branch(parent, cad_graph._xdata(parent))):
                            hints["references"]["branchParents"] += 1
            if kind == "INSERT":
                data = cad_graph._xdata(e) if e.xdata else {}
                if direct and (links := _fitting_links(doc, e, data, contexts)):
                    hints["blocks"]["connectedFittings"] += 1
                    if links >= 2 and _typed_branch(e, data):
                        hints["blocks"]["typedConnectedBranches"] += 1
                if _typed_branch(e, data) and True not in contexts.get(e.dxf.owner, ()):
                    hints["blocks"]["typedBranches"] += 1
                if _non_plan(e) or cad._excluded(e.dxf.name):
                    hints["references"]["nonPlanInserts"] += 1
                if _typed_unit(e, data):
                    if True in contexts.get(e.dxf.owner, ()):
                        hints["references"]["diagramContext"] += 1
                    else:
                        typed_units.append(e)
                        unit_data.append((layer, e, data))
                        hints["blocks"]["typedUnits"] += 1
                        unit_kind = data.get("OBJECT_TYPE") or ("INDOOR" if "LATS_IDUEXDATA" in data else "OUTDOOR")
                        hints["blocks"]["typed" + unit_kind.title()] += 1
                else:
                    other_inserts.append((layer, e))
                if not cad._excluded(e.dxf.name):
                    for unit in cad_geometry.unit_kinds(e.dxf.name):
                        hints["blocks"][unit.lower()] += 1
                    if cad_geometry.indoor_form(e.dxf.name):
                        hints["blocks"]["indoorForm"] += 1
            if direct and kind in _PATH_TYPES and _refrigerant_handles(e):
                hints["paths"]["typedRefrigerant"] += 1
                if links := _linked_refrigerant(doc, e, contexts):
                    hints["paths"]["linkedRefrigerant"] += 1
                    linked_units.update(links)
            if table := _table_kind(doc, e):
                hints["tables"][table] += 1
            if direct and in_plan and kind in ("INSERT", "TEXT", "MTEXT"):
                # 삽입점의 위치 단서다. 실제 블록의 외곽이나 공사 범위를 확정하는 값이 아니다.
                p = e.dxf.insert
                if math.isfinite(p.x) and math.isfinite(p.y):
                    hints["anchors"]["inside" if in_plan(p) else "outside"] += 1
    dvm_defs_per_layer = Counter(layer for layer, _ in dvm_fitting_defs)
    for definition, group in dvm_fittings:
        if definition in dvm_fitting_defs and dvm_defs_per_layer[definition[0]] == 1 and group in dvm_pipe_groups:
            evidence[definition[0]]["blocks"]["matchedDvmFittings"] += 1
    definitions = _unit_definitions(doc, typed_units)
    dvm_ids = Counter((layer, e.dxf.owner, _positive_id(data.get("OBJECT_ID"), 10)) for layer, e, data in unit_data)
    marker_owners = Counter((e.dxf.owner, data["OBJECT_TYPE"] + "_HANDLE", m)
                            for _, e, data in unit_data if data.get("OBJECT_TYPE") in ("INDOOR", "OUTDOOR")
                            and (marker := _positive_id(data.get("MARK_HANDLE"))) for m in (marker, marker - 1))
    for layer, entity, data in unit_data:
        if data.get("OBJECT_TYPE") in ("INDOOR", "OUTDOOR"):
            object_id, marker = _positive_id(data.get("OBJECT_ID"), 10), _positive_id(data.get("MARK_HANDLE"))
            if object_id and marker and dvm_ids[layer, entity.dxf.owner, object_id] == 1:
                key = data["OBJECT_TYPE"] + "_HANDLE"
                matching = [m for m in (marker, marker - 1) if dvm_marks[(entity.dxf.owner, key, m)]]
                if any(marker_owners[(entity.dxf.owner, key, m)] != 1 for m in matching):
                    continue
                evidence[layer]["blocks"]["identifiedDvmUnits"] += 1
                # DVM의 기존 장비 태그 연결과 같은 식별값 차이를 확인한다.
                if sum(dvm_marks[(entity.dxf.owner, key, m)] for m in (marker, marker - 1)) == 1:
                    evidence[layer]["blocks"]["matchedDvmMarks"] += 1
        elif entity.dxf.handle.upper() in linked_units or (entity.has_xdata("LATS_PORTLINK") and any(
                (target := _linked_entity(doc, v)) is not None and target.dxftype() in _PATH_TYPES
                and entity.dxf.handle.upper() in _linked_refrigerant(doc, target, contexts)
                for c, v in entity.get_xdata("LATS_PORTLINK") if c == 1005)):
            evidence[layer]["blocks"]["verifiedUnits"] += 1
    for layer, entity in other_inserts:
        if ((layer, entity.dxf.name.casefold()) in dvm_fitting_defs and not _non_plan(entity)
                and True not in contexts.get(entity.dxf.owner, ())):
            evidence[layer]["blocks"]["dvmFittingSymbols"] += 1
        if evidence[layer]["blocks"].get("typedUnits") and entity.dxf.owner not in definitions:
            evidence[layer]["blocks"]["otherOuterInserts"] += 1
    for layer, owners in geometry_owners.items():
        if evidence[layer]["blocks"].get("typedUnits"):
            count = sum(n for owner, n in owners.items() if owner not in definitions)
            if count:
                evidence[layer]["blocks"]["otherOuterGeometry"] = count
    out = []
    for row in layers:
        if not any(row["entityCounts"].values()):
            out.append(row)
            continue
        name = row["name"].casefold()
        hints = {k: dict(v) for k, v in evidence[name].items() if v}
        hints["modelspaceCounts"] = dict(modelspace[name])
        context = sheet_context.get(name, {})
        for key, counts in context.items():
            hints[key] = {**hints.get(key, {}), **counts}
        result = {**row, "cadEvidence": hints, "_original": row.get("_original", row)}
        if name in titles:
            hints["titleKinds"] = dict(titles[name])
            result["_contextSamples"] = list(dict.fromkeys(title_examples[name] + row["textSamples"]))[:cad.TEXT_SAMPLE_LIMIT]
        if name in equipment_headers:
            hints["equipmentHeaderKinds"] = sorted(equipment_headers[name])
            result["_contextSamples"] = list(dict.fromkeys(
                list(equipment_headers[name].values()) + result.get("_contextSamples", row["textSamples"])))[:cad.TEXT_SAMPLE_LIMIT]
        out.append(result)
    return out
