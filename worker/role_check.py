"""역할 한 개를 바꿔 실제로 연결되는 계통을 확인한다."""
import logging
import math
import re
from collections import Counter

from ezdxf.math import Matrix44

from . import cad_geometry, cad_graph, cad_plan_links, cad_sheets, cad_terminals, layer_evidence
from .roles.contract import normalize_text
from .roles.l1_layer.checks import LINE_TYPES
from .roles.l1_layer.module import diagram_copies

log = logging.getLogger(__name__)
_BRANCH = re.compile("분지관|분기관|BRANCH|REFNET|JOINT", re.I)
_EXCLUDED = re.compile("기존|철거|주석|상세|범례|기호|일람표|EXIST|DRAIN|ANNO|DEMO|LEGEND|TEXT|MARK|TABLE|SCHEDULE")
_OTHER_GAS = re.compile(
    r"(?:(?:도시|의료용?|연료용?|천연|액화석유|공업용?|산업용?)"
    r"|(?<![A-Z])(?:CITY|MED(?:ICAL)?|FUEL|NATURAL|TOWN))[\s._-]*(?:가스(?!켓)|GAS(?:PIPE|LINE)?(?![A-Z]))"
    r"|(?<![A-Z])(?:LNG|LPG)(?:PIPE|LINE)?(?![A-Z])"
)
_GAS = re.compile(r"가스(?!켓)|(?<![A-Z])GAS(?:PIPE|LINE)?(?![A-Z])")
_REFRIGERANT = re.compile(r"냉매|(?<![A-Z])(?:REFRIGERANT|RG|RL|RHG|RLRG|RGRL|R-?(?:22|32|410A|407C|134A))(?![A-Z0-9])")


def gas_pipe_warning(layer):
    """가스관에 다른 용도가 명시돼 있으면 냉매 기호가 함께 있어도 추천을 보류한다."""
    # 장비 용량을 예시에 넣을 때 빠진 글자에도 배관 용도가 적혀 있을 수 있다.
    original = layer.get("_original", {}).get("textSamples", [])
    labels = [normalize_text(text).upper() for text in (layer["name"], *layer.get("textSamples", []), *original)]
    if any(_OTHER_GAS.search(text) for text in labels):
        return "다른 용도의 가스 배관 표기가 있어 냉매배관 추천에서 제외했습니다. 도면에서 용도를 확인하세요."
    if any(_GAS.search(text) for text in labels) and not any(_REFRIGERANT.search(text) for text in labels):
        return "가스 배관 표기만으로는 냉매배관인지 알 수 없습니다. 도면의 범례와 장비 연결을 확인하세요."
    return None


def _curved_form(points):
    """배치 방향과 축척이 달라도 같은 열린 곡선 형상을 알아본다."""
    if len(points) < 3 or points[0][:2] == points[-1][:2] or not any(p[2] for p in points[:-1]):
        return None
    vectors = [(b[0]-a[0], b[1]-a[1]) for a, b in zip(points, points[1:])]
    lengths = [math.hypot(*v) for v in vectors]
    if not all(lengths):
        return None
    bulges = [p[2] for p in points[:-1]]

    def form(vectors, lengths, bulges):
        scale, sign = sum(lengths), math.copysign(1, next(b for b in bulges if b))
        turns = [(round((a[0]*b[0]+a[1]*b[1])/(u*v), 6), round(sign*(a[0]*b[1]-a[1]*b[0])/(u*v), 6))
                 for a,b,u,v in zip(vectors, vectors[1:], lengths, lengths[1:])]
        return tuple(round(n/scale, 6) for n in lengths), tuple(round(sign*b, 6) for b in bulges), tuple(turns)

    return min(form(vectors, lengths, bulges), form([(-x,-y) for x,y in reversed(vectors)], lengths[::-1], [-b for b in reversed(bulges)]))


