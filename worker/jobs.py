"""분석 큐와 출력 큐에서 작업 한 건을 집어 처리한다 (개발 계획 v1.0 PR 6B, PR 10, PR 15).

분석과 출력 모두 lease와 실행 번호(attempt_no)로 선점하고 같은 실행 번호일 때만 저장한다(DB 설계 2.4, 4장).
"""
import hashlib
import json
import logging
import os
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

import ezdxf

from . import analysis_docs, cad_background, cad_graph, cad_height_inputs, cad_investigation, doc_equipment, layer_evidence, model_match, role_check
from .cad import layer_summary, read_dxf, to_dxf
from .cad_floor import floor_count_candidate
from .errors import JobError
from .export import skeleton
from .export.catalog import load_export_catalog, validate_snapshot_models
from .export.shd_archive import read_shd, verify_tree, write_shd
from .export.shd_tree import SnapshotError, build_tree
from .gateway.context import WorkerContext
from .gateway.routing import Routing
from .gateway.run import run_role
from .roles import registry
from .roles.l1_layer.checks import LINE_TYPES, evidence_hold
from .roles.l1_layer import pipe_notes as pipe_note_ai
from .roles.l2_boq import sheet_kind
from .roles.contract import LAYER_ROLES, DocumentRef, normalize_text

log = logging.getLogger("worker")

PARSER_VERSION = f"s1-dwg2 s2-attrib1 floor1 heightProfile1 notes1 s3s4-21 s9-4 doc3 ezdxf {ezdxf.__version__}"   # 파서 버전이 바뀌면 결과 재사용 키도 바뀐다.
MODULE_VERSION = "shd-s8 4"
MAX_ATTEMPTS = 3                # API의 AnalysisController.MAX_ATTEMPTS와 같다
LEASE = "10 minutes"            # 가장 긴 단계(변환 300초)보다 넉넉하다
RETRY_DELAY = "5 seconds"       # 짧은 S3 장애 동안 세 번을 한꺼번에 쓰지 않게 다음 선점을 미룬다
EXPORT_UPLOAD_MIN_LEASE = "1 minute"  # 출력 S3 업로드 진입 전 clock_timestamp() 기준 최소 남은 lease 여유


def render_export(snapshot: dict, *, target_version: str | None = None, catalog=None) -> bytes:
    """스냅샷 → 카탈로그 재검사 → `.shd` → 형식 확인과 값 대조 역읽기(T13 워커 부분)."""
    cat = catalog if catalog is not None else load_export_catalog()
    if target_version is not None and target_version != cat.lats_version:
        raise JobError("TARGET_VERSION_MISMATCH", f"지원하지 않는 LATS 버전: {target_version}")
    try:
        validate_snapshot_models(snapshot, cat)
        tree = build_tree(snapshot, **cat.build_kwargs(snapshot["outdoor"]["model"]))
        data = write_shd(tree)
    except JobError:
        raise
    except (SnapshotError, ValueError) as e:
        raise JobError("SHD_INVALID_SNAPSHOT", str(e)) from None
    try:
        back = read_shd(data)
    except ValueError as e:
        raise JobError("SHD_READBACK_MISMATCH", f"형식 확인 실패: {e}") from None
    try:
        verify_tree(tree, back)
    except ValueError as e:
        raise JobError("SHD_READBACK_MISMATCH", f"값 대조 실패: {e}") from None
    return data


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def reuse_key(source_sha256: str, parser_version: str, input_json: dict, ai_config: dict) -> str:
    """결과 재사용 키(DB 설계 4장 AI 설정과 재사용). P0는 기록만 하고 복사는 하지 않는다"""
    text = "\n".join((source_sha256, parser_version, canonical_json(input_json), canonical_json(ai_config)))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def suggest_inputs(analysis_id, doc, inp=None) -> dict | None:
    """A04 suggestedInputs. 제안은 선택 기능이라 실패해도 분석은 계속한다. 버그를 숨기지 않게 스택을 남긴다"""
    try:
        floor = floor_count_candidate(doc)
    except Exception:  # noqa: BLE001
        log.exception("analysis %s 층 수 후보 실패, 제안 없이 진행", analysis_id)
        return None
    result = {"floorCount": floor} if floor else {}
    try:
        result.update(cad_height_inputs.suggest(doc, inp or {}, floor))
    except Exception:
        log.exception("analysis %s 층고 후보 실패, 기존 제안으로 진행", analysis_id)
    return result or None


def ai_plan(ai_enabled: bool, role: str, module=None):
    """이 분석에서 role을 돌릴 (모듈, 배정). 동의가 없거나 모듈, 배정, 주 모델 키가 없으면 None이고 모델 호출은 0회다."""
    if not ai_enabled:
        return None
    try:
        module = module or (pipe_note_ai.MODULE if role == "L1_NOTE" else registry.discover().get(role))
        routing = Routing()
        # 재사용 키에 넣을 모델 이름까지 여기서 읽어 설정 오류가 이 try 안에서 나게 한다
        ready = module is not None and routing.ready(role) and bool(routing.model(routing.primary(role)))
        if role == "L1_NOTE":
            ready = ready and routing.verifier(role) is not None
    except Exception:  # noqa: BLE001 - 선택 기능인 AI의 설정 오류로 분석을 실패시키지 않는다
        log.exception("%s 준비 실패, AI 후보 없이 진행", role)
        return None
    if not ready:
        log.warning("AI를 켠 프로젝트지만 %s 모듈이나 주 모델 키가 없어 AI 후보 없이 진행", role)
        return None
    return module, routing


def investigation_routing(ai_enabled):
    if not ai_enabled:
        return None
    try:
        routing = Routing()
        return routing if routing.config.get("investigationEnabled") and routing.ready("INVESTIGATION") else None
    except Exception:
        log.exception("조사 설정을 읽지 못해 기존 분석을 진행함")
        return None


def storable(text: str) -> str:
    """모델 응답 글자에서 PostgreSQL jsonb가 받지 않는 NUL과 짝 없는 대리 문자를 뺀다."""
    return text.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")


