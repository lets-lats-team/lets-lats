"""문서 역할 실행 결과를 제안과 대조 저장 값으로 바꾼다."""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path
from uuid import UUID

from worker import doc_compare
from worker.gateway.run import run_role
from worker.roles.contract import AIResult, DocumentRef, Evidence, RoleContext, RoleInputError, normalize_text
from worker.roles.l2_boq.module import MODULE as L2
from worker.roles.l3_spec.module import MODULE as L3

_RULE_MODULES = {"SPEC": L3, "NOTICE": L3}
_ORIGINAL_FIELDS = ("drawingValue", "documentValue", "unit", "difference", "kind", "model", "capacityKw", "reason")
log = logging.getLogger("worker")


def _storable(value):
    """저장 값에서 PostgreSQL이 받지 않는 NUL과 짝 없는 대리 문자를 뺀다."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")
    if isinstance(value, dict):
        return {_storable(key): _storable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_storable(item) for item in value]
    return value


class _DocumentContext:
    def __init__(self, ctx: RoleContext, paths: dict[UUID, Path]):
        self._ctx = ctx
        self._paths = paths

    def document_path(self, document_id: UUID) -> Path:
        return self._paths[document_id]

    def __getattr__(self, name):
        return getattr(self._ctx, name)


class _CheckpointError(Exception):
    """실행 소유권과 DB 오류를 문서 판독 예외 처리에 넘기지 않는다."""


def _run_docs(docs, modules, ctx_factory, providers, budget, verifiers, checkpoint):
    refs = []
    paths = {}
    for doc in docs:
        if doc["role"] not in modules:
            continue
        file_name = doc["fileName"]
        ref = DocumentRef(id=doc["documentId"], role=doc["role"], file_name=file_name,
                          extension=Path(file_name).suffix.lstrip(".").lower())
        refs.append(ref)
        paths[ref.id] = doc["path"]

    completed, failed = [], False
    verifiers = verifiers or {}

    def check_task():
        try:
            checkpoint()
        except Exception as error:
            raise _CheckpointError from error

    options = {"checkpoint": check_task} if checkpoint is not None else {}
    for ref in refs:
        module = modules[ref.role]
        role = module.role
        ctx = _DocumentContext(ctx_factory(role), paths)
        if checkpoint is not None:
            checkpoint()
        try:
            results = run_role(module, ctx, ref, providers[role], budget, verifiers.get(role), **options)
        except _CheckpointError as error:
            raise error.__cause__ from None
        except Exception as error:  # noqa: BLE001 - 한 문서의 처리 오류가 도면 저장을 막지 않게 한다.
            log.warning("analysis %s document %s %s 판독 실패 %s", ctx.analysis_id, ref.id, ref.role,
                        error.code if isinstance(error, RoleInputError) else type(error).__name__)
            failed = True
            continue
        failed |= any(_task_failed(result) for result in results)
        completed.append((ref.role, results))
    return completed, failed


def _task_failed(result):
    return result.status == "HELD" and result.pair_key is None and not result.candidates


def _source_ref(evidence: Evidence) -> dict:
    loc = evidence.location
    if evidence.kind == "XLSX":
        location = {"sheet": loc["sheet"], "cell": loc["cell"]}
    elif evidence.kind == "PDF":
        location = {"page": int(loc["page"]), "clauseNo": loc.get("clause_no"), "area": loc.get("area")}
    elif evidence.kind == "HWP":
        location = {"clauseNo": loc.get("clause_no"), "section": loc.get("section")}
    else:
        raise ValueError(f"문서 대조에서 지원하지 않는 근거 종류: {evidence.kind}")
    return {"documentId": evidence.document_id, "kind": evidence.kind, "location": location}


def _document_value(result: AIResult) -> dict | None:
    if not result.candidates:
        return None
    primary = next((call.model for call in result.calls if call.is_primary), None)
    candidate = result.candidates.get(primary) or next(iter(result.candidates.values()))
    evidence = candidate.evidence[0]
    value = candidate.value
    quote = evidence.quote or ""
    if result.role == "L2":
        key = f"boq:{value['sheet']}:columns" if value["type"] == "COLUMNS" else f"boq:{value['sheet']}:row:{value['row']}"
        raw_value = quote if quote.strip() else json.dumps(_storable(candidate.raw), ensure_ascii=False)
    else:
        key = f"spec:{normalize_text(value['item'])}:{normalize_text(value['attribute'])}"
        raw_quote = candidate.raw.get("quote") or ""
        raw_value = raw_quote if raw_quote.strip() else quote
    raw_value = _storable(raw_value)
    if not raw_value.strip():
        return None

    payload = {**value, "ai": {
        "role": result.role, "status": result.status, "hold_code": result.hold_code, "agreed": result.agreed,
        "candidates": {name: entry.model_dump(mode="json") for name, entry in result.candidates.items()},
    }}
    return {"valueKey": key, "rawValue": raw_value, "sourceRef": _source_ref(evidence),
            "normalized": payload if result.role == "L2" else None,
            "condition": payload if result.role == "L3" else None}


def _comparison_items(boq_lines, rule_lines) -> list[dict]:
    items, used, counts = [], set(), Counter()
    for group, lines in (("boq", boq_lines), ("rule", rule_lines)):
        for line in lines:
            kind, model, capacity = line["kind"], line["model"], line["capacityKw"]
            if group == "boq":
                name = model or (f"{kind}:{capacity:g}kW" if capacity is not None else kind) or "unknown"
                base = _storable(f"compare:boq:{name}")
            else:
                base = _storable(f"compare:rule:{kind or 'unknown'}:{model or 'unknown'}")
            key = base
            while key in used:
                counts[base] += 1
                key = f"{base}#{counts[base] + 1}"
            used.add(key)

            held = line["verdict"] == "NOT_COMPARABLE" or bool(line["reason"])
            refs = []
            for evidence in line["evidence"]:
                ref = _source_ref(evidence)
                if ref not in refs:
                    refs.append(ref)
            items.append({
                "targetKey": key, "kind": "COMPARISON", "status": "HELD" if held else "PENDING",
                "shdRequired": False, "verdict": line["verdict"], "holdCode": line["holdCode"] if held else None,
                "original": {"valueType": "COMPARISON", **{key: line[key] for key in _ORIGINAL_FIELDS}},
                "unitKeys": line["unitKeys"], "sourceRefs": refs,
            })
    return items


def held_comparison(key, reason, *, hold_code=None, source_refs=()):
    original = dict.fromkeys(_ORIGINAL_FIELDS)
    original.update(valueType="COMPARISON", reason=reason)
    return {"targetKey": key, "kind": "COMPARISON", "status": "HELD", "shdRequired": False,
            "verdict": "NOT_COMPARABLE", "holdCode": hold_code, "original": original, "unitKeys": [],
            "sourceRefs": list(source_refs)}


def suggest_from_docs(docs, ctx_factory, providers, budget, verifiers=None, *, checkpoint=None) -> dict:
    """공고문과 시방서에서 공사 방식과 근거를 구한다."""
    completed, failed = _run_docs(docs, _RULE_MODULES, ctx_factory, providers, budget, verifiers, checkpoint)
    rules = [{"role": role, "result": result} for role, results in completed for result in results]
    suggestion = doc_compare.suggest_piping_mode(rules)
    piping_mode = None
    if suggestion is not None:
        evidence = next(iter(suggestion["evidence"]), None)
        piping_mode = {"value": suggestion["value"], "evidenceText": (evidence.quote or "") if evidence else "",
                       "sourceRef": _source_ref(evidence) if evidence else None}
    return _storable({"pipingMode": piping_mode, "optionalDocFailed": failed})


def run_doc_compare(units, docs, ctx_factory, providers, budget, verifiers=None, *, checkpoint=None,
                    unknown_equipment=False) -> dict:
    """문서 대조 검토 항목과 문서 값을 구한다."""
    completed, failed = _run_docs(docs, {"BOQ": L2, **_RULE_MODULES}, ctx_factory, providers, budget, verifiers,
                                 checkpoint)
    boqs, rules, values = [], [], []
    boq_read = False
    for role, results in completed:
        if role == "BOQ":
            boq_read = True
            boqs.extend(results)
        else:
            incomplete = any(_task_failed(result) for result in results)
            rules.extend({"role": role, "result": result, "incomplete": incomplete} for result in results)
        for result in results:
            if (value := _document_value(result)) is not None:
                values.append(value)

    failed_boq = [r for r in boqs if _task_failed(r)]
    boq_lines = doc_compare.compare_boq(units, boqs) if boq_read and not (failed_boq or unknown_equipment) else []
    rule_lines = doc_compare.check_rules(units, rules) if rules else []
    items = _comparison_items(boq_lines, rule_lines)
    if failed_boq:
        hold = next((r.hold_code for r in failed_boq if r.source and r.hold_code), None)
        items.append(held_comparison("doc-hold:boq-incomplete", "내역서 일부 묶음을 읽지 못해 전체 수량을 비교할 수 없음",
                                     hold_code=hold, source_refs=[_source_ref(r.source) for r in failed_boq if r.source]))
    elif boq_read and unknown_equipment:
        items.append(held_comparison("doc-hold:boq-equipment", "도면에 종류를 확인하지 못한 장비가 있어 수량을 비교할 수 없음"))
    return {"items": _storable(items), "documentValues": _storable(values), "optionalDocFailed": failed}