def pipe_diagram_context(doc, row, graph):
    """같은 곡선이 신설 평면과 소속을 확인한 계통도에 반복되는지 확인한다."""
    hints = row.get("cadEvidence", {})
    paths, direct = hints.get("sheetPaths", {}), hints.get("modelspaceCounts", {})
    if (not graph.get("planFrames") or not paths.get("newPlan") or not paths.get("diagram") or set(paths) - {"newPlan", "diagram", "auxiliaryPlan"}
            or direct != row["entityCounts"] or not set(direct).issubset(LINE_TYPES) or sum(direct.values()) != sum(paths.values())
            or not _REFRIGERANT.search(row["name"].upper()) or gas_pipe_warning(row)):
        return None
    marks = set()
    for system in graph["systems"]:
        part = system["graph"]
        names = set(part.get("systemNames", ())) & {m["name"] for m in part.get("unitMemberships", ())}
        marks.update((m["x"], m["y"]) for m in part.get("diagramMembers", ()) if m["name"] in names
                     and all(type(m.get(k)) in (int, float) for k in ("x", "y")))
    selection = cad_sheets.select_plans(doc, None, graph["mmPerUnit"], True) if marks else None
    if not selection:
        return None
    diagrams = [box for box, kind in selection[2].items() if kind == "diagram" and any(cad_sheets.contains((box,), *p) for p in marks)]
    plan_forms, diagram_forms = Counter(), Counter()
    for entity in doc.modelspace():
        if entity.dxftype() not in LINE_TYPES or cad_geometry.display_name(entity.dxf.layer).casefold() != row["name"].casefold():
            continue
        points, bad = cad_geometry.polyline_points(entity, Matrix44())
        if bad or (form := _curved_form(points)) is None:
            continue
        box = cad_geometry.box(points)
        if cad_sheets.contains_box(graph.get("planFrames", ()), box):
            plan_forms[form] += 1
        elif cad_sheets.contains_box(diagrams, box):
            diagram_forms[form] += 1
    shared = plan_forms.keys() & diagram_forms.keys()
    plan_count, diagram_count = sum(plan_forms[k] for k in shared), sum(diagram_forms[k] for k in shared)
    if plan_count == paths["newPlan"] and min(plan_count, diagram_count) >= 2:
        return (f"신설 평면의 선 {plan_count}개와 이름표 소속이 확인된 계통도의 선 {diagram_count}개가 같은 곡선 형상입니다. "
                "직접 배관 접속 위치는 확인해 주세요")
    return None


def eligible(inp):
    hints = inp.get("topologyHints") or {}
    # 지정한 연결 상대의 원본 식별자를 비교할 수 없으므로 수동 지정이 있으면 보류한다.
    return (inp.get("pipingMode") == "NEW_ROUTE" and inp.get("layerRoles") is not None
            and not hints.get("units") and not hints.get("links"))


def selected_roles(layers, candidates, include_held=False):
    """첫 분석 API가 화면에 보내는 기본 역할과 같게 보류 후보를 해당 없음으로 읽는다."""
    return {**{row["name"]: "UNKNOWN" for row in layers},
            **{name: c["role"] if include_held or c["status"] != "HELD" else "UNKNOWN" for name, c in candidates.items()}}


def _clues(doc, frames):
    units, branches, capacity = set(), set(), set()
    identity = Matrix44()
    for entity in doc.modelspace():
        kind = entity.dxftype()
        key = entity.dxf.layer.casefold()
        if kind == "INSERT":
            if (entity.has_xdata("LATS_IDUEXDATA") or entity.has_xdata("LATS_ODUTEMPERATURE")
                    or (entity.has_xdata("DVM") and cad_geometry.unit_kinds(str(cad_graph._xdata(entity).get("OBJECT_TYPE", ""))))):
                units.add(key)
            if _BRANCH.search(entity.dxf.name):
                branches.add(key)
            if frames and cad_plan_links._CAPACITY.search(entity.dxf.name):
                at = entity.dxf.insert
                if cad_sheets.contains(frames, at.x, at.y):
                    capacity.add(key)
        elif key not in branches and kind in ("POLYLINE", "LWPOLYLINE") and entity.is_closed:
            points, bad = cad_geometry.polyline_points(entity, identity)
            if not bad and not any(p[2] for p in points) and cad_terminals._mouths(points):
                branches.add(key)
    return units, branches, capacity