def suggest_layer_roles(job: dict, layers: list[dict], module, routing, budget=None) -> dict | None:
    """L1 후보를 레이어 이름별로. 검사에 걸린 후보도 status HELD와 holdCode로 남겨 화면이 이유를 보이게 한다.
    작업 전체가 막힌 결과(pair_key 없음)는 레이어가 정해지지 않아 남기지 않는다. 실패해도 분석은 계속한다(suggest_inputs와 같다)."""
    try:
        doc = DocumentRef(id=job["document_id"], role="DRAWING", file_name=job["file_name"],
                          extension=Path(job["file_name"]).suffix.lstrip(".").lower())
        budget = budget if budget is not None else routing.budget()
        start_log, start_usd = len(budget.log), budget.usd
        ctx = WorkerContext(job["id"], layers, routing.limits("L1"))
        module, tasks = module.for_layers(ctx, doc)
        primary, verifier = routing.provider("L1"), routing.verifier_provider("L1")
        results = run_role(module, ctx, doc, primary, budget, verifier, tasks=tasks)
        try:
            if retry_tasks := module.evidence_retry_tasks(tasks, results, ctx):
                retried = run_role(module, ctx, doc, primary, budget, verifier, tasks=retry_tasks)
                retry_names = {name for task in retry_tasks for name in task.private["layers"]}
                retry_counts = Counter(r.pair_key for r in retried)
                repaired = {r.pair_key: r for r in retried if r.pair_key in retry_names and retry_counts[r.pair_key] == 1
                            and r.status == "PENDING" and r.hold_code is None and r.agreed is not False}
                for i, original in enumerate(results):
                    if (original.hold_code == "AI_NO_EVIDENCE" and (replacement := repaired.get(original.pair_key))
                            and {m: c.value for m, c in original.candidates.items()}
                            == {m: c.value for m, c in replacement.candidates.items()}):
                        results[i] = replacement
        except Exception:  # noqa: BLE001
            log.exception("analysis %s L1 근거 재확인 실패", job["id"])
    except Exception:  # noqa: BLE001
        layers[:] = [row.get("_original", row) for row in layers]
        log.exception("analysis %s L1 실패, 레이어 역할 후보 없이 진행", job["id"])
        return None
    # 후보 0건 응답도 호출은 남도록 예산의 호출 목록을 쓴다. 도면 글자와 응답 원문은 남기지 않는다(AI 설계 16장)
    log.info("analysis %s L1 호출 %s, $%.5f", job["id"], budget.log[start_log:], budget.usd - start_usd)
    out = {}
    seen = Counter(r.pair_key for r in results if r.pair_key is not None)
    confirmed = {r.pair_key for r in results if r.hold_code is None and (verifier is None or r.agreed is True)}
    sent_layers = {name: row for task in tasks for name, row in task.private["layers"].items()}
    for r in results:
        if r.pair_key is None or not r.candidates:
            continue
        model, c, hold = module.settle(r, routing.model(routing.primary("L1")))
        if seen[r.pair_key] > 1:                         # 한 응답에 같은 이름이 둘이면 어느 답도 고를 근거가 없다(엔진이 둘 다 보류)
            out[r.pair_key] = {"role": "UNKNOWN", "evidenceSamples": [], "status": "HELD", "reason": None,
                               "holdCode": "AI_OUT_OF_DOMAIN", "model": model, "promptVersion": module.prompt_version}
            continue
        role = c.value["role"]
        out[r.pair_key] = {
            "role": role if role in LAYER_ROLES else "UNKNOWN",   # 12종 밖 값은 도면 글자일 수 있어 남기지 않는다
            "evidenceSamples": [storable(s) for s in c.raw["evidence"]],
            "status": "HELD" if hold else "SURE" if c.raw.get("sure", True) else "UNSURE",
            "reason": storable(module.reason(c.raw) or "") or None, "holdCode": hold,
            "model": model, "promptVersion": module.prompt_version}
        if hold == "AI_DISAGREE":                        # 담당자가 고르도록 두 모델의 역할을 함께 남긴다
            out[r.pair_key]["disagreedRoles"] = [x.value["role"] for x in r.candidates.values() if x.value["role"] in LAYER_ROLES]
    for layer in layers:
        if candidate := out.get(layer["name"]):
            sent_layer = sent_layers.get(layer["name"], layer)
            if candidate["status"] != "HELD":
                hints = layer.get("cadEvidence", {})
                tables = hints.get("tables", {})
                if (candidate["role"] == "LEGEND_TABLE" and hints.get("equipmentHeaderKinds")
                        and not (tables.get("legendBlocks") or tables.get("legendTables"))):
                    candidate.update(status="HELD", holdCode="CAD_MIXED_LAYER",
                                     reason="장비 사양과 수량 항목이 있어 기호 대응표 여부를 확인해야 합니다")
                elif candidate["role"] in ("TITLE_BLOCK", "DEMOLITION") and layer_evidence.mixed_sheet_text(layer):
                    candidate.update(role="ANNOTATION", status="UNSURE",
                                     reason="신설 및 철거 제목과 장비 표기가 섞인 문자 레이어입니다")
                elif candidate["role"] == "UNIT_LABEL" and layer_evidence.repeated_control_detail(layer):
                    candidate.update(status="HELD", holdCode="AI_NO_EVIDENCE",
                                     reason="반복 제어 상세 그림의 실제 장비 여부를 확인해야 합니다")
                elif (candidate["role"] == "UNKNOWN" and layer["name"] in confirmed
                      and layer_evidence.plan_equipment_hint(layer)):
                    candidate.update(role="UNIT_LABEL", status="UNSURE", evidenceSamples=[],
                                     reason="신설 배관 평면도의 실내외기 형상 기록을 확인했습니다")
                elif (candidate["role"] == "UNKNOWN" and layer["name"] in confirmed
                      and layer_evidence.connected_fitting_hint(layer)):
                    candidate.update(role="BRANCH_FITTING", status="UNSURE", evidenceSamples=[],
                                     reason="분기관 종류와 냉매 계통 기록을 확인했습니다")
            recorded_role = None
            verified = False
            if layer_evidence.typed_unit_role(layer):
                recorded_role = "UNIT_LABEL"
                verified = layer_evidence.verified_unit_role(layer)
            elif layer_evidence.verified_refrigerant_role(layer):
                recorded_role, verified = "REFRIGERANT_PIPE", True
            elif layer_evidence.recorded_dvm_pipe_role(layer):
                recorded_role = "REFRIGERANT_PIPE"
            elif layer_evidence.recorded_riser_hole_role(layer):
                recorded_role = "UNKNOWN"
            if (seen[layer["name"]] == 1 and candidate["role"] != "DEMOLITION"
                    and "DEMOLITION" not in candidate.get("disagreedRoles", [])
                    and (candidate["status"] != "HELD" or verified and (
                          candidate["holdCode"] == "AI_DISAGREE" and not evidence_hold(candidate["evidenceSamples"], sent_layer) or
                          candidate["holdCode"] == "AI_NO_EVIDENCE" and not sent_layer["textSamples"]))
                    and recorded_role and (candidate["role"] != recorded_role or candidate["status"] != "SURE")):
                reason = {"UNIT_LABEL": "도면의 장비 종류 기록으로 판정했습니다",
                          "UNKNOWN": "도면에 기록된 입상 구멍입니다",
                          "REFRIGERANT_PIPE": "도면의 냉매 배관 기록으로 판정했습니다"}[recorded_role]
                samples = candidate["evidenceSamples"] if sent_layer["textSamples"] else []
                candidate.update(role=recorded_role, status="SURE", holdCode=None, evidenceSamples=samples, reason=reason)
                candidate.pop("disagreedRoles", None)
            hold_gas_pipe(layer, candidate)
    # 후보가 나온 레이어만 근거 검사에 쓴 예시를 저장한다. 내부 집계는 저장하지 않는다.
    layers[:] = [row.get("_original", row) for row in layers]
    samples = {name: row["textSamples"] for name, row in sent_layers.items() if name in out}
    for i, row in enumerate(layers):
        if row["name"] in samples:
            layers[i] = {**row, "textSamples": samples[row["name"]]}
    log.info("analysis %s L1 결과 %s, 레이어 %s", job["id"], dict(Counter(r.hold_code or r.status for r in results)),
             dict(Counter(c["status"] for c in out.values())))
    return out


def hold_gas_pipe(layer, candidate):
    """가스관 용도가 불분명하면 냉매 후보만 빼고 다른 역할은 남긴다."""
    alternatives = candidate.get("disagreedRoles", [])
    unknown_line = (candidate["role"] == "UNKNOWN" and candidate["status"] != "HELD"
                    and any(layer["entityCounts"].get(k) for k in LINE_TYPES))
    if not unknown_line and candidate["role"] != "REFRIGERANT_PIPE" and "REFRIGERANT_PIPE" not in alternatives:
        return
    warning = role_check.gas_pipe_warning(layer)
    if not warning:
        return
    if candidate["role"] == "REFRIGERANT_PIPE":
        candidate["role"] = "UNKNOWN"
    if alternatives:
        candidate["disagreedRoles"] = [role for role in alternatives if role != "REFRIGERANT_PIPE"]
    candidate.update(status="HELD", reason=warning)


