"""L1 레이어 역할 후보 역할 모듈 (AI 설계 v2 6.2, 11.4 계약 1.2 L1 행, 시연 P0).

입력        RoleContext.layer_summary()의 레이어마다 name, entityCounts, textSamples를 JSON 한 줄로 보낸다.
            개체가 없는 레이어는 보내지 않는다. 장비, 표, CAD 확장 데이터와 위치 단서는 개수만 보낸다.
응답        LAYER_ROLE 하나: 레이어마다 name, role(12종 코드), evidence(글자 예시 원문), sure(판단 확신), reason(판단 이유 한 문장).
            role은 스키마 enum으로 막지 않는다. 13번째 역할 하나가 응답 전체의 형식 오류(G1)가 되면 다른 레이어 후보까지 잃는다.
postprocess 입력에 없는 이름은 버린다. G2(근거), G3(12종, 역할에 맞는 개체)는 checks.py. 둘 다 걸리면 AI_NO_EVIDENCE(HOLD_PRIORITY).
prepare     시스템 프롬프트와 합친 크기가 max_prompt_tokens를 넘으면 레이어를 앞에서부터 나눠 작업을 여러 개 만든다.
pair_key    레이어 이름. 한 응답에 같은 이름이 두 번이면 엔진이 둘 다 보류한다.
settle      두 모델로 확인한 결과(G5)에서 쓸 후보와 보류 코드를 정한다.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from ..contract import CONTRACT_VERSION, AIResult, AITask, Candidate, DocumentRef, Evidence, Part, RoleContext, normalize_text
from . import checks

HERE = Path(__file__).resolve().parent
log = logging.getLogger("worker")
PROMPT_VERSION = "l1-v6"
SAMPLE_CHARS = 200          # 글자 예시 하나를 보낼 때 최대 글자 수
REASON_CHARS = 80           # 판단 이유는 화면 한 줄로 보인다. 프롬프트는 40자를 요구하고 넘치면 여기서 자른다
# 응답은 레이어마다 이름, 역할, 근거, 확신, 이유를 쓰므로 출력 한도(8192토큰, 추론 포함) 안에 들도록 작업 하나에 넣는 레이어 수를 묶는다.
# shortcut: 레이어 하나의 응답을 평균 60토큰 안팎으로 어림한 값이다. 실제 호출 기록의 출력 토큰으로 다시 정한다
MAX_LAYERS = 30
# 두 모델의 답이 같아야 하는 역할(AI 설계 7장 1번). 계통과 관경에 들어간다
CROSS_CHECK_ROLES = ("REFRIGERANT_PIPE", "DRAIN_PIPE", "DEMOLITION", "LEGEND_TABLE", "BRANCH_FITTING", "UNIT_LABEL", "PIPE_TAG")


def diagram_copies(layers: list[dict]) -> set[str]:
    """LATS CAD 계통도 사본(_DIA) 레이어 이름. 평면 장비와 배관을 계통도로 옮긴 레이어라 역할을 주면 장비를 두 번 센다."""
    # 도면을 읽을 때와 같이 casefold로 이름을 비교한다(upper는 다른 이름을 같은 키로 만들 수 있다)
    kinds = {x["name"].casefold(): {t for t, n in x["entityCounts"].items() if n > 0} for x in layers}
    copies = set()
    for row in layers:
        name = row["name"]
        key = name.casefold()
        base = key.removesuffix("_dia")
        evidence = row.get("cadEvidence", {})
        xdata = evidence.get("xdata", {})
        references = evidence.get("references", {})
        if (references.get("planParents") or references.get("planObjects")
                or any(evidence.get(key, {}).get("newPlan") for key in ("sheetInserts", "sheetPaths", "sheetTexts"))):
            # 명시적으로 평면을 참조하는 개체가 섞였으면 레이어 전체를 제외하지 않는다.
            continue
        # 계통도 주석에는 평면 주석에 없는 TEXT나 지시선이 추가될 수 있다.
        diagram_parents = references.get("diagramParents", 0)
        anchors = evidence.get("anchors", {})
        inserts = row["entityCounts"].get("INSERT", 0)
        if diagram_parents and (references.get("diagramParentInserts", 0) < inserts or anchors.get("inside")):
            continue
        diagram_inserts = references.get("diagramInserts", 0)
        if xdata.get("LATS_RISEROBJ") and (diagram_inserts < inserts or anchors.get("inside")):
            continue
        parent_only = diagram_parents > 0 and (diagram_parents == xdata.get("LATS_PARENT") or (
            not anchors.get("inside") and anchors.get("outside")
            and diagram_parents >= evidence.get("modelspaceCounts", {}).get("INSERT", 0)))
        explicit_objects = inserts and diagram_inserts == inserts
        explicit = explicit_objects or parent_only
        if base and base != key and kinds[key] and kinds.get(base) and (kinds[key] <= kinds[base] or explicit):
            copies.add(name)
    return copies


class L1LayerModule:
    role = "L1"
    contract_version = CONTRACT_VERSION
    prompt_version = PROMPT_VERSION
    document_roles = ("DRAWING",)
    allow_empty = True          # 보낼 레이어가 없거나 모델이 후보를 내지 않으면 결과 없음

    def __init__(self, prompt_version: str = PROMPT_VERSION):
        self.prompt_version = prompt_version
        self.system_prompt = (HERE / "prompts" / f"{prompt_version}.md").read_text(encoding="utf-8")
        schema = "l1-v3" if prompt_version in ("l1-v4", "l1-v5", "l1-v6") else prompt_version
        self.schema = json.loads((HERE / "schemas" / f"{schema}.json").read_text(encoding="utf-8"))

    def for_layers(self, ctx: RoleContext, doc: DocumentRef):
        """사본 제외와 입력 한도 적용 후 남은 장비 단서가 있어야 새 지침을 쓴다."""
        if self.prompt_version == "l1-v6":
            tasks = self.prepare(ctx, doc)
            evidence = [row.get("cadEvidence", {}) for t in tasks for row in t.private["layers"].values()]
            has_context = any(any(h.get(key) for key in ("sheetInserts", "sheetPaths", "sheetTexts", "repeatContexts"))
                              or h.get("references", {}).get("sheetBorders")
                              or {"newPlan", "demolitionPlan"} <= set(h.get("titleKinds", {})) for h in evidence)
            structured = any(any(k != "DVM" for k in h.get("xdata", {})) or h.get("dvmTypes") or h.get("dvmFields")
                             or h.get("tables") or h.get("anchors") for h in evidence)
            if has_context or (not structured and any("modelspaceCounts" in h for h in evidence)):
                return self, tasks
            return L1LayerModule("l1-v5").for_layers(ctx, doc)
        if self.prompt_version == "l1-v5":
            tasks = self.prepare(ctx, doc)
            def has_evidence(row):
                hints = row.get("cadEvidence", {})
                return (any(k != "DVM" for k in hints.get("xdata", {})) or hints.get("dvmTypes")
                        or hints.get("dvmFields") or hints.get("tables") or hints.get("anchors"))
            if any(has_evidence(row) for t in tasks for row in t.private["layers"].values()):
                return self, tasks
            return L1LayerModule("l1-v4").for_layers(ctx, doc)
        if self.prompt_version != "l1-v4":
            return self, self.prepare(ctx, doc)
        if any("equipmentHints" in row for row in ctx.layer_summary()):
            tasks = self.prepare(ctx, doc)
            if any("equipmentHints" in row for t in tasks for row in t.private["layers"].values()):
                return self, tasks
        previous = L1LayerModule("l1-v3")
        return previous, previous.prepare(ctx, doc)

    def prepare(self, ctx: RoleContext, doc: DocumentRef) -> list[AITask]:
        room = ctx.limits().max_prompt_tokens - ctx.count_tokens(self.system_prompt)
        chunks: list[list[tuple[dict, str]]] = []
        size = 0
        layers = ctx.layer_summary()
        copies = diagram_copies(layers)
        if copies:
            log.info("계통도 사본 레이어 %d개는 보내지 않는다: %s", len(copies), ", ".join(sorted(copies)))
        for layer in layers:
            if layer["name"] in copies or not any(layer["entityCounts"].values()):
                continue
            original = layer.get("_original", layer)
            counts = layer.get("equipmentHints", {})
            fields = ("unitBlocks", "formBlocks", "hpBlocks", "hpTexts")
            enriched = self.prompt_version in ("l1-v4", "l1-v5", "l1-v6") and all(
                type(counts.get(k)) is int and counts[k] >= 0 for k in fields)
            layout = self.prompt_version in ("l1-v5", "l1-v6") and "cadEvidence" in layer
            # 추가 단서 때문에 한도를 넘으면 장비 단서가 있는 원래 입력부터 시도한다.
            variants = []
            if layout:
                layer = dict(layer)
                if self.prompt_version == "l1-v6":
                    layer["textSamples"] = layer.get("_contextSamples", layer["textSamples"])
                else:
                    hints = {k: v for k, v in layer["cadEvidence"].items()
                             if k not in ("titleKinds", "sheetInserts", "sheetPaths", "sheetTexts", "sheetUnits",
                                          "repeatContexts", "equipmentHeaderKinds")}
                    if "references" in hints:
                        hints["references"] = {k: v for k, v in hints["references"].items() if k != "sheetBorders"}
                    layer["cadEvidence"] = hints
                variants.append((layer, enriched, True))
            if enriched:
                variants.append(({k: v for k, v in layer.items() if k != "cadEvidence"}, True, False))
            variants.append((original, False, False))
            for row, extra, cad_extra in variants:
                row = {**row, "textSamples": [s[:SAMPLE_CHARS] for s in row["textSamples"]]}
                sent = {"name": row["name"], "entityCounts": row["entityCounts"], "textSamples": row["textSamples"]}
                if extra:
                    sent["equipmentHints"] = {k: counts[k] for k in fields}
                if cad_extra:
                    sent["cadEvidence"] = row["cadEvidence"]
                line = json.dumps(sent, ensure_ascii=False)
                n = ctx.count_tokens(line)
                if n <= room:
                    break
            else:
                continue
            if not chunks or len(chunks[-1]) == MAX_LAYERS or size + 1 + n > room:   # 1은 줄바꿈
                chunks.append([])
                size = -1
            chunks[-1].append((row, line))
            size += 1 + n
        source = Evidence(kind="CAD", document_id=doc.id, location={"handle": None, "layer": "*"})
        return [AITask(role="L1", target_key=f"layers#{i}", parts=[Part(kind="text", text="\n".join(l for _, l in c))],
                       source=source, affects_output=True, private={"layers": {layer["name"]: layer for layer, _ in c}})
                for i, c in enumerate(chunks, 1)]

    def postprocess(self, task: AITask, response: dict) -> list[Candidate]:
        layers = task.private["layers"]
        out = []
        for item in response["layers"]:
            layer = layers.get(item["name"])
            if layer is None:                          # 입력에 없는 이름은 저장할 레이어가 없다
                continue
            role = normalize_text(item["role"])
            hold = checks.evidence_hold(item["evidence"], layer) or checks.role_hold(role, layer)
            value = {"name": layer["name"], "role": role}
            # 근거, 확신, 이유는 value에 넣지 않고 raw에서 읽는다. 교차 확인(G5)이 value를 비교하므로 역할이 같아도 불일치가 된다
            out.append(Candidate(value=value, raw=item, evidence=[task.source], hold_code=hold))
        return out

    def evidence_retry_tasks(self, tasks, results, ctx):
        """배관 후보의 원문 인용 오류만 같은 입력으로 한 번 다시 확인한다."""
        if self.prompt_version != "l1-v6":
            return []
        counts = {}
        for result in results:
            counts[result.pair_key] = counts.get(result.pair_key, 0) + 1
        eligible = {r.pair_key: r for r in results if r.pair_key is not None and counts[r.pair_key] == 1
                    and r.hold_code == "AI_NO_EVIDENCE" and r.agreed is not False
                    and len({c.value["role"] for c in r.candidates.values()}) == 1
                    and next(iter(r.candidates.values())).value["role"] in checks.PIPE_ROLES}
        retry = []
        instruction = "근거 인용을 다시 확인하세요. textSamples의 실제 문자열 하나 이상을 그대로 evidence에 넣으세요. 역할도 다시 검토하세요."
        for task in tasks:
            rows = {name: row for name, row in task.private["layers"].items()
                    if name in eligible and row["textSamples"] and not checks.role_hold(
                        next(iter(eligible[name].candidates.values())).value["role"], row)}
            if not rows:
                continue
            lines = [line for line in task.parts[0].text.split("\n") if json.loads(line)["name"] in rows]
            body = "\n".join(lines)
            if ctx.count_tokens(self.system_prompt + instruction + body) <= ctx.limits().max_prompt_tokens:
                retry.append(task.model_copy(update={"target_key": task.target_key + "-evidence",
                    "parts": [Part(kind="text", text=instruction), Part(kind="text", text=body)],
                    "private": {"layers": rows}}))
        return retry

    @staticmethod
    def reason(raw: dict) -> str | None:
        """표시용 판단 이유. 공백을 정리하고 REASON_CHARS에서 자른다. G2 근거 검사 대상이 아니다. 비었으면 None"""
        text = " ".join(str(raw.get("reason") or "").split())[:REASON_CHARS]
        return text or None

    @staticmethod
    def settle(result: AIResult, primary: str) -> tuple[str, Candidate, str | None]:
        """(모델, 후보, 보류 코드). 어느 모델도 CROSS_CHECK_ROLES로 보지 않은 레이어는 주 모델의 답과 검사 결과를 그대로 쓴다."""
        own = result.candidates.get(primary)
        if own is not None and not any(c.value["role"] in CROSS_CHECK_ROLES for c in result.candidates.values()):
            return primary, own, own.hold_code
        model = primary if own is not None else next(iter(result.candidates))
        return model, result.candidates[model], result.hold_code

    def pair_key(self, candidate: Candidate) -> str:
        return candidate.value["name"]


MODULE = L1LayerModule()
