"""역할 한 개를 바꿔 실제로 연결되는 계통을 확인한다."""
import logging
import re

from ezdxf.math import Matrix44

from . import cad_geometry, cad_graph, cad_plan_links, cad_sheets, cad_terminals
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


def eligible(inp):
    hints = inp.get("topologyHints") or {}
    # 지정한 연결 상대의 원본 식별자를 비교할 수 없으므로 수동 지정이 있으면 보류한다.
    return (inp.get("pipingMode") == "NEW_ROUTE" and inp.get("layerRoles") is not None
            and not hints.get("units") and not hints.get("links"))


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


def _compare(graph, trial, layer, old, role, *, capacity_only=False):
    if graph.get("planFrames") != trial.get("planFrames"):
        return None
    before, after = _complete(graph), _complete(trial)
    if len(after) <= len(before):
        return None
    added = after.copy()
    for tree in before:
        same = next((other for other in added if all(
            other[k] == tree[k] for k in ("nodes", "segments", "pipes"))), None)
        if same is None:
            return None
        added.remove(same)
    kinds = {"UNIT_LABEL": ("INDOOR", "OUTDOOR"), "BRANCH_FITTING": ("BRANCH",)}
    if capacity_only:
        # 용량만 있는 블록은 평면도 판독에서 외곽 접속과 합류를 통과한 실외기만 인정한다.
        kinds["UNIT_LABEL"] = ("OUTDOOR",)
    if not any((item.get("layer") or "").casefold() == layer.casefold()
               for tree in added for item in (tree["nodes"] if role in kinds else tree["pipes"])
               if role not in kinds or item["kind"] in kinds[role]):
        return None
    count, total = _indoor(before), _indoor(after)
    if total > count:
        return dict(layer=layer, fromRole=old, role=role, beforeTrees=len(before), afterTrees=len(after),
                    beforeIndoor=count, afterIndoor=total)
    return None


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