def drop_unreached_pipe_layers(job_id: str, doc, candidates: dict, inp: dict, layers=()) -> None:
    """냉매 배관 후보 레이어 가운데 선이 실내기와 하나도 이어지지 않는 레이어(CAD_NO_INDOOR_LINK)와,
    다른 냉매 배관 레이어는 실외기까지 이어지는데 실외기에 하나도 닿지 않는 레이어(CAD_NO_OUTDOOR_LINK)를 보류 후보로 바꾼다.
    도면에 명시된 장비 이름표와 제어 상세를 먼저 확인하고 후보 역할로 확정 분석과 같은 계통을 미리 구성한다.
    보류 후보를 뺀 구성에서 실내기에 닿는 냉매 배관 레이어가 하나도 없으면 도면을 읽은 결과를 믿을 수 없다고 보고 바꾸지 않는다.
    바꿀 때는 보류 후보를 뺀 구성과 넣은 구성 어디에서도 닿지 않은 레이어만 고른다.
    실외기 쪽은 보류 후보를 뺀 구성에서 실외기에 닿는 레이어가 하나도 없으면(실외기 기호가 없는 도면) 기준이 없어 바꾸지 않고,
    실외기와 같은 계통 번호로 계통에 합쳐진 배관은 실외기 쪽으로 본다. 보류할 레이어가 걸친 떨어진 성분들의 실내기 수 합
    (실내기를 공유하는 성분은 한 번만 센다)이 실외기에 닿은 실내기 수보다 많으면 따로 그려진 본 계통일 수 있어 모두 바꾸지 않는다.
    미리 구성이 실패해도 원본에서 확인한 후보로 분석을 계속한다"""
    def build(skip_held: bool) -> dict:
        started = time.perf_counter()
        roles = role_check.selected_roles(layers, candidates, include_held=not skip_held)
        found = cad_graph.build(doc, roles, {**inp, "layerRoles": roles}, select_unconfirmed_plans=True)
        log.info("analysis %s 냉매 배관 미리 구성(보류 후보 %s) %.1f ms", job_id, "제외" if skip_held else "포함",
                 (time.perf_counter() - started) * 1000)
        return found

    try:
        titles = [row for row in layers if candidates.get(row["name"], {}).get("role") == "TITLE_BLOCK"]
        for name in layer_evidence.mixed_title_schedule_layers(doc, titles):
            candidates[name].update(role="UNKNOWN", status="HELD", holdCode=None, evidenceSamples=[],
                                    reason="표제란과 장비일람표 및 신설 평면의 글자가 한 레이어에 섞여 있습니다")
        for row in layers:
            candidate = candidates.get(row["name"])
            if (candidate and candidate["role"] in ("UNKNOWN", "ANNOTATION", "UNIT_LABEL", "REFRIGERANT_PIPE")
                    and (auxiliary := layer_evidence.auxiliary_reason(row))):
                status, reason = auxiliary
                if status == "UNSURE" and candidate["role"] not in ("UNKNOWN", "ANNOTATION"):
                    continue
                candidate.update(role="UNKNOWN", status=status, holdCode=None, evidenceSamples=[], reason=reason)
                candidate.pop("disagreedRoles", None)
        tag_layers = layer_evidence.equipment_tag_layers(doc, layers)
        for row in layers:
            name = row["name"]
            if (name in tag_layers and (candidate := candidates.get(name)) and candidate["status"] != "HELD"
                    and candidate["role"] != "DEMOLITION"
                    and "DEMOLITION" not in candidate.get("disagreedRoles", [])):
                direct = row.get("cadEvidence", {}).get("modelspaceCounts", {})
                status = "SURE" if set(direct) <= {"INSERT"} else "UNSURE"
                candidate.update(role="UNIT_LABEL", status=status, holdCode=None, evidenceSamples=[],
                                 reason="제조사 장비 이름표의 모델, 용량, 번호 또는 그 이름표에 붙은 속성입니다")
                candidate.pop("disagreedRoles", None)
        for name in layer_evidence.outside_unit_layers(layers):
            if (candidate := candidates.get(name)) and candidate["role"] == "UNIT_LABEL" and candidate["status"] != "HELD":
                candidate.update(role="UNKNOWN", status="HELD", holdCode=None, evidenceSamples=[],
                                 reason="이 장비들은 도면에 기록된 층 범위 밖에 있고 범위 안의 냉매 배관 연결에 포함되지 않습니다. 설치 범위를 확인해 주세요")
        for name in layer_evidence.control_detail_layers(doc, layers):
            if (candidate := candidates.get(name)) and candidate["role"] in ("UNKNOWN", "REFRIGERANT_PIPE"):
                candidate.update(role="UNKNOWN", status="SURE", holdCode=None, evidenceSamples=[],
                                 reason="제어기 상세 그림 안에만 있는 형상입니다")
                candidate.pop("disagreedRoles", None)
        for row in layers:
            candidate = candidates.get(row["name"])
            if (candidate and candidate["role"] in ("UNKNOWN", "ANNOTATION", "REFRIGERANT_PIPE")
                    and candidate["status"] != "HELD" and layer_evidence.drain_path_role(row)):
                candidate.update(role="DRAIN_PIPE", status="UNSURE", holdCode=None, evidenceSamples=[],
                                 reason="드레인 표기와 신설 평면의 배관 선 또는 제조사 드레인 기록을 확인했습니다")
                candidate.pop("disagreedRoles", None)
            if (candidate and candidate["role"] == "DEMOLITION" and candidate["status"] != "HELD"
                    and layer_evidence.auxiliary_area_layer(doc, row)):
                candidate.update(role="UNKNOWN", status="SURE", holdCode=None, evidenceSamples=[],
                                 reason="부대공사 평면에 있는 면적 문자와 공사 범위 도형입니다")
                candidate.pop("disagreedRoles", None)
            if not candidate or candidate["status"] != "SURE":
                continue
            if candidate["role"] == "DEMOLITION" and layer_evidence.unrelated_demolition(row):
                candidate.update(role="UNKNOWN", status="HELD", holdCode=None,
                                 reason="철거 문구에서 다른 설비가 확인됩니다. 냉난방 설비의 철거 범위를 확인해 주세요")
            elif candidate["role"] == "REFRIGERANT_PIPE" and layer_evidence.pipe_specification_layer(row):
                candidate.update(status="UNSURE", reason="관경과 두께 문자가 확인됩니다. 신설 평면의 배관인지 관경 표기나 규격표인지 확인해 주세요")
        strict = build(True)
        full = build(False) if any(c["status"] == "HELD" and c["role"] != "UNKNOWN" for c in candidates.values()) else strict
        for check in (role_check.recover_candidates, role_check.recover_contextual_pipes,
                      role_check.recover_partial_candidates, role_check.recover_visible_units,
                      role_check.recover_equipment_text):
            if not layers or strict.get("planFrames") != full.get("planFrames"):
                break
            recovery = check(doc, layers, inp, strict, candidates)
            if recovery:
                strict, changes = recovery
                for name, change in changes.items():
                    candidates[name].update(change)
                    candidates[name].pop("disagreedRoles", None)
                full = build(False) if any(c["status"] == "HELD" and c["role"] != "UNKNOWN" for c in candidates.values()) else strict
    except Exception:  # noqa: BLE001 - 후보 정리는 선택 기능이라 실패해도 분석은 계속한다
        log.warning("analysis %s 냉매 배관 미리 구성 실패, 확인한 후보로 진행", job_id, exc_info=True)
        return
    if strict.get("planFrames") != full.get("planFrames"):
        log.info("analysis %s 보류 후보에 따라 평면도 범위가 달라져 배관 역할 보류 검사를 건너뜀", job_id)
        return
    indoor = set(strict["indoorPipeLayers"])
    evidence = {row["name"]: row for row in layers}
    recorded = any(row["name"].casefold() in indoor and row.get("cadEvidence", {}).get("paths", {}).get("linkedRefrigerant")
                   for row in layers)
    pipes = {n for n, c in candidates.items() if c["role"] == "REFRIGERANT_PIPE"}
    changed = sorted(n for n in pipes if candidates[n]["status"] != "HELD" and n.casefold() not in set(full["indoorPipeLayers"]) | indoor) \
        if any(n.casefold() in indoor for n in pipes) else []
    for name in changed:
        row = evidence.get(name, {})
        hints = row.get("cadEvidence", {})
        try:
            diagram_reason = role_check.pipe_diagram_context(doc, row, strict) if row else None
        except (ValueError, TypeError, AttributeError, KeyError):
            log.warning("analysis %s 계통도 배관 근거를 확인하지 못함", job_id, exc_info=True)
            diagram_reason = None
        if diagram_reason:
            candidates[name].update(status="UNSURE", holdCode=None, reason=diagram_reason)
        elif (recorded and hints.get("modelspaceCounts") and not hints.get("sheetPaths", {}).get("newPlan")
                and not hints.get("paths") and not row.get("textSamples")):
            candidates[name].update(role="UNKNOWN", status="HELD", holdCode="CAD_NO_INDOOR_LINK",
                                    reason="다른 배관의 장비 연결 기록을 확인했습니다. 이 레이어의 선은 그 계통에 닿지 않고 자체 연결 기록도 없습니다. "
                                           "분리된 배관인지 확인해 주세요")
        else:
            candidates[name].update(status="HELD", holdCode="CAD_NO_INDOOR_LINK",
                                    reason="AI 후보는 냉매 배관이지만 이 레이어의 선은 실내기와 하나도 이어지지 않습니다")
    log.info("analysis %s 보류로 바꾼 냉매 배관 레이어 %s", job_id, [n for n in changed if candidates[n]["status"] == "HELD"])
    outdoor = {n.casefold() for n in strict.get("outdoorPipeLayers", ())}
    if not outdoor:
        return
    seen = outdoor | {n.casefold() for n in full.get("outdoorPipeLayers", ())}
    counts = strict.get("pipeLayerIndoors", {})
    reached = max((counts.get(n, {}).get("outdoor", 0) for n in outdoor), default=0)
    held = {n: counts.get(n.casefold(), {}).get("other", 0) for n in sorted(pipes)
            if candidates[n]["status"] != "HELD" and n.casefold() not in seen}
    held = {n: k for n, k in held.items() if k >= 1}
    layers = {n.casefold() for n in held}
    # 실내기를 공유하는 성분은 레이어마다 세면 중복되므로 성분마다 한 번만 합친다
    total = sum(g["indoors"] for g in strict.get("detachedPipeGroups", ()) if layers & set(g["layers"]))
    changed = []
    for name, n in (held.items() if total <= reached else ()):
        candidates[name].update(status="HELD", holdCode="CAD_NO_OUTDOOR_LINK",
                                reason=f"AI 후보는 냉매 배관이지만 이 레이어의 선은 실외기에 하나도 닿지 않습니다(실내기 {n}대). "
                                       "같은 도면의 다른 냉매 배관 레이어는 실외기까지 이어집니다. 옛 도면이나 철거 도면일 수 있고, "
                                       "실외기가 다른 시트에 있거나 배관이 끊긴 정상 레이어일 수도 있습니다. 확인 뒤 냉매 배관으로 되돌릴 수 있습니다")
        changed.append(name)
    log.info("analysis %s 실외기에 닿지 않아 보류로 바꾼 냉매 배관 레이어 %s", job_id, changed)