def _choices(doc, layers, roles, frames=()):
    current = cad_graph.role_map(doc, roles)
    copies = diagram_copies(layers)
    units, branches, capacity = _clues(doc, frames)
    for row in layers:
        name, counts = row["name"], row["entityCounts"]
        old = current.get(name.casefold(), "UNKNOWN")
        if old not in ("UNKNOWN", "UNIT_LABEL", "BRANCH_FITTING", "REFRIGERANT_PIPE"):
            continue
        label = name.upper()
        if name in copies or _EXCLUDED.search(label):
            continue
        strong = counts.get("INSERT") and (row.get("equipmentHints") or name.casefold() in units)
        if name.casefold() in branches:
            if strong:
                if old in ("UNKNOWN", "REFRIGERANT_PIPE"):
                    yield 0, name, old, "UNIT_LABEL"
                    yield 0, name, old, "BRANCH_FITTING"
                continue
            rank, role = 0, "BRANCH_FITTING"
        elif counts.get("INSERT") and (strong or cad_geometry.unit_kinds(label)):
            rank, role = (0 if strong else 1), "UNIT_LABEL"
        elif counts.get("INSERT") and name.casefold() in capacity:
            rank, role = 2, "UNIT_LABEL"
        elif (counts.get("INSERT") or counts.get("LWPOLYLINE") or counts.get("POLYLINE")) and _BRANCH.search(label):
            rank, role = 1, "BRANCH_FITTING"
        elif any(counts.get(k) for k in LINE_TYPES) and re.search(
                r"냉매|REFRIGERANT|DVM[_ -]?PIPE|(?<![A-Z])(?:RLRG|RGRL)(?![A-Z])", label):
            rank, role = (2 if label in ("RGRL", "RLRG") else 1), "REFRIGERANT_PIPE"
        else:
            continue
        if role == "REFRIGERANT_PIPE" and gas_pipe_warning(row):
            continue
        if role != old:
            yield rank, name, old, role


def _complete(result):
    return [s["graph"] for s in result["systems"] if s["graph"].get("root")]


def _indoor(trees):
    return sum(n["kind"] == "INDOOR" for tree in trees for n in tree["nodes"])


def _added_trees(graph, trial):
    if graph.get("planFrames") != trial.get("planFrames"):
        return None
    before, after = _complete(graph), _complete(trial)
    if len(after) < len(before):
        return None
    added = after.copy()
    for tree in before:
        same = next((other for other in added if all(
            other[k] == tree[k] for k in ("nodes", "segments", "pipes"))), None)
        if same is None:
            return None
        added.remove(same)
    return added


def _tree_has_role(tree, layer, role, *, capacity_only=False):
    kinds = {"UNIT_LABEL": ("INDOOR", "OUTDOOR"), "BRANCH_FITTING": ("BRANCH",)}
    if capacity_only:
        # 용량만 있는 블록은 평면도 판독에서 외곽 접속과 합류를 통과한 실외기만 인정한다.
        kinds["UNIT_LABEL"] = ("OUTDOOR",)
    return any((item.get("layer") or "").casefold() == layer.casefold()
               for item in (tree["nodes"] if role in kinds else tree["pipes"])
               if role not in kinds or item["kind"] in kinds[role])


def _compare(graph, trial, layer, old, role, *, capacity_only=False):
    added = _added_trees(graph, trial) or []
    if not any(_tree_has_role(tree, layer, role, capacity_only=capacity_only) for tree in added):
        return None
    before, after = _complete(graph), _complete(trial)
    count, total = _indoor(before), _indoor(after)
    if total > count:
        return dict(layer=layer, fromRole=old, role=role, beforeTrees=len(before), afterTrees=len(after),
                    beforeIndoor=count, afterIndoor=total)
    return None


def _named_role_units(graph, layer, role):
    diagram_names = {mark["name"] for s in graph["systems"] for mark in s["graph"].get("diagramMembers", ())}
    found = set()
    for system in graph["systems"]:
        part = system["graph"]
        members = {m["handle"] for m in part.get("unitMemberships", ()) if m["name"] in diagram_names}
        if role == "REFRIGERANT_PIPE" and not any((p.get("layer") or "").casefold() == layer.casefold() for p in part.get("pipes", ())):
            continue
        for unit in part.get("candidates", ()):
            if (unit["handle"] in members and unit["kind"] in ("INDOOR", "OUTDOOR")
                    and (role == "REFRIGERANT_PIPE" or (unit.get("layer") or "").casefold() == layer.casefold())):
                found.add(unit["handle"])
    return found


