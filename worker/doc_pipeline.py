"""문서 역할 실행 결과를 제안과 대조 저장 값으로 바꾼다."""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path
from uuid import UUID

from worker import doc_compare
from worker.gateway.budget import RESERVE, Budget, Metered
from worker.gateway.run import run_role
from worker.roles.contract import HOLD_PRIORITY, AIResult, DocumentRef, Evidence, RoleContext, RoleInputError, normalize_text
from worker.roles.l2_boq import sheet_kind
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
    def __init__(self, ctx: RoleContext, paths: dict[UUID, Path], decisions: dict[UUID, dict[int, str]] | None = None):
        self._ctx = ctx
        self._paths = paths
        self._decisions = decisions or {}

    def document_path(self, document_id: UUID) -> Path:
        return self._paths[document_id]

    def sheet_decisions(self, document_id: UUID) -> dict[int, str]:
        return self._decisions.get(document_id, {})

    def __getattr__(self, name):
        return getattr(self._ctx, name)


class _E1Budget(Budget):
    """분석 예산 안에서 E1 호출만 따로 센다 (G1 재요청 포함 분석당 sheet_kind.MAX_CALLS회,AI 설계 6.4).
    호출이 하나라도 남으면 작업을 시작한다. 재요청이 상한에 막히면 run_role이 그 작업을 AI_BUDGET으로 둔다."""

    def __init__(self, outer: Budget, calls: int):
        super().__init__(calls, outer.max_seconds, outer.max_usd, outer.prices, outer.clock)
        self.outer = outer

    def exhausted(self, reserve: int = RESERVE) -> bool:
        return self.calls >= self.max_calls or self.outer.exhausted(reserve)

    def over(self) -> bool:
        return self.calls >= self.max_calls or self.outer.over()

    def wrap(self, provider) -> Metered:
        return Metered(self.outer.wrap(provider), self)     # 분석 예산에도 함께 센다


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
    e1_budget = _E1Budget(budget, sheet_kind.MAX_CALLS) if "E1" in providers else None
    for ref in refs:
        module = modules[ref.role]
        role = module.role
        base = ctx_factory(role)
        if checkpoint is not None:
            checkpoint()
        try:
            decisions = {}
            if role == "L2" and "E1" in providers:
                try:
                    sheets = _sheet_kinds(ref, paths, ctx_factory, providers["E1"], e1_budget, options)
                except _CheckpointError:
                    raise
                except Exception as error:  # noqa: BLE001 - E1 단계의 코드 오류는 키가 없을 때처럼 L2가 시트 모양으로 읽는다
                    log.warning("analysis %s document %s E1 시트 판단 실패 %s", base.analysis_id, ref.id, type(error).__name__)
                    sheets = {}
                decisions = {ref.id: {i: s["decision"] for i, s in sheets.items()}}
                if sheets:
                    log.info("analysis %s document %s E1 시트 결정 %s", base.analysis_id, ref.id,
                             {i: (s["decision"], s["hold_code"]) for i, s in sheets.items()})
                    completed.append(("E1", list(sheets.values())))
            ctx = _DocumentContext(base, paths, decisions)
            results = run_role(module, ctx, ref, providers[role], budget, verifiers.get(role), **options)
        except _CheckpointError as error:
            raise error.__cause__ from None
        except Exception as error:  # noqa: BLE001 - 한 문서의 처리 오류가 도면 저장을 막지 않게 한다.
            log.warning("analysis %s document %s %s 판독 실패 %s", base.analysis_id, ref.id, ref.role,
                        error.code if isinstance(error, RoleInputError) else type(error).__name__)
            failed = True
            continue
        failed |= any(_task_failed(result) for result in results)
        completed.append((ref.role, results))
    return completed, failed


def _sheet_kinds(ref, paths, ctx_factory, provider, e1_budget, options):
    """E1 시트 판단을 L2보다 먼저 돌려 시트 순번별 결정을 낸다. E1 호출 상한에 걸린 작업의 시트는 AI_BUDGET이다.
    호출 오류와 무응답은 run_role이 AI_NO_RESPONSE로 돌려 그 시트가 HOLD다. 결정이 없는 시트는 L2가 시트 모양으로 판정한다."""
    ctx = _DocumentContext(ctx_factory("E1"), paths)
    tasks = sheet_kind.MODULE.prepare(ctx, ref)
    results = run_role(sheet_kind.MODULE, ctx, ref, provider, e1_budget, tasks=tasks, **options) if tasks else []
    return sheet_kind.decide(tasks, results)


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


def _first_hold(codes: set) -> str | None:
    """보류 코드들 가운데 계약 HOLD_PRIORITY에서 가장 앞선 것. 없으면 None."""
    return next((c for c in HOLD_PRIORITY if c in codes), None)


