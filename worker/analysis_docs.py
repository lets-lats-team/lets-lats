"""분석에서 선택한 문서와 대조 입력을 준비한다."""

import hashlib
import logging
import re
import unicodedata
from collections import Counter
from pathlib import Path
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError

from . import doc_equipment, doc_pipeline, model_match
from .gateway.context import WorkerContext

log = logging.getLogger("worker")
ROLE_BY_DOCUMENT = {"BOQ": "L2", "NOTICE": "L3", "SPEC": "L3"}


class AnalysisLeaseLost(Exception):
    """현재 실행 번호로 문서를 계속 처리할 수 없다."""


def _label(value):
    return unicodedata.normalize("NFKC", value).strip().casefold() if isinstance(value, str) else ""


def _floors(values):
    floors = set()
    for value in values if isinstance(values, list) else ():
        name = _label(value)
        if not name:
            continue
        if floor := re.fullmatch(r"([0-9]+)\s*(?:f|층)", name):
            name = f"{floor[1].lstrip('0') or '0'}f"
        elif basement := re.fullmatch(r"(?:b\s*([0-9]+)|지하\s*([0-9]+)\s*층)", name):
            name = f"b{(basement[1] or basement[2]).lstrip('0') or '0'}"
        floors.add("rf" if name == "옥상" else name)
    return floors


def _scope_matches(analysis, document):
    analysis = analysis if isinstance(analysis, dict) else {}
    document = document if isinstance(document, dict) else {}
    building, doc_building = _label(analysis.get("building")), _label(document.get("building"))
    floors, doc_floors = _floors(analysis.get("floors")), _floors(document.get("floors"))
    return not (building and doc_building and building != doc_building or floors and doc_floors and floors != doc_floors)


def select_documents(db, job, first):
    data = job["input_json"] or {}
    raw = data.get("documentIds")
    if not job["ai_enabled"] or raw is None or raw == []:
        return [], None
    result = {"items": [], "documentValues": [], "optionalDocFailed": not isinstance(raw, list)}
    ids = set()
    for value in raw if isinstance(raw, list) else ():
        if not isinstance(value, str):
            result["optionalDocFailed"] = True
            continue
        try:
            ids.add(UUID(value))
        except ValueError:
            result["optionalDocFailed"] = True
    rows = db.selected_documents(job["project_id"], list(ids)) if ids else []
    if ids.difference(row["id"] for row in rows):
        result["optionalDocFailed"] = True
    selected = []
    for row in rows:
        role = row["role"]
        if role not in ROLE_BY_DOCUMENT or first and role == "BOQ":
            continue
        if _scope_matches(data.get("scope"), row["scope_json"]):
            selected.append(row)
        elif not first:
            result["items"].append(doc_pipeline.held_comparison(
                f"doc-hold:scope:{row['id']}", "선택 문서의 건물 또는 층 범위가 도면 분석 범위와 다름"))
    if sum(row["role"] == "BOQ" for row in selected) > 1:
        result["items"].append(doc_pipeline.held_comparison("doc-hold:boq-multiple", "같은 범위의 내역서가 여러 개라 합산할 수 없음"))
        selected = [row for row in selected if row["role"] != "BOQ"]
    return selected, result


def pdf_boq(row):
    return row["role"] == "BOQ" and Path(row.get("file_name") or row.get("fileName") or "").suffix.lower() == ".pdf"


def hold_unread(graph):
    graph["documentHold"] = "선택 문서의 판독 상태와 적용 범위를 확인하세요."


def download_documents(storage, selected, plans, result, folder, checkpoint, analysis_id):
    docs = []
    for row in selected:
        role, doc_id = row["role"], row["id"]
        if not pdf_boq(row) and ROLE_BY_DOCUMENT[role] not in plans:
            result["optionalDocFailed"] = True
            continue
        extension = Path(row["file_name"]).suffix.lower()
        allowed = (".xlsx", ".pdf") if role == "BOQ" else (".pdf", ".hwp", ".hwpx")
        if extension not in allowed or not row["object_key"]:
            result["optionalDocFailed"] = True
            log.warning("analysis %s document %s %s 형식 또는 저장 경로 오류", analysis_id, doc_id, role)
            continue
        checkpoint()
        dest = folder / f"{doc_id}{extension}"
        try:
            storage.download_optional(row["object_key"], dest)
        except (BotoCoreError, ClientError, OSError) as error:
            result["optionalDocFailed"] = True
            log.warning("analysis %s document %s %s 내려받기 실패 %s", analysis_id, doc_id, role, type(error).__name__)
            continue
        docs.append({"documentId": doc_id, "role": role, "fileName": row["file_name"], "path": dest,
                     "scope": row.get("scope_json")})
    return docs