MIXED_LINES_MIN = 1000      # 선이 이만큼이면 비율과 상관없이 표와 도면 본문이 섞인 레이어로 본다(정상 기호표는 선 733개 이하)
MIXED_RATIO_MIN = 0.8       # 선이 거의 전부인 레이어는 선이 적어도 도면 본문으로 본다
MIXED_RATIO_LINES_MIN = 100  # 비율 기준은 선이 이만큼 이상일 때만 쓴다(작은 표는 비율이 흔들린다)


def hold_mixed_legend_layers(job_id: str, layers: list[dict], candidates: dict) -> None:
    """기호표 후보(SURE, UNSURE) 레이어에 선이 많으면 표와 도면 본문이 섞인 레이어로 보고 보류 후보로 바꾼다.
    기호표로 두면 계통 구성이 그 레이어의 관경, 모델명 표기를 쓰지 않는다. 이유와 근거는 그대로 둔다.
    이미 보류인 후보는 보류 코드와 갈린 역할(disagreedRoles)을 지키려고 건드리지 않는다. 검사가 실패해도 후보는 그대로 두고 분석은 계속한다"""
    try:
        counts = {la["name"].casefold(): la["entityCounts"] for la in layers}
        changed = []
        for name, c in candidates.items():
            if c["role"] != "LEGEND_TABLE" or c["status"] == "HELD" or (entity := counts.get(name.casefold())) is None:
                continue
            lines, total = sum(entity.get(k, 0) for k in LINE_TYPES), sum(entity.values())
            if total and (lines >= MIXED_LINES_MIN or (lines / total >= MIXED_RATIO_MIN and lines >= MIXED_RATIO_LINES_MIN)):
                changed.append(name)
    except Exception:  # noqa: BLE001 - 후보 정리는 선택 기능이라 실패해도 분석은 계속한다
        log.warning("analysis %s 섞인 레이어 검사 실패, 후보 그대로 진행", job_id, exc_info=True)
        return
    for name in changed:
        candidates[name].update(status="HELD", holdCode="CAD_MIXED_LAYER")
    log.info("analysis %s 섞인 레이어로 보류한 기호표 후보 %d개 %s", job_id, len(changed), sorted(changed))


def suggest_types(job: dict, texts: list[str], module, routing, budget=None) -> dict:
    """L4: 도면의 실내기 형식 글자 → (카탈로그 형식 이름들, 두 모델이 같은지). 답이 다르면 둘 다 낸다(D-078).
    모델 하나로 돌렸으면 같은지는 None이다. 실패해도 분석은 계속한다."""
    try:
        doc = DocumentRef(id=job["document_id"], role="DRAWING", file_name=job["file_name"],
                          extension=Path(job["file_name"]).suffix.lstrip(".").lower())
        budget = budget if budget is not None else routing.budget()
        start_log, start_usd = len(budget.log), budget.usd
        module = type(module)(texts, model_match.indoor_types())
        results = run_role(module, WorkerContext(job["id"], [], routing.limits("L4")), doc,
                           routing.provider("L4"), budget, routing.verifier_provider("L4"))
    except Exception:  # noqa: BLE001
        log.exception("analysis %s L4 실패, 형식 후보 없이 진행", job["id"])
        return {}
    log.info("analysis %s L4 호출 %s, $%.5f, 결과 %s", job["id"], budget.log[start_log:], budget.usd - start_usd,
             dict(Counter(r.hold_code or r.status for r in results)))
    out = {}
    for r in results:
        if r.hold_code in (None, "AI_DISAGREE"):
            names = dict.fromkeys(c.value["type"] for c in r.candidates.values() if c.value["type"] in module.types)
            if names:
                out[r.pair_key] = list(names), r.agreed
    return out


def suggest_pipe_notes(job, notes, plan, budget, checkpoint):
    if not any(n["kind"] == "UNKNOWN" and n["status"] == "HELD" for n in notes):
        return
    if not plan:
        for note in notes:
            if note["kind"] == "UNKNOWN" and note["status"] == "HELD":
                note["holdCode"] = "AI_DISABLED" if not job["ai_enabled"] else "AI_NO_RESPONSE"
        return
    _, routing = plan
    results = []
    try:
        verifier = routing.verifier_provider("L1_NOTE")
        if verifier is not None:
            doc = DocumentRef(id=job["document_id"], role="DRAWING", file_name=job["file_name"],
                              extension=Path(job["file_name"]).suffix.lstrip(".").lower())
            module = pipe_note_ai.PipeNoteModule(notes)
            start_log, start_usd = len(budget.log), budget.usd
            results = run_role(module, WorkerContext(job["id"], [], routing.limits("L1_NOTE")), doc,
                               routing.provider("L1_NOTE"), budget, verifier, checkpoint=checkpoint)
            log.info("analysis %s L1 문구 호출 %s, $%.5f", job["id"], budget.log[start_log:], budget.usd - start_usd)
    except analysis_docs.AnalysisLeaseLost:
        raise
    except Exception:
        log.exception("analysis %s 배관 문구 판독 실패, 해당 문구만 보류", job["id"])
    pipe_note_ai.apply_results(notes, results)