def _sheet_kind_item(sheet: dict) -> dict:
    """E1이 건너뛴 시트는 안내,보류한 시트는 비교 불가 항목 하나로 보인다. 둘 다 사람이 확인한다."""
    key, name, refs = f"boq:{sheet['sheet']}:sheet_kind", sheet["sheet"], [_source_ref(e) for e in sheet["evidence"]]
    if sheet["decision"] == "SKIP":
        quotes = ",".join(f"{e.location['cell']} '{e.quote}'" for e in sheet["evidence"][1:])
        return held_comparison(key, f"AI가 부하 계산표로 보고 대조에서 뺀 시트 '{name}' (근거 {quotes})", source_refs=refs)
    return held_comparison(key, f"시트 '{name}'가 부하 계산표인지 AI가 정하지 못해 대조에서 뺌", hold_code=sheet["hold_code"],
                           source_refs=refs)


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
                    unknown_equipment=False, verified=None) -> dict:
    """문서 대조 검토 항목과 문서 값을 구한다."""
    completed, failed = _run_docs(docs, {"BOQ": L2, **_RULE_MODULES}, ctx_factory, providers, budget, verifiers,
                                 checkpoint)
    boqs, rules, values, sheet_items = [], [], [], []
    held_sheets, read_sheets = [], {}
    boq_read = False
    for role, results in completed:
        if role == "E1":
            sheet_items += [_sheet_kind_item(sheet) for sheet in results if sheet["decision"] != "READ"]
            held_sheets.extend(sheet for sheet in results if sheet["decision"] == "HOLD")
            read_sheets.update({(s["evidence"][0].document_id, s["sheet"]): s for s in results if s["decision"] == "READ"})
            continue
        if role == "BOQ":
            boq_read = True
            boqs.extend(results)
        else:
            incomplete = any(_task_failed(result) for result in results)
            rules.extend({"role": role, "result": result, "incomplete": incomplete} for result in results)
        for result in results:
            if (value := _document_value(result)) is not None:
                values.append(value)
                if verified is not None and (accepted := doc_compare._value(result)):
                    verified.append((role, accepted, value["sourceRef"], value["rawValue"]))

    failed_boq = [r for r in boqs if _task_failed(r)]
    boq_lines = doc_compare.compare_boq(units, boqs) if boq_read and not (failed_boq or unknown_equipment) else []
    # E1이 내역으로 본 시트인데 L2가 열 대응을 보류했다 (어느 묶음이든). 그 시트 수량이 빠진다
    unread = {}
    for r in boqs:
        for c in r.candidates.values():
            key = (r.source.document_id if r.source else None, c.value.get("sheet"))
            if c.value.get("type") == "COLUMNS" and r.status == "HELD" and key in read_sheets:
                sheet = unread.setdefault(key, {**read_sheets[key], "hold_code": r.hold_code})
                sheet["hold_code"] = _first_hold({sheet["hold_code"], r.hold_code})   # 묶음마다 다른 코드
    blocked = held_sheets + list(unread.values())
    sources = [s["evidence"][0] for s in held_sheets] + [e for s in unread.values() for e in s["evidence"]]
    reasons = ["내역서 일부 묶음을 읽지 못해 전체 수량을 비교할 수 없음"] if failed_boq else []
    if held_sheets:
        names = ", ".join(f"'{s['sheet']}'" for s in held_sheets)
        reasons.append(f"내역서 시트 {names} 보류로 전체 수량을 비교할 수 없음")
    if unread:
        names = ", ".join(f"'{s['sheet']}'" for s in unread.values())
        reasons.append(f"AI가 내역으로 본 시트 {names}의 열 대응을 확인하지 못해 전체 수량을 비교할 수 없음")
    # 보류 코드는 L2 묶음 실패와 시트 보류를 합쳐 공통 우선순위로 고른다
    hold = _first_hold({r.hold_code for r in failed_boq if r.source} | {s["hold_code"] for s in blocked})
    reason = ". ".join(reasons)
    if blocked:
        for line in boq_lines:
            line["verdict"] = "NOT_COMPARABLE"
            line["difference"] = None
            line["reason"] = f"{line['reason']}. {reason}" if line["reason"] else f"{reason}. 읽은 시트의 대수만 표시함"
            line["holdCode"] = _first_hold({line["holdCode"], hold})
            line["evidence"] = line["evidence"] + sources
    rule_lines = doc_compare.check_rules(units, rules) if rules else []
    items = _comparison_items(boq_lines, rule_lines) + sheet_items
    if failed_boq or (blocked and not boq_lines):
        refs = [_source_ref(r.source) for r in failed_boq if r.source]
        refs.extend(_source_ref(e) for e in sources)
        items.append(held_comparison("doc-hold:boq-incomplete", reason, hold_code=hold, source_refs=refs))
    if boq_read and unknown_equipment and not failed_boq:      # 시트 보류와 겹쳐도 장비 확인 사유를 남긴다
        items.append(held_comparison("doc-hold:boq-equipment", "도면에 종류를 확인하지 못한 장비가 있어 수량을 비교할 수 없음"))
    return {"items": _storable(items), "documentValues": _storable(values), "optionalDocFailed": failed}