def selected_units(graph, drawing_id, keys):
    """도면과 장비 구성이 그대로인 계통만 대조한다. 계통 번호는 재분석 때 달라질 수 있다."""
    requested = set(keys)
    remaining = requested.copy()
    if not remaining or len(remaining) != len(keys):
        return None
    wanted = {}
    occurrences = Counter()
    for system in graph["systems"]:
        data = system["graph"]
        nodes = [n for n in data.get("nodes", ()) if n["kind"] in ("INDOOR", "OUTDOOR")]
        occurrences.update(n.get("handle") for n in nodes)
        if not data.get("root"):
            continue
        outdoor = [n.get("handle") for n in nodes if n["kind"] == "OUTDOOR"]
        if len(outdoor) != 1 or len(nodes) < 2 or not all(n.get("handle") for n in nodes):
            continue
        handles = {n["handle"]: n["kind"] + "_UNIT" for n in nodes}
        indoors = sorted(h for h in handles if h != outdoor[0])
        signature = "|".join([str(drawing_id), outdoor[0], *indoors])
        key = hashlib.sha256(signature.encode()).hexdigest()
        if key in requested:
            stack = [data["root"]]
            count = 0
            while stack:
                node = stack.pop()
                count += node.get("type") == "INDOOR"
                stack.extend(node.get("children", ()))
            if count != len(indoors) or any("|" in h or not h.strip() for h in handles):
                return None
            if key not in remaining:
                return None
            remaining.remove(key)
            wanted.update(handles)
    if remaining or any(occurrences[h] != 1 for h in wanted):
        return None
    units = [u for u in graph.get("comparisonUnits", ()) if u["location"].get("handle") in wanted]
    matched = {u["location"]["handle"]: u["kind"] for u in units}
    if len(units) != len(wanted) or matched != wanted:
        return None
    return units


def compare_documents(job, layers, graph, docs, plans, budget, checkpoint, first, result):
    if not docs:
        return
    routed = [doc for doc in docs if not pdf_boq(doc)]
    roles = {ROLE_BY_DOCUMENT[doc["role"]] for doc in routed}
    if "L2" in roles and "E1" in plans:      # 내역서의 애매한 시트를 E1이 먼저 판단한다
        roles.add("E1")
    routes = {role: plans[role][1] for role in roles}
    providers = {role: routing.provider(role) for role, routing in routes.items()}
    verifiers = {role: routing.verifier_provider(role) for role, routing in routes.items()}

    def context(role):
        return WorkerContext(job["id"], layers, routes[role].limits(role))

    if first:
        selected = doc_pipeline.suggest_from_docs(docs, context, providers, budget, verifiers, checkpoint=checkpoint)
        result["optionalDocFailed"] |= selected["optionalDocFailed"]
        if not result["optionalDocFailed"]:
            result["pipingMode"] = selected["pipingMode"]
        return

    units, evidence = [], {}
    keys = (job.get("input_json") or {}).get("comparisonSystemKeys")
    source = graph.get("comparisonUnits", ())
    if keys is not None:
        source = selected_units(graph, job["document_id"], keys)
        if source is None:
            result["items"].append(doc_pipeline.held_comparison(
                "doc-hold:systems", "선택한 계통의 장비 구성을 확인할 수 없습니다. 계통을 다시 선택하세요."))
            hold_unread(graph)
            return
        graph["unknownComparisonUnits"] = False
    for unit in source:
        key, kind, model = unit["key"], unit["kind"], unit["model"]
        plan_row = graph.get("planEquipment", {}).get(unit["location"].get("handle"))
        fit = model_match.for_unit(kind, model, graph["schedule"], plan_row=plan_row)
        units.append({**unit, "capacityKw": fit["capacityKw"], "row": fit.get("row"),
                      "hp": graph.get("planHp", {}).get(unit["location"].get("handle"))})
        evidence[key] = {"documentId": job["document_id"], "kind": "CAD", "location": unit["location"]}
    verified = []
    compared = doc_pipeline.run_doc_compare(units, routed, context, providers, budget, verifiers, verified=verified,
                                           checkpoint=checkpoint, unknown_equipment=graph.get("unknownComparisonUnits", False))
    scope = (job.get("input_json") or {}).get("scope") or {}
    confirmed = set()
    for doc in docs:
        if "documentId" not in doc:
            continue
        other = doc.get("scope") or {}
        if (isinstance(other, dict) and isinstance(scope, dict) and _scope_matches(scope, other)
                and all(_label(s.get("building")) and _floors(s.get("floors")) for s in (scope, other))):
            confirmed.add(doc["documentId"])
    if result["optionalDocFailed"] or any(i["targetKey"] == "doc-hold:boq-multiple" for i in result["items"]):
        hold_unread(graph)
    doc_equipment.apply(graph, units, docs, verified, confirmed, compared, checkpoint)
    for item in compared["items"]:
        item["sourceRefs"].extend(evidence[key] for key in item["unitKeys"] if key in evidence)
    result["items"].extend(compared["items"])
    result["documentValues"].extend(compared["documentValues"])
    result["optionalDocFailed"] |= compared["optionalDocFailed"]