def fit_models(job: dict, graph: dict, plan, budget=None) -> None:
    """S9: 장비 검토 항목에 도면 용량과 LG 모델 후보를 넣는다. 모델은 담당자가 고르므로 model 값은 바꾸지 않는다."""
    units = []
    for item in (i for s in graph["systems"] for i in s["items"]):
        v = item["original"]
        if v["valueType"] == "EQUIPMENT":
            handle = (item.get("evidence") or {}).get("handle")
            row = graph.get("planEquipment", {}).get(handle)
            fit = model_match.for_unit(v["elementKind"], v["model"], graph["schedule"], plan_row=row)
            if not v["model"] and row and row.model:
                v["model"] = row.model
            if "row" not in fit:
                v["requirements"] = {"ambiguous": True}
            row = fit.get("row")
            if row:
                v["requirements"] = {"heatingKw": row.heating_kw, "powerSupply": row.power_supply,
                                     "refrigerant": row.refrigerant, "ambiguous": row.ambiguous}
            info = graph.get("documentEquipment", {}).get(handle)
            if graph.get("documentHold"):
                info = info or {"notes": [], "refs": []}
                info["hold"] = True
                info["notes"].append(graph["documentHold"])
            if info:
                req = v.setdefault("requirements", {"ambiguous": False})
                req["documentNotes"] = info["notes"]
                item["documentRefs"] = info["refs"]
                req["modelConflict"] = bool(info.get("modelConflict"))
                if req["modelConflict"]:
                    fit["candidates"] = []
                    alternatives = list(info.get("conflictModels", {}).values())
                    if not v["model"] and info.get("model"):
                        alternatives.insert(0, info["model"])
                    if len(alternatives) == 1:
                        req["documentModel"] = alternatives[0]
                    else:
                        for name in alternatives:
                            fit["candidates"].extend(model_match.candidates(v["elementKind"], None, None, model=name))
                elif info.get("hold"):
                    fit["candidates"] = [c for c in fit["candidates"] if v["model"] and c["reason"] == "EXACT_MODEL"]
                elif specified := info.get("model"):
                    req["documentModel"] = specified
                    if not v["model"]:
                        fit["candidates"] = model_match.candidates(v["elementKind"], None, fit["capacityKw"], model=specified)
            # 같은 형식 글자를 쓰더라도 실외기와 모델이 정해진 실내기는 AI에 묻지 않는다
            ask = fit["typeText"] and fit["candidates"] and all(c["reason"] == "TYPE_UNKNOWN" for c in fit["candidates"])
            units.append((v, fit, ask, row, info))
    unknown = sorted({fit["typeText"] for _, fit, ask, _, _ in units if ask})
    options = {"budget": budget} if budget is not None else {}
    types = suggest_types(job, unknown, *plan, **options) if plan and unknown else {}
    for v, fit, ask, row, info in units:
        models = fit["candidates"]
        if ask and (found := types.get(normalize_text(fit["typeText"]))):
            names, agreed = found
            # 고른 형식에 맞는 용량이 없으면 다른 형식을 대신 내지 않고 비운다
            models = [c | {"aiType": name, "aiAgreed": agreed} for name in names
                      for c in model_match.candidates(v["elementKind"], name, fit["capacityKw"], requirements=row)]
        if info and info.get("limits") and not v["model"]:
            models = [c for c in models if doc_equipment.meets_limits(info, c.get("coolingKw"))]
        v.update(capacityKw=fit["capacityKw"], typeText=fit["typeText"], modelCandidates=models)


# 역할을 정하기 전 첫 분석은 고정 계통을 그대로 둔다. 출력 골격 경로가 아직 이것을 쓴다(PR 14, 15에서 바꿈)
SKELETON_GRAPH = {"systems": [{"key": skeleton.SYSTEM_KEY, "graph": skeleton.SNAPSHOT, "items": []}], "items": []}


def upload_background(storage, analysis_id, attempt, doc, roles, mm_per_unit, frames=(), diagram_frames=()) -> str | None:
    """건축 배경과 방 이름을 실행 번호가 붙은 키에 올리고 그 키를 돌려준다. 오래된 실행이 올린 파일은 어디에도 가리키지 않는다.
    만들지 못하거나 올리지 못해도 분석은 이어 간다(경고만 남김)"""
    started = time.perf_counter()
    try:
        background = cad_background.build(doc, roles, mm_per_unit, frames, diagram_frames)
        if background is None:
            return None
        data = cad_background.to_json(background)
        key = f"analyses/{analysis_id}/background-{attempt}.json"
        storage.upload(key, data)
    except cad_background.BackgroundLimit as e:
        log.warning("analysis %s 배경 없이 진행: %s", analysis_id, e)
        return None
    except Exception:  # noqa: BLE001 - 배경은 선택 기능이라 실패해도 계통은 저장한다
        log.warning("analysis %s 배경 실패, 배경 없이 진행", analysis_id, exc_info=True)
        return None
    log.info("analysis %s 배경 선 %d, 방 %d, %d바이트 %.1f ms", analysis_id, len(background["polylines"]),
             len(background["rooms"]), len(data), (time.perf_counter() - started) * 1000)
    return key