def recover_candidates(doc, layers, inp, graph, candidates):
    """여러 역할이 함께 비어 있어도 신설 평면과 이름표 소속을 대조한 후보만 복구한다."""
    if inp.get("pipingMode") not in ("NEW_ROUTE", "REPLACE_AFTER_DEMO") or not graph.get("planFrames"):
        return None
    roles = selected_roles(layers, candidates)
    evidence = {row["name"]: row.get("cadEvidence", {}) for row in layers}
    choices = {}
    for _, name, old, role in _choices(doc, layers, roles, graph["planFrames"]):
        hints = evidence[name]
        placed = hints.get("sheetPaths", {}).get("newPlan") if role == "REFRIGERANT_PIPE" else hints.get("sheetInserts", {}).get("newPlan")
        if role == "BRANCH_FITTING":
            placed = placed or hints.get("sheetPaths", {}).get("newPlan")
        if (old == "UNKNOWN" and name in candidates and candidates[name]["status"] != "HELD"
                and placed):
            choices.setdefault(name, set()).add(role)
    changes = {name: next(iter(options)) for name, options in choices.items() if len(options) == 1}
    return _recovery_trial(doc, inp, graph, roles, changes)


def recover_partial_candidates(doc, layers, inp, graph, candidates):
    """완성되지 않은 계통에서도 원본 도형과 이름표 소속이 대조된 역할을 확인한다."""
    if inp.get("pipingMode") not in ("NEW_ROUTE", "REPLACE_AFTER_DEMO") or not graph.get("planFrames"):
        return None
    choices = {}
    pipes = {}
    for row in layers:
        name, hints = row["name"], row.get("cadEvidence", {})
        c = candidates.get(name)
        paths, texts = hints.get("sheetPaths", {}), hints.get("sheetTexts", {})
        count = paths.get("newPlan", 0)
        if not c or c["status"] == "HELD" or not count or _EXCLUDED.search(name.upper()):
            continue
        if (c["role"] == "UNKNOWN" and texts.get("newPlan") and not row["entityCounts"].get("INSERT")
                and not (set(paths) | set(texts)) - {"newPlan", "diagram", "auxiliaryPlan"}):
            named_model = (any(cad_geometry.unit_kinds(t) for t in row["textSamples"])
                           and any(re.fullmatch(r"(?=.*[A-Z])(?=.*\d)[A-Z0-9.-]+", t.upper().strip()) for t in row["textSamples"]))
            drawn_outdoor = (cad_geometry.unit_kinds(name) == {"OUTDOOR"} and not cad_geometry.equipment_support(name)
                             and set(paths) == set(texts) == {"newPlan"})
            if named_model or drawn_outdoor:
                choices.setdefault(name, set()).add("UNIT_LABEL")
        direct = hints.get("modelspaceCounts", {})
        path_count = sum(n for k,n in direct.items() if k in LINE_TYPES)
        if (not graph.get("indoorPipeLayers") and c["role"] in ("UNKNOWN", "ARCH_BACKGROUND", "ANNOTATION", "PIPE_TAG", "ROOM_NAME")
                and paths.get("diagram") and not texts.get("newPlan") and not hints.get("sheetInserts", {}).get("newPlan")
                and not any(direct.get(k) for k in ("HATCH", "POINT")) and path_count > direct.get("INSERT", 0)
                and not re.search(r"드레인|배수|DRAIN", name, re.I) and not gas_pipe_warning(row)):
            pipes[name] = count
    if pipes:
        name = max(pipes, key=pipes.get)
        if pipes[name] * 2 > sum(pipes.values()):
            choices.setdefault(name, set()).add("REFRIGERANT_PIPE")
    changes = {name: next(iter(options)) for name, options in choices.items() if len(options) == 1}
    return _recovery_trial(doc, inp, graph, selected_roles(layers, candidates), changes, allow_partial=True)


def _recovery_trial(doc, inp, graph, roles, changes, *, allow_partial=False):
    if not changes:
        return None
    for _ in range(2):
        trial_roles = {**roles, **changes}
        trial = cad_graph.build(doc, trial_roles, {**inp, "layerRoles": trial_roles})
        added = _added_trees(graph, trial)
        if added is None:
            return None
        added = [tree for tree in added
                 if tree.get("systemNames") and tree.get("unitMemberships") and tree.get("diagramMembers")]
        confirmed = {name: [tree for tree in added if _tree_has_role(tree, name, role)] for name, role in changes.items()}
        named = {name: len(_named_role_units(trial, name, role)) for name, role in changes.items()} if allow_partial else {}
        accepted = {name: role for name, role in changes.items() if confirmed[name] or named.get(name, 0) >= 2}
        if not accepted:
            return None
        if accepted == changes:
            return trial, {name: {"role": role, "status": "UNSURE", "holdCode": None, "evidenceSamples": [],
                                "reason": (f"신설 평면의 장비 이름표와 계통도를 함께 확인한 {len(confirmed[name])}개 계통에 이 레이어의 개체가 이어집니다"
                                           if confirmed[name] else f"신설 평면의 이름표 소속과 계통도를 대조한 장비 {named[name]}대의 배관과 장비 형상을 확인했습니다")}
                           for name, role in changes.items()}
        changes = accepted
    return None


def recover_visible_units(doc, layers, inp, graph, candidates):
    """이미 이름표 소속까지 확인된 신설 장비의 레이어 역할을 보완한다."""
    if not graph.get("planFrames"):
        return None
    found = {}
    for system in graph["systems"]:
        tree = system["graph"]
        members = {m["handle"] for m in tree.get("unitMemberships", ())}
        for unit in tree.get("candidates", ()):
            if unit["handle"] in members and unit["kind"] in ("INDOOR", "OUTDOOR") and unit.get("layer"):
                found.setdefault(unit["layer"].casefold(), set()).add(unit["handle"])
    changes = {}
    for row in layers:
        name = row["name"]
        c = candidates.get(name)
        hints = row.get("cadEvidence", {})
        placed = hints.get("sheetInserts", {}).get("newPlan", 0)
        if (c and c["role"] == "UNKNOWN" and c["status"] != "HELD" and placed > 0
                and row["entityCounts"] == hints.get("modelspaceCounts") == {"INSERT": row["entityCounts"].get("INSERT")}
                and len(found.get(name.casefold(), ())) == placed):
            changes[name] = {"role":"UNIT_LABEL", "status":"SURE", "holdCode":None, "evidenceSamples":[],
                             "reason": f"신설 평면에 배치된 장비 {placed}대와 해당 장비의 이름표 소속을 확인했습니다"}
    if not changes:
        return None
    roles = {**selected_roles(layers, candidates), **dict.fromkeys(changes, "UNIT_LABEL")}
    trial = cad_graph.build(doc, roles, {**inp, "layerRoles": roles})
    if (_added_trees(graph, trial) is None or any(trial["stats"][key] != graph["stats"][key]
                                                for key in ("indoorUnits", "outdoorUnits"))):
        return None
    return trial, changes


def recover_equipment_text(doc, layers, inp, graph, candidates):
    try:
        names = layer_evidence.equipment_text_layers(doc, layers, graph, candidates)
        if not names:
            return None
        roles = {**selected_roles(layers, candidates), **dict.fromkeys(names, "UNIT_LABEL")}
        trial = cad_graph.build(doc, roles, {**inp, "layerRoles": roles}, select_unconfirmed_plans=True)
    except Exception:
        log.warning("장비 문자 근거를 추가로 확인하지 못함", exc_info=True)
        return None
    fields = ("candidates", "automaticLinks", "pipes", "segments")
    before = [[s["graph"].get(field, []) for field in fields] for s in graph["systems"]]
    after = [[s["graph"].get(field, []) for field in fields] for s in trial["systems"]]
    if (_added_trees(graph, trial) != [] or any(trial["stats"][key] != graph["stats"][key]
                                               for key in ("indoorUnits", "outdoorUnits", "unknownUnits")) or before != after):
        return None
    return trial, {name: {"role": "UNIT_LABEL", "status": "UNSURE", "holdCode": None, "evidenceSamples": [],
                           "reason": "실제 장비 옆에서 반복되는 장비 형식과 용량 문자를 확인했습니다. 다른 주기가 섞여 있는지 확인해 주세요"}
                   for name in names}