def handle_analysis(db, storage, job: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        # 원본 이름(한글, 공백)은 변환 도구에 넘기지 않는다
        src = Path(tmp) / ("input" + Path(job["object_key"]).suffix.lower())
        storage.download(job["object_key"], src)
        started = time.perf_counter()
        with src.open("rb") as f:
            sha = hashlib.file_digest(f, "sha256").hexdigest()
        log.info("analysis %s 원본 SHA-256 %d바이트 %.1f ms", job["id"], src.stat().st_size,
                 (time.perf_counter() - started) * 1000)
        inp = job["input_json"] or {}
        roles = inp.get("layerRoles")       # 키가 있고 null이 아니면 역할 확정 분석이다(빈 객체 포함)
        # 첫 분석은 레이어 역할(L1), 역할 확정 분석은 장비 형식(L4)을 구한다.
        ai_role = "L1" if roles is None else "L4"
        plan = ai_plan(job["ai_enabled"], ai_role)
        note_plan = ai_plan(job["ai_enabled"], "L1_NOTE") if roles is not None else None
        investigation = investigation_routing(job["ai_enabled"])
        selected, documents = analysis_docs.select_documents(db, job, roles is None)
        doc_plans = {role: prepared for role in sorted({analysis_docs.ROLE_BY_DOCUMENT[row["role"]] for row in selected
                                                       if not analysis_docs.pdf_boq(row)})
                     if (prepared := ai_plan(True, role)) is not None}
        if "L2" in doc_plans and (e1 := ai_plan(True, "E1", sheet_kind.MODULE)) is not None:
            doc_plans["E1"] = e1      # E1 모듈은 L2 패키지 안이라 registry가 찾지 않는다
        ai_config = {"aiEnabled": job["ai_enabled"]}
        if investigation:
            ai_config["investigation"] = {"model": investigation.model(investigation.primary("INVESTIGATION")),
                                          "version": cad_investigation.VERSION,
                                          "effort": investigation.config["roles"]["INVESTIGATION"].get("effort")}
        plans = ({ai_role: plan} if plan else {}) | doc_plans | ({"L1_NOTE": note_plan} if note_plan else {})
        for role, (module, routing) in plans.items():
            ai_config[role] = {"model": routing.model(routing.primary(role)), "promptVersion": module.prompt_version,
                               "effort": routing.config["roles"][role].get("effort")}
            if verifier := routing.verifier(role):
                ai_config[role]["verifier"] = {"model": routing.model(verifier),
                                               "effort": routing.config["roles"][role].get("verifierEffort")}
        key = reuse_key(sha, PARSER_VERSION, job["input_json"], ai_config)
        if not db.record_source(job["id"], job["attempt"], job["document_id"], sha, PARSER_VERSION, ai_config, key):
            log.warning("analysis %s 실행 %d은 오래된 실행이라 멈춤", job["id"], job["attempt"])
            return
        doc = read_dxf(to_dxf(src, Path(tmp)))     # 변환 300초가 lease 10분 안에 끝난다
        check_roles = role_check.eligible(inp)
        layers = layer_summary(doc, equipment=(roles is None and plan is not None) or check_roles)
        if (roles is None and plan is not None) or check_roles:
            try:
                layers = layer_evidence.enrich_layers(doc, layers)
            except Exception:
                log.exception("analysis %s L1 도면 보조 근거 판독 실패, 기존 요약으로 진행", job["id"])
        document_layers = [row.get("_original", row) for row in layers]
        if not sum(sum(l["entityCounts"].values()) for l in layers):
            raise JobError("DXF_READ_FAILED", "도면에서 읽은 개체가 0개")
        suggested = suggest_inputs(job["id"], doc, inp)
        graph = SKELETON_GRAPH
        if roles is not None:
            started = time.perf_counter()
            bounds_cache = {} if check_roles or investigation else None
            graph = cad_graph.build(doc, roles, inp, collect_units=bool(selected), bounds_cache=bounds_cache,
                                    collect_pipe_notes=True)
            graph_seconds = time.perf_counter() - started
            log.info("analysis %s 계통 %s %.1f ms", job["id"], graph["stats"], graph_seconds * 1000)

        def checkpoint():
            if not db.extend_lease(job["id"], job["attempt"]):
                raise analysis_docs.AnalysisLeaseLost

        candidates = None
        try:
            if roles is not None:
                if change := role_check.suggest(doc, layers, inp, graph, checkpoint, bounds_cache=bounds_cache):
                    suggested = {**(suggested or {}), "layerChange": change}
                if not investigation:
                    bounds_cache = None
                layers = document_layers
            docs = analysis_docs.download_documents(storage, selected, doc_plans, documents, Path(tmp), checkpoint, job["id"])
            budget = None
            if plan or note_plan or (docs and doc_plans) or investigation:
                checkpoint()  # CAD와 다운로드 뒤부터 해당 분석의 모델 예산과 lease를 계산한다.
                budget_routing = (plan or note_plan or next(iter(doc_plans.values()), (None, investigation)))[1]
                budget = budget_routing.budget()
            if roles is None and plan:
                evidence_layers = layers.copy()
                candidates = suggest_layer_roles(job, layers, *plan, budget=budget)
                if candidates:
                    hold_mixed_legend_layers(job["id"], layers, candidates)    # 냉매 배관 미리 구성이 섞인 레이어를 기호표로 읽지 않게 먼저 한다
                    drop_unreached_pipe_layers(job["id"], doc, candidates, inp, evidence_layers)
            if docs:
                start_log, start_usd = (len(budget.log), budget.usd) if budget else (0, 0)
                analysis_docs.compare_documents(job, document_layers, graph, docs, doc_plans, budget, checkpoint,
                                                roles is None, documents)
                if budget:
                    log.info("analysis %s 문서 AI 호출 %s, $%.5f", job["id"], budget.log[start_log:], budget.usd - start_usd)
                checkpoint()
            if roles is not None:
                if documents and not docs and (documents["optionalDocFailed"] or documents["items"]):
                    analysis_docs.hold_unread(graph)
                try:
                    options = {"budget": budget} if budget is not None else {}
                    fit_models(job, graph, plan, **options)
                except Exception:  # noqa: BLE001 - 모델 후보는 선택 기능이라 실패해도 계통은 저장한다
                    log.exception("analysis %s LG 모델 후보 실패, 후보 없이 진행", job["id"])
                notes = graph.get("pipeNotes", [])
                suggest_pipe_notes(job, notes, note_plan, budget, checkpoint)
                for note in notes:
                    note.pop("nearby", None)
            if investigation and budget and not budget.over():
                try:
                    if roles is None and candidates:
                        agent = cad_investigation.LayerInvestigation(doc, evidence_layers, inp, candidates, budget, checkpoint)
                    elif roles is not None:
                        agent = cad_investigation.LinkInvestigation(doc, inp, graph, budget, checkpoint, bounds_cache=bounds_cache,
                                                                    build_seconds=graph_seconds)
                    else:
                        agent = None
                    if agent and agent.targets:
                        report = agent.run(investigation.provider("INVESTIGATION"))
                        suggested = {**(suggested or {}), "investigation": report}
                except analysis_docs.AnalysisLeaseLost:
                    raise
                except Exception:
                    log.exception("analysis %s 미확정 정보 조사 실패, 기존 분석을 저장함", job["id"])
        except analysis_docs.AnalysisLeaseLost:
            log.warning("analysis %s 실행 %d은 오래된 실행이라 문서 또는 AI 단계에서 멈춤", job["id"], job["attempt"])
            return
    options = {"documents": documents} if documents is not None else {}
    if roles is not None and (key := upload_background(storage, job["id"], job["attempt"], doc, roles,
                                                      graph.get("mmPerUnit"), graph.get("backgroundFrames", graph.get("planFrames", ())),
                                                      graph.get("diagramFrames", ()))):
        options["background"] = key
    if not db.finish_analysis(job["id"], job["attempt"], layers, suggested, graph, candidates, roles, **options):
        log.warning("analysis %s 실행 %d은 오래된 실행이라 저장하지 않음", job["id"], job["attempt"])


def handle_export(db, storage, job: dict) -> None:
    if job["format"] != "SHD":
        raise JobError("UNSUPPORTED_EXPORT_FORMAT", f"지원하지 않는 출력 형식: {job['format']}")
    data = render_export(job["snapshot_json"], target_version=job.get("target_version"))
    key = f"exports/{job['id']}/attempt-{job['attempt']}.shd"
    sha = hashlib.sha256(data).hexdigest()
    if not db.finish_export(job["id"], job["attempt"], key, sha, MODULE_VERSION, lambda: storage.upload(key, data)):
        log.warning("export_run %s 실행 %d은 오래된 실행이거나 남은 lease가 부족해 저장하지 않음", job["id"], job["attempt"])


def run_once(db, storage) -> bool:
    """시도를 다 쓴 분석과 출력을 정리하고 두 큐에서 각각 최대 한 건씩 처리한다. 작업이 있었으면 True. 분석이 몰려도 출력이 밀리지 않는다.

    결정적 실패(JobError)는 다시 돌려도 같으니 바로 FAILED, 그 밖의 예외는 lease를 5초 뒤로 당겨 다시 돌린다(D-056).
    선점 커밋 뒤 DB 연결이 끊겨 실패 기록도 못 하면 lease가 지난 뒤 다시 선점된다.
    """
    db.expire_analyses()
    db.expire_exports()
    worked = False
    job = db.claim_analysis()
    if job is not None:
        worked = True
        try:
            handle_analysis(db, storage, job)
            log.info("analysis %s 실행 %d 끝", job["id"], job["attempt"])
        except JobError as e:
            log.exception("analysis %s 실행 %d 실패 (%s)", job["id"], job["attempt"], e.code)
            db.fail_analysis(job["id"], job["attempt"], e.code)
        except Exception:  # noqa: BLE001 - 어떤 실패든 행을 lease 끝까지 묶어 두지 않는다
            log.exception("analysis %s 실행 %d 실패, 다시 돌림 (WORKER_ERROR)", job["id"], job["attempt"])
            db.release_analysis(job["id"], job["attempt"], "WORKER_ERROR")
    job = db.claim_export()
    if job is not None:
        worked = True
        try:
            handle_export(db, storage, job)
            log.info("export_run %s 실행 %d 끝", job["id"], job["attempt"])
        except JobError as e:
            log.exception("export_run %s 실행 %d 실패 (%s): %s", job["id"], job["attempt"], e.code, e)
            db.fail_export(job["id"], job["attempt"], e.code)
        except Exception:  # noqa: BLE001 - 어떤 실패든 행을 lease 끝까지 묶어 두지 않는다
            log.exception("export_run %s 실행 %d 실패, 다시 돌림 (WORKER_ERROR)", job["id"], job["attempt"])
            db.release_export(job["id"], job["attempt"], "WORKER_ERROR")
    return worked


class Db:
    """psycopg 연결 하나. 선점은 바로 커밋해 잠금을 오래 잡지 않는다.

    접속 문자열이 비어 있으면 libpq가 PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD를 읽는다."""

    def __init__(self, conninfo: str = ""):
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(conninfo, row_factory=dict_row)

    def _claim(self, sql: str) -> dict | None:
        with self.conn.transaction():
            return self.conn.execute(sql).fetchone()

    # lease가 없는 RUNNING은 PR 10 전 워커가 잡다 멈춘 행이다. 지난 lease와 같이 본다
    EXPIRED = "state = 'RUNNING' AND (lease_until IS NULL OR lease_until <= now())"

    def expire_analyses(self) -> None:
        """시도 소진 정리(DLQ 대체). 다른 트랜잭션이 잡은 행은 기다리지 않고 다음 루프로 넘긴다"""
        with self.conn.transaction():
            self.conn.execute(f"""
                UPDATE analysis SET state = 'FAILED', error_code = COALESCE(error_code, 'RETRY_EXHAUSTED'),
                       lease_until = NULL, finished_at = now()
                WHERE id IN (SELECT id FROM analysis WHERE {self.EXPIRED} AND attempt_no >= {MAX_ATTEMPTS}
                             FOR UPDATE SKIP LOCKED)""")

    def expire_exports(self) -> None:
        """출력 시도 소진 정리(DLQ 대체). 잠긴 행은 건너뛰어 다음 루프에서 정리한다"""
        with self.conn.transaction():
            self.conn.execute(f"""
                UPDATE export_run SET state = 'FAILED', error_code = COALESCE(error_code, 'RETRY_EXHAUSTED'),
                       lease_until = NULL, finished_at = now()
                WHERE id IN (SELECT id FROM export_run WHERE {self.EXPIRED} AND attempt_no >= {MAX_ATTEMPTS}
                             FOR UPDATE SKIP LOCKED)""")

    CLAIM_ANALYSIS = f"""
        UPDATE analysis a SET state = 'RUNNING', attempt_no = a.attempt_no + 1,
               lease_until = now() + interval '{LEASE}', started_at = now()
        FROM document d, project p
        WHERE a.id = (SELECT id FROM analysis
                      WHERE (state = 'QUEUED' OR {EXPIRED}) AND attempt_no < {MAX_ATTEMPTS}
                      ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
          AND d.id = a.drawing_id AND p.id = a.project_id
        RETURNING a.id, a.attempt_no AS attempt, d.id AS document_id, d.object_key, d.file_name, a.input_json,
                  p.ai_enabled, a.project_id"""

    def claim_analysis(self) -> dict | None:
        return self._claim(self.CLAIM_ANALYSIS)

    def selected_documents(self, project_id, ids):
        with self.conn.transaction():
            return self.conn.execute("""SELECT id, role, file_name, object_key, scope_json
                                     FROM document WHERE project_id = %s AND id = ANY(%s) ORDER BY role, id""",
                                     (project_id, ids)).fetchall()

    def _own(self, analysis_id, attempt, assignments: str, params: tuple = (), *, live=False) -> bool:
        """같은 실행 번호이고 RUNNING일 때만 analysis를 고친다. 트랜잭션 안의 첫 문장으로 불러 analysis를 먼저 잠근다"""
        lease = " AND lease_until > clock_timestamp()" if live else ""
        cur = self.conn.execute(f"UPDATE analysis SET {assignments} WHERE id = %s AND attempt_no = %s AND state = 'RUNNING'{lease}",
                                (*params, analysis_id, attempt))
        return cur.rowcount == 1

    def extend_lease(self, analysis_id, attempt) -> bool:
        """같은 실행 번호이고 RUNNING일 때만 lease를 지금부터 다시 잡는다. 오래된 실행이면 False"""
        with self.conn.transaction():
            return self._own(analysis_id, attempt, f"lease_until = clock_timestamp() + interval '{LEASE}'", live=True)

    def record_source(self, analysis_id, attempt, document_id, sha256, parser_version, ai_config, reuse) -> bool:
        """원본 해시, 파서 버전, AI 설정, 재사용 키. 문서에 다른 해시가 이미 있으면 되돌리고 SOURCE_CHANGED"""
        with self.conn.transaction():
            if not self._own(analysis_id, attempt, "parser_version = %s, ai_config_json = %s, reuse_key = %s",
                             (parser_version, json.dumps(ai_config), reuse)):
                return False
            stored = self.conn.execute("UPDATE document SET sha256 = COALESCE(sha256, %s) WHERE id = %s RETURNING sha256",
                                       (sha256, document_id)).fetchone()
            if stored is None or stored["sha256"] != sha256:
                raise JobError("SOURCE_CHANGED", "등록 뒤 원본 파일이 바뀜")
        return True

    CLAIM_EXPORT = f"""
        UPDATE export_run SET state = 'RUNNING', attempt_no = attempt_no + 1,
               lease_until = now() + interval '{LEASE}', started_at = now()
        WHERE id = (SELECT id FROM export_run
                    WHERE (state = 'QUEUED' OR {EXPIRED}) AND attempt_no < {MAX_ATTEMPTS}
                    ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
        RETURNING id, attempt_no AS attempt, format, target_version, snapshot_json"""

    def claim_export(self) -> dict | None:
        return self._claim(self.CLAIM_EXPORT)

    def _own_export(self, export_id, attempt, assignments: str, params: tuple = ()) -> bool:
        """같은 실행 번호이고 RUNNING일 때만 export_run을 고친다."""
        cur = self.conn.execute(f"UPDATE export_run SET {assignments} WHERE id = %s AND attempt_no = %s AND state = 'RUNNING'",
                                (*params, export_id, attempt))
        return cur.rowcount == 1

    def finish_analysis(self, analysis_id, attempt, layers, suggested, graph, candidates=None, roles=None, *, documents=None,
                        background=None) -> bool:
        """정상 완료. 레이어, 계통(graph: cad_graph.build 결과 모양), 검토 항목을 한 트랜잭션에 쓴다.
        앞선 시도가 남긴 error_code를 지운다. 오래된 실행이면 아무것도 쓰지 않고 False.

        제안과 L1 후보(candidates: 레이어 이름 → 후보)가 없으면 JSON null이 아니라 SQL NULL을 쓴다.
        역할(role)은 담당자가 확정한 roles만 쓴다(G7). 역할 확정 분석의 stage는 NULL이다(웹은 검토 단계로 본다)"""
        candidates = candidates or {}
        optional_error = "OPTIONAL_DOC_FAILED" if documents and documents["optionalDocFailed"] else None
        role_of = {name.casefold(): role for name, role in (roles or {}).items() if role in LAYER_ROLES}
        stats = graph.get("stats") or {}
        topology_meta = None if roles is None else {
            "unmatchedLinkHints": int(stats.get("unmatchedLinkHints", 0)),
            "unmatchedUnitHints": int(stats.get("unmatchedUnitHints", 0)),
        }
        if topology_meta and background:
            topology_meta["background"] = background       # 파일을 올린 뒤에만 키를 적는다. A04의 hasBackground가 이 값이다
        if topology_meta and graph.get("pipeNotes"):
            topology_meta["pipeNotes"] = graph["pipeNotes"]
        with self.conn.transaction():
            if not self._own(analysis_id, attempt, """state = 'REVIEW', stage = %s, lease_until = NULL,
                             finished_at = now(), error_code = %s, suggested_inputs_json = %s,
                             topology_meta_json = %s""",
                             ("LAYER_ROLES" if roles is None else None, optional_error,
                              suggested and json.dumps(suggested, ensure_ascii=False),
                              topology_meta and json.dumps(topology_meta, ensure_ascii=False)), live=True):
                return False
            items = [(None, item) for item in graph["items"]]
            refs = {}                              # 같은 문서의 같은 위치를 가리키는 항목은 근거 행을 함께 쓴다.

            def ref_id(ref):
                doc_id = None if ref["kind"] == "CAD" else ref["documentId"]
                key = (doc_id, ref["kind"], canonical_json(ref["location"]))
                if key not in refs:
                    refs[key] = uuid.uuid4()
                return refs[key]

            with self.conn.cursor() as cur:
                cur.executemany("""
                    INSERT INTO drawing_layer (analysis_id, layer_name, entity_counts, text_samples, role, ai_candidates)
                    VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                    [(analysis_id, l["name"], json.dumps(l["entityCounts"]), json.dumps(l["textSamples"], ensure_ascii=False),
                      role_of.get(l["name"].casefold()),
                      (c := candidates.get(l["name"])) and json.dumps(c, ensure_ascii=False))
                     for l in layers])
                for system in graph["systems"]:
                    system_id = uuid.uuid4()       # 검토 항목이 같은 id로 계통을 가리킨다. 키 중복은 cad_graph가 막는다
                    cur.execute("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (%s, %s, %s, %s)",
                                (system_id, analysis_id, system["key"], json.dumps(system["graph"], ensure_ascii=False)))
                    items += [(system_id, item) for item in system["items"]]
                review_rows = []
                for system_id, item in items:
                    ref = item["evidence"]
                    ids = [str(ref_id({"kind": "CAD", "location": ref}))] if ref else []
                    ids.extend(str(ref_id(r)) for r in item.get("documentRefs", []))
                    review_rows.append((system_id, item, None, ids))
                values = []
                if documents:
                    for item in documents["items"]:
                        ids = list(dict.fromkeys(str(ref_id(ref)) for ref in item["sourceRefs"]))
                        review_rows.append((None, item, item["verdict"], ids))
                    for value in documents["documentValues"]:
                        normalized, condition = (None if value[key] is None else canonical_json(value[key])
                                                 for key in ("normalized", "condition"))
                        values.append((uuid.uuid4(), analysis_id, ref_id(value["sourceRef"]), value["valueKey"], value["rawValue"],
                                       normalized, condition))
                    if piping := documents.get("pipingMode"):
                        ref = piping["sourceRef"]
                        suggested = {**(suggested or {}), "pipingMode": {"value": piping["value"],
                                     "evidenceText": piping["evidenceText"], "sourceRefId": str(ref_id(ref)) if ref else None}}
                        cur.execute("UPDATE analysis SET suggested_inputs_json = %s WHERE id = %s",
                                    (json.dumps(suggested, ensure_ascii=False), analysis_id))
                cur.executemany("""
                    INSERT INTO source_ref (id, document_id, kind, location_json)
                    VALUES (%s, COALESCE(%s, (SELECT drawing_id FROM analysis WHERE id = %s)), %s, %s)""",
                    [(ref, document_id, analysis_id, kind, location) for (document_id, kind, location), ref in refs.items()])
                cur.executemany("""
                    INSERT INTO document_value (id, analysis_id, source_ref_id, value_key, raw_value, normalized_json, condition_json)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)""", values)
                cur.executemany("""
                    INSERT INTO review_item (id, analysis_id, system_graph_id, target_key, kind, status, original_json,
                                             hold_code, shd_required, source_ref_ids, verdict)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [(uuid.uuid4(), analysis_id, system_id, i["targetKey"], i["kind"], i["status"],
                      json.dumps(i["original"], ensure_ascii=False), i["holdCode"], i["shdRequired"], json.dumps(ids), verdict)
                     for system_id, i, verdict, ids in review_rows])
        return True

    def fail_analysis(self, analysis_id, attempt, code: str) -> bool:
        self.conn.rollback()        # 실패한 트랜잭션에 이어 쓰지 않는다
        assignments = "state = 'FAILED', error_code = %s, lease_until = NULL, finished_at = now()"
        if code == "SOURCE_CHANGED":
            # 앞선 실행이 남긴 키는 지금 원본과 맞지 않는다
            assignments += ", parser_version = NULL, ai_config_json = NULL, reuse_key = NULL"
        with self.conn.transaction():
            return self._own(analysis_id, attempt, assignments, (code,))

    def release_analysis(self, analysis_id, attempt, code: str) -> bool:
        """잡은 예외: RUNNING은 그대로 두고 lease만 당겨 다음 선점이 다시 돌린다"""
        self.conn.rollback()
        with self.conn.transaction():
            return self._own(analysis_id, attempt, f"lease_until = now() + interval '{RETRY_DELAY}', error_code = %s", (code,))

    def finish_export(self, export_id, attempt, object_key, sha256, module_version, upload) -> bool:
        """행 잠금과 clock_timestamp() 기준 1분 초과 lease 여유를 확인한 뒤 S3 업로드와 READY 갱신을 함께 마친다."""
        with self.conn.transaction():
            if self.conn.execute(
                "SELECT 1 FROM export_run WHERE id = %s AND attempt_no = %s AND state = 'RUNNING' FOR UPDATE",
                (export_id, attempt),
            ).fetchone() is None:
                return False
            if self.conn.execute(
                f"SELECT 1 FROM export_run WHERE id = %s AND attempt_no = %s AND state = 'RUNNING'"
                f" AND lease_until > clock_timestamp() + interval '{EXPORT_UPLOAD_MIN_LEASE}'",
                (export_id, attempt),
            ).fetchone() is None:
                return False
            upload()
            return self._own_export(
                export_id, attempt,
                "state = 'READY', object_key = %s, checksum_sha256 = %s, module_version = %s, "
                "lease_until = NULL, error_code = NULL, finished_at = now()",
                (object_key, sha256, module_version),
            )

    def fail_export(self, job_id, attempt, code: str) -> bool:
        self.conn.rollback()        # 실패한 트랜잭션에 이어 쓰지 않는다
        with self.conn.transaction():
            return self._own_export(job_id, attempt,
                                    "state = 'FAILED', error_code = %s, lease_until = NULL, finished_at = now()", (code,))

    def release_export(self, job_id, attempt, code: str) -> bool:
        """잡은 예외: RUNNING은 그대로 두고 lease만 5초 뒤로 당겨 다음 선점이 다시 돌린다"""
        self.conn.rollback()
        with self.conn.transaction():
            return self._own_export(job_id, attempt,
                                    f"lease_until = now() + interval '{RETRY_DELAY}', error_code = %s", (code,))