def recover_contextual_pipes(doc, layers, inp, graph, candidates):
    """이름과 무관하게 개체 판독으로 확인한 신설 평면의 배관 역할을 복구한다."""
    if (inp.get("pipingMode") not in ("NEW_ROUTE", "REPLACE_AFTER_DEMO") or not graph.get("planFrames")
            or graph.get("indoorPipeLayers")):
        return None
    roles = selected_roles(layers, candidates)
    possible = {}
    for row in layers:
        name = row["name"]
        hints = row.get("cadEvidence", {})
        if (name in candidates and roles.get(name) in ("UNKNOWN", "ARCH_BACKGROUND", "ANNOTATION", "PIPE_TAG", "ROOM_NAME")
                and candidates[name]["status"] != "HELD" and hints.get("sheetPaths", {}).get("newPlan")
                and not hints.get("sheetTexts", {}).get("newPlan") and not hints.get("sheetInserts", {}).get("newPlan")
                and not _EXCLUDED.search(name.upper()) and not re.search(r"드레인|배수|DRAIN", name, re.I) and not gas_pipe_warning(row)):
            possible[name] = hints["sheetPaths"]["newPlan"]
    if not possible:
        return None
    neutral_roles = {**roles, **dict.fromkeys(possible, "UNKNOWN")}
    neutral = graph if neutral_roles == roles else cad_graph.build(doc, neutral_roles, {**inp, "layerRoles": neutral_roles})
    if neutral.get("planFrames") != graph["planFrames"]:
        return None
    proven = Counter(cad_geometry.display_name(e.dxf.layer).casefold() for handle, role in neutral.get("contextualRoles", {}).items()
                     if role == "REFRIGERANT_PIPE" and (e := doc.entitydb.get(handle)) is not None)
    changes = {name: "REFRIGERANT_PIPE" for name, count in possible.items() if proven[name.casefold()] * 2 > count}
    if not changes:
        return None
    trial_roles = {**roles, **changes}
    trial = cad_graph.build(doc, trial_roles, {**inp, "layerRoles": trial_roles})
    if (trial.get("planFrames") != graph["planFrames"] or any(name.casefold() not in trial["indoorPipeLayers"] for name in changes)
            or any(trial["stats"][key] < graph["stats"][key] for key in ("indoorUnits", "outdoorUnits", "trees"))):
        return None
    return trial, {name: {"role":role, "status":"UNSURE", "holdCode":None, "evidenceSamples":[],
                          "reason": f"신설 평면의 선 {proven[name.casefold()]}개에서 장비 이름표와 배관 접속을 대조했습니다"}
                   for name, role in changes.items()}


def suggest(doc, layers, inp, graph, checkpoint, *, bounds_cache=None):
    if not eligible(inp):
        return None
    roles = inp["layerRoles"]
    try:
        choices = sorted(_choices(doc, layers, roles, graph.get("planFrames", ())))
    except Exception:
        log.exception("레이어 후보를 찾지 못해 제안을 보류함")
        return None
    answers = []
    for rank, name, old, role in choices[:2]:
        # 최대 두 개만 시험하므로 세 번째 후보와 순위가 같으면 그 순위는 건너뛴다.
        if len(choices) > 2 and choices[2][0] == rank:
            break
        if answers and rank != choices[0][0]:
            break
        checkpoint()
        changed = {k: v for k, v in roles.items() if k.casefold() != name.casefold()}
        changed[name] = role
        try:
            trial = cad_graph.build(doc, changed, dict(inp, layerRoles=changed), bounds_cache=bounds_cache)
            if change := _compare(graph, trial, name, old, role, capacity_only=rank == 2 and role == "UNIT_LABEL"):
                answers.append(change)
        except Exception:
            log.exception("레이어 역할 비교에 실패해 제안을 보류함")
            return None
    return answers[0] if len(answers) == 1 else None