class Storage:
    """S3. 로컬 MinIO는 컨테이너 안 주소(S3_ENDPOINT)와 path-style, AWS는 주소와 키를 비워 EC2 역할을 쓴다."""

    def __init__(self):
        import boto3
        from botocore.config import Config
        endpoint = os.environ.get("S3_ENDPOINT") or None
        key, secret = os.environ.get("S3_ACCESS_KEY"), os.environ.get("S3_SECRET_KEY")
        self.bucket = os.environ["S3_BUCKET"]
        s3_cfg = {"s3": {"addressing_style": "path"}} if endpoint else {}
        self.client = boto3.client(
            "s3", endpoint_url=endpoint, region_name=os.environ.get("S3_REGION") or None,
            aws_access_key_id=key or None, aws_secret_access_key=secret or None,
            config=Config(**s3_cfg) if s3_cfg else None)
        self.document_client = boto3.client(
            "s3", endpoint_url=endpoint, region_name=os.environ.get("S3_REGION") or None,
            aws_access_key_id=key or None, aws_secret_access_key=secret or None,
            config=Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 1}, **s3_cfg))
        # 출력 업로드는 DB FOR UPDATE 잠금 안에서 호출하므로 SDK 재시도를 끄고 대기를 줄인다(재시도는 워커 큐 3회)
        self.upload_client = boto3.client(
            "s3", endpoint_url=endpoint, region_name=os.environ.get("S3_REGION") or None,
            aws_access_key_id=key or None, aws_secret_access_key=secret or None,
            config=Config(connect_timeout=10, read_timeout=30, retries={"total_max_attempts": 1}, **s3_cfg))

    def download(self, key: str, path: Path) -> None:
        self.client.download_file(self.bucket, key, str(path))

    def download_optional(self, key: str, path: Path) -> None:
        deadline = time.monotonic() + 60
        response = self.document_client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        bytes_left = response["ContentLength"]
        with body, path.open("wb") as out:
            while bytes_left:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("선택 문서 내려받기 시간 초과")
                body.set_socket_timeout(min(15, remaining))
                chunk = body.read(min(bytes_left, 256 * 1024))
                if time.monotonic() >= deadline:
                    raise TimeoutError("선택 문서 내려받기 시간 초과")
                if not chunk:
                    raise OSError("선택 문서가 끝까지 내려오지 않음")
                out.write(chunk)
                bytes_left -= len(chunk)

    def upload(self, key: str, data: bytes) -> None:
        self.upload_client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream")
