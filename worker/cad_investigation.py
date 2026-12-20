"""미확정 레이어와 배관 끝에 대한 모델 조사. 모든 변경 검산은 원본의 독립 재판독으로 수행한다."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from collections import Counter, defaultdict
from random import Random

from . import cad_graph, cad_system_marks, layer_evidence, role_check
from .gateway.investigation import Tool, run_investigation

log = logging.getLogger(__name__)

VERSION = "cad-investigation-2"
SYSTEM_ROLES = ("REFRIGERANT_PIPE", "UNIT_LABEL", "BRANCH_FITTING", "PIPE_TAG", "LEGEND_TABLE")
BATCH_TARGETS = 16
BATCH_TRIALS = 6
BATCH_CALLS = 20
LIMIT_TRIALS = 20
LIMIT_CALLS = 60
LIMIT_SECONDS = 180
LIMIT_USD = .10
LIMIT_COMPARISONS = 80
EVIDENCE_TOOLS = {"layer", "compare", "nearby", "diagram", "floor", "equipment", "source"}
PRIVATE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?:TEL|FAX|전화|연락처)\s*[:：]|\b0\d{1,2}[- )]\s*\d{3,4}[- ]\d{4}\b", re.I)
STOP_REASONS = {
    "NO_EVIDENCE": "도면에서 연결 또는 역할을 판단할 근거를 확인해 주세요.",
    "AMBIGUOUS": "겹치는 장비나 배관 중 어느 쪽인지 확인해 주세요.",
    "MIXED": "설치와 철거 또는 섞인 용도를 구분해 주세요.",
    "TRIAL_FAILED": "검산에서 완성된 계통을 찾지 못했습니다. 실제 접속 위치를 확인해 주세요.",
}


def safe_text(value):
    text = str(value or "").replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")
    return "" if PRIVATE.search(text) else text[:240]


def complete_signature(graph):
    return {s["key"]: (s["graph"]["nodes"], s["graph"]["segments"], s["graph"]["pipes"])
            for s in graph["systems"] if s["graph"].get("root")}


def preserves_connections(before, after, restored=()):
    for name in ("appliedLinks", "automaticLinks", "excludedAutomaticLinks", "pipes", "candidates"):
        def records(graph):
            return {json.dumps(row, sort_keys=True) for system in graph["systems"] for row in system["graph"].get(name, ())
                    if name != "excludedAutomaticLinks" or _link_signature(row) not in restored}
        if not records(before) <= records(after):
            return False
    if not {tuple(row) for row in before.get("physicalUnitCandidates", ())} <= {tuple(row) for row in after.get("physicalUnitCandidates", ())}:
        return False
    if not {json.dumps(row, sort_keys=True) for row in before.get("automaticRiserLinks", ())} <= {
            json.dumps(row, sort_keys=True) for row in after.get("automaticRiserLinks", ())}:
        return False
    return before.get("stats", {}).get("unmatchedUnitHints", 0) == after.get("stats", {}).get("unmatchedUnitHints", 0)


def _point(fragment, item):
    scale = fragment.get("mmPerUnit", 1)
    return [item["x"] * scale, item["y"] * scale]


def _pair(from_point, to_point):
    return tuple(sorted((tuple(round(v, 3) for v in from_point), tuple(round(v, 3) for v in to_point))))


def _link_signature(row):
    pair = _pair(row["from"], row["to"])
    forward = tuple(round(v, 3) for v in row["from"]) == pair[0]
    return pair, row["floors"] if forward else -row["floors"]


def identifiers(values, description):
    return {"type": "string", "enum": list(values), "description": description}


class Investigation:
    def __init__(self, doc, inp, graph, budget, checkpoint, bounds_cache=None):
        self.doc, self.inp, self.graph = doc, inp, graph
        self.budget, self.checkpoint = budget, checkpoint
        self.facts, self.trials, self.targets = {}, {}, {}
        self.proposals, self.stops = [], {}
        self.checked = 0
        self.bounds_cache = bounds_cache if bounds_cache is not None else {}
        self.active, self.resolved, self.visited = None, set(), set()
        self.exposed = set()
        self.precluded = set()
        self.deadline, self.batch_trial_limit = None, LIMIT_TRIALS
        self.build_seconds = 15

    def active_targets(self):
        targets = self.targets if self.active is None else self.active
        return [t for t in targets if t not in self.resolved]

    def target_schema(self):
        return identifiers(self.active_targets(), "현재 목록의 대상 id")

    def fact(self, tool, target, message, data=None, ok=True):
        result = {"target": target, "fact": message, "ok": ok}
        if target in self.targets:
            self.visited.add(target)
        if data is not None:
            result["data"] = data
        if ok and tool in EVIDENCE_TOOLS:
            number = f"E{len(self.facts) + 1}"
            result["evidenceId"] = number
            self.facts[number] = (tool, target, message, ok)
        return result

    def failed(self, target, message, **info):
        if target in self.targets:
            self.stops[target] = message
        return {"target": target if target in self.targets else "", "fact": message, "ok": False, **info}

    def valid_evidence(self, targets, ids, grounding, allowed):
        facts = [self.facts.get(number) for number in ids]
        return (len(set(ids)) == len(ids)
                and all(f is not None and f[3] and f[0] in allowed and f[1] in targets for f in facts)
                and any(f[0] in grounding for f in facts))

    def can_trial(self):
        return (self.checked < self.batch_trial_limit and self.budget.usd <= self.budget.max_usd
                and self.budget.clock() - self.budget.started + self.build_seconds < self.budget.max_seconds
                and (self.deadline is None or self.budget.clock() + self.build_seconds < self.deadline))

    def build(self, roles, inp):
        self.checked += 1
        self.checkpoint()
        started = self.budget.clock()
        def deadline_check():
            if self.deadline is not None and self.budget.clock() >= self.deadline:
                raise TimeoutError("조사 검산 시간 상한")
        try:
            result = cad_graph.build(self.doc, roles, inp, collect_pipe_notes=True, bounds_cache=self.bounds_cache,
                                     deadline_check=deadline_check if self.deadline is not None else None)
            deadline_check()
        except TimeoutError:
            return None
        except Exception:
            log.exception("조사 검산 실패")
            return None
        finally:
            self.build_seconds = max(self.build_seconds, (self.budget.clock() - started) * 1.15)
        self.checkpoint()
        return result

    def stop(self, args):
        target, reason = args["target"], STOP_REASONS[args["reason"]]
        active = self.active_targets()
        if target == "drawing" and not self.can_end_drawing():
            return self.failed(target, "다른 조사 범위에 확인할 원본 근거가 남아 있습니다.")
        if target not in ("all", "drawing") and target not in active:
            return self.failed(target, "확인 대상 번호가 없습니다.")
        stopped = self.targets if target == "drawing" else active if target == "all" else [target]
        for t in stopped:
            self.stops[t] = reason
        self.resolved.update(stopped)
        return {"ok": True, "target": target, "fact": reason, "stop": args["finish"] or target in ("all", "drawing"),
                "finishInvestigation": target == "drawing"}

    def stop_tool(self):
        targets = [*self.active_targets(), "all"]
        if self.can_end_drawing():
            targets.append("drawing")
        return Tool("확인할 내용을 남기거나 조사를 마칩니다.",
                    {"target": identifiers(targets, "대상 id, 현재 범위 전체 all, 도면 전체 drawing"),
                     "reason": {"type": "string", "enum": list(STOP_REASONS)},
                     "finish": {"type": "boolean", "description": "현재 범위 조사를 끝낼지 지정"}}, self.stop)

    def trial_result(self, target, message, trial):
        trial_id = f"T{len(self.trials) + 1}"
        self.trials[trial_id] = (*trial, message)
        return {"trialId": trial_id, "target": target, "fact": message, "ok": True,
                "validEvidenceIds": self.evidence_for(trial_id)}

    def available_trials(self):
        active = set(self.active_targets())
        return [{"trialId": trial_id, "targets": targets, "validEvidenceIds": self.evidence_for(trial_id)}
                for trial_id in self.trials if set(targets := self.trial_targets(trial_id)) <= active]

    def proposal_tool(self, name, handler):
        trials = [t for t in self.available_trials() if t["validEvidenceIds"]]
        if not trials:
            return {}
        evidence = list(dict.fromkeys(i for t in trials for i in t["validEvidenceIds"]))
        return {name: Tool("성공한 검산 T 번호와 그 검산에 사용할 수 있는 E 근거 번호를 선택해 제안합니다.",
                           {"trial": identifiers([t["trialId"] for t in trials], "성공 검산 T 번호"),
                            "evidence": {"type": "array", "items": identifiers(evidence, "실제 근거 E 번호"),
                                         "minItems": 1, "maxItems": 6}}, handler)}

    def batches(self):
        ids = list(self.targets)
        return [ids[i:i + BATCH_TARGETS] for i in range(0, len(ids), BATCH_TARGETS)]

    def has_confirmed_candidate(self, batch):
        return False

    def has_remaining_evidence(self, batch):
        return bool(batch)

    def can_end_drawing(self):
        return not self.has_remaining_evidence([t for t in self.targets if t not in self.resolved and t not in self.active_targets()])

    def finish(self, provider, tools, kind, initial):
        begin, usd, started = self.budget.calls, self.budget.usd, time.monotonic()
        self.deadline = self.budget.clock() + min(LIMIT_SECONDS, max(0, (self.budget.max_seconds -
                                    (self.budget.clock() - self.budget.started)) * .6)) - .2
        cost_limit = min(self.budget.max_usd, usd + LIMIT_USD)
        trial_limit = min(LIMIT_TRIALS, max(4, len(self.targets) // 2 + 2))
        call_limit = min(LIMIT_CALLS, max(BATCH_CALLS, trial_limit * 4), self.budget.max_calls - begin)
        batches = self.batches()
        steps, status, statuses, retried = [], "STOPPED", [], set()
        while batches:
            batch = batches.pop(0)
            self.active = [t for t in batch if t not in self.resolved]
            if not self.active:
                continue
            if self.budget.calls - begin >= call_limit or self.budget.over() or self.budget.clock() >= self.deadline or self.budget.usd >= cost_limit:
                status = "BUDGET"
                break
            self.exposed.update(self.active)
            self.batch_trial_limit = min(trial_limit, self.checked + BATCH_TRIALS)
            previous = len(self.proposals)
            result = run_investigation(provider, self.budget, tools, initial, self.checkpoint,
                                       max_calls=min(BATCH_CALLS, call_limit - (self.budget.calls - begin)),
                                       deadline=self.deadline, cost_limit=cost_limit)
            steps.extend(result["steps"])
            status = result["status"]
            statuses.append(status)
            if result.get("finishInvestigation") or status == "NO_RESPONSE" or (kind == "LAYERS" and self.proposals):
                break
            if len(self.proposals) > previous:
                pending = self.active_targets()
                if pending and self.has_confirmed_candidate(pending) and self.checked < trial_limit:
                    batches.insert(0, pending)
                elif pending:
                    batches.append(pending)
            elif not self.has_confirmed_candidate(self.active) and not any(self.has_remaining_evidence(batch) for batch in batches):
                break
            elif status in ("REPEATED", "BUDGET"):
                pending = self.active_targets()
                key = frozenset(pending)
                if key not in retried and self.has_confirmed_candidate(pending) and self.checked < trial_limit:
                    retried.add(key)
                    batches.insert(0, pending)
        self.active = None
        if status == "STOPPED":
            status = "BUDGET" if "BUDGET" in statuses else "REPEATED" if "REPEATED" in statuses else "STOPPED"
        completed = {t for proposal in self.proposals for t in proposal.get("targets", [])}
        fallback = "조사 상한에 도달했습니다. 원본에서 이어질 위치를 확인해 주세요." if status == "BUDGET" else STOP_REASONS["NO_EVIDENCE"]
        stops = [{"target": self.label(t), "reason": self.stops.get(t, fallback)} for t in self.targets
                 if (t in self.exposed or t in self.stops) and t not in completed]
        if self.precluded:
            stops.append({"target": f"배관 끝 {len(self.precluded)}곳", "reason": "원본의 평면 구역 또는 층 번호가 확인되어야 합니다."})
        return {"kind": kind, "status": status, "steps": steps, "targetCount": self.total, "calls": self.budget.calls - begin,
                "usd": round(self.budget.usd - usd, 8), "seconds": round(time.monotonic() - started, 3),
                "stops": stops,
                "unvisitedCount": max(0, self.total - len(self.visited))}


class LayerInvestigation(Investigation):
    def __init__(self, doc, layers, inp, candidates, budget, checkpoint):
        self.roles = role_check.selected_roles(layers, candidates)
        super().__init__(doc, inp, None, budget, checkpoint)
        self.rows = {row["name"]: row for row in layers}
        eligible = []
        for row in layers:
            name, hints = row["name"], row.get("cadEvidence", {})
            candidate = candidates.get(name, {})
            role = candidate.get("role", "UNKNOWN")
            if candidate.get("status") not in ("HELD", "UNSURE") or role not in (*SYSTEM_ROLES, "UNKNOWN"):
                continue
            if not (role in SYSTEM_ROLES or set(candidate.get("disagreedRoles") or ()) & set(SYSTEM_ROLES)
                    or hints.get("sheetPaths", {}).get("newPlan") or hints.get("sheetInserts", {}).get("newPlan")):
                continue
            if role_check.gas_pipe_warning(row) or not row.get("entityCounts"):
                continue
            eligible.append((name, candidate))
        self.total = len(eligible)
        self.targets = {f"L{i + 1}": value for i, value in enumerate(eligible)}
        known = [name for name, role in self.roles.items() if name in self.rows and role in SYSTEM_ROLES and name not in {v[0] for v in eligible}]
        self.comparisons = {f"C{i + 1}": name for i, name in enumerate(known[:LIMIT_COMPARISONS])}

    def label(self, target):
        return safe_text(self.targets[target][0])

    def layer_data(self, name):
        row = self.rows[name]
        hints = row.get("cadEvidence", {})
        return {"layer": safe_text(name), "currentRole": self.roles.get(name, "UNKNOWN"), "counts": row["entityCounts"],
                "text": [s for t in row.get("textSamples", ())[:8] if (s := safe_text(t))],
                "modelspaceCounts": hints.get("modelspaceCounts", {}), "sheetPaths": hints.get("sheetPaths", {}),
                "sheetInserts": hints.get("sheetInserts", {}), "blocks": hints.get("blocks", {}),
                "titleKinds": hints.get("titleKinds", {}), "tables": hints.get("tables", {})}

    def view(self, args):
        target = args["target"]
        if target not in self.active_targets():
            return self.failed(target, "없는 레이어 번호입니다.")
        name = self.targets[target][0]
        data = self.layer_data(name)
        return self.fact("layer", target, f"{safe_text(name)}의 개체 {sum(data['counts'].values())}개와 신설 배치 선 {data['sheetPaths'].get('newPlan', 0)}개, 삽입 {data['sheetInserts'].get('newPlan', 0)}개를 확인했습니다.", data)

    def compare(self, args):
        target, other = args["target"], args["other"]
        if target not in self.active_targets() or (other not in self.active_targets() and other not in self.comparisons) or target == other:
            return self.failed(target, "비교할 레이어 번호를 확인해 주세요.")
        a = self.targets[target][0]
        b = self.targets[other][0] if other in self.targets else self.comparisons[other]
        if other in self.targets:
            self.visited.add(other)
        return self.fact("compare", target, f"{safe_text(a)}와 {safe_text(b)}의 배치 근거를 비교했습니다.",
                         [self.layer_data(a), self.layer_data(b)])

    def trial(self, args):
        target, role = args["target"], args["role"]
        if target not in self.active_targets() or not self.can_trial() or any((self.inp.get("topologyHints") or {}).values()):
            return self.failed(target, "레이어 번호 또는 검산 상한을 확인해 주세요.")
        self.visited.add(target)
        name = self.targets[target][0]
        old = self.roles[name]
        hints = self.rows[name].get("cadEvidence", {})
        new = hints.get("sheetPaths" if role == "REFRIGERANT_PIPE" else "sheetInserts", {})
        if role == "BRANCH_FITTING":
            new = Counter(new) + Counter(hints.get("sheetPaths", {}))
        if (role == old or not new.get("newPlan") or any(n for k, n in new.items() if k not in ("newPlan", "diagram", "auxiliaryPlan"))
                or layer_evidence.mixed_sheet_text(self.rows[name])):
            return self.failed(target, "신설 시트 근거가 없거나 설치와 철거 등 다른 용도가 섞여 있습니다.")
        if self.graph is None:
            self.graph = self.build(self.roles, {**self.inp, "layerRoles": self.roles})
        if self.graph is None:
            return self.failed(target, "기준 계통을 읽지 못했습니다.")
        if not self.can_trial():
            return self.failed(target, "검산 상한에 도달했습니다.")
        roles = {**self.roles, name: role}
        graph = self.build(roles, {**self.inp, "layerRoles": roles})
        change = role_check._compare(self.graph, graph, name, old, role) if graph and self.graph.get("planFrames") else None
        if not change or not preserves_connections(self.graph, graph):
            return self.failed(target, "원본 신설 평면과 기존 완성 계통을 보존하는 새 연결을 확인하지 못했습니다.")
        return self.trial_result(target, f"{safe_text(name)} 역할 변경 검산에서 완성 계통 {change['beforeTrees']}→{change['afterTrees']}개를 확인했습니다.", (target, change))

    def trial_targets(self, trial_id):
        return [self.trials[trial_id][0]]

    def evidence_for(self, trial_id):
        target = self.trials[trial_id][0]
        return [number for number, (tool, t, _, ok) in self.facts.items() if ok and t == target and tool in ("layer", "compare")]

    def propose(self, args):
        trial = self.trials.get(args["trial"])
        if not trial or not self.valid_evidence({trial[0]}, args["evidence"], {"layer", "compare"}, {"layer", "compare"}):
            return self.failed("", "같은 실행의 성공 검산 T 번호와 원본 근거 E 번호가 필요합니다.", availableTrials=self.available_trials())
        target, change, message = trial
        if target not in self.active_targets():
            return self.failed(target, "이미 조사한 레이어입니다.")
        if self.proposals:     # 독립 시험을 여러 역할과 동시에 적용해 결과가 바뀌지 않도록 하나만 제안한다.
            return self.failed(target, "이미 검산된 역할 제안이 있습니다.")
        self.proposals.append({**change, "targets": [target], "evidence": [self.facts[i][2] for i in args["evidence"]] + [message]})
        self.resolved.add(target)
        return self.fact("propose", target, f"{safe_text(change['layer'])} 역할 확인 제안을 남겼습니다.")

    def run(self, provider):
        def tools():
            if self.proposals or not self.active_targets():
                return {}
            target = self.target_schema()
            out = {"layer": Tool("레이어 원본 개체와 시트 배치를 봅니다.", {"target": target}, self.view),
                   "compare_layers": Tool("다른 두 레이어의 근거를 비교합니다.", {"target": target, "other": identifiers(
                       [*self.active_targets(), *self.comparisons], "비교할 L 또는 C 번호")}, self.compare),
                   "stop": self.stop_tool(), **self.proposal_tool("propose_role", self.propose)}
            if self.can_trial():
                out["try_role"] = Tool("레이어 역할을 바꿔 실제 완성 계통을 검산합니다.",
                                           {"target": target, "role": {"type": "string", "enum": list(SYSTEM_ROLES)}}, self.trial)
            return out

        def initial():
            return {"layers": [{"id": t, "name": safe_text(self.targets[t][0]), "candidate": self.targets[t][1].get("role"),
                               "status": self.targets[t][1].get("status")} for t in self.active_targets()],
                    "comparisonLayers": [{"id": key, "name": safe_text(name), "role": self.roles[name]} for key, name in self.comparisons.items()],
                    "availableTrials": self.available_trials(), "resolvedCount": len(self.resolved)}
        report = self.finish(provider, tools, "LAYERS", initial)
        report["roleProposals"] = [{k: v for k, v in p.items() if k != "targets"} for p in self.proposals]
        return report


class LinkInvestigation(Investigation):
    def __init__(self, doc, inp, graph, budget, checkpoint, *, evaluation=False, shuffle_seed=None, bounds_cache=None, build_seconds=None):
        super().__init__(doc, inp, graph, budget, checkpoint, bounds_cache)
        if build_seconds is not None:
            self.build_seconds = max(self.build_seconds, build_seconds * 1.15)
        self.evaluation = bool(evaluation)
        self.independent = evaluation == "independent"
        hints = inp.get("topologyHints") or {}
        self.excluded_auto = set() if evaluation else set(hints.get("excludedAutoLinks") or ())
        blocked = {tuple(p) for row in hints.get("links") or [] for p in (row["from"], row["to"])}
        blocked.update((u["x"], u["y"]) for u in hints.get("units") or [])
        fragments = [s for s in graph["systems"] if s["graph"].get("holdReason")]
        unconnected = {tuple(row) for row in graph.get("unconnectedOutdoorCandidates", ())}
        if not evaluation:
            blocked.update(tuple(p) for s in fragments for row in s["graph"].get("excludedAutomaticLinks", ()) for p in (row["from"], row["to"]))
        endpoints = {}
        components = {}
        for s in fragments:
            fr = s["graph"]
            selectable = [item for item in fr.get("terminals", ()) if item["kind"] == "OPEN"]
            selectable.extend(item for item in fr.get("candidates", ()) if item["kind"] == "OUTDOOR"
                              and (item["handle"], item["x"], item["y"]) in unconnected)
            for item in selectable:
                point = _point(fr, item)
                if not all(math.isfinite(x) for x in point) or any(math.dist(point, p) <= 1 for p in blocked):
                    continue
                parts = fr.get("connectionComponents", ())
                matches = [i for i, part in enumerate(parts) if [item["x"], item["y"]] in part["points"]]
                if parts and len(matches) != 1:
                    continue
                component = (id(s), matches[0] if parts else 0)
                key = (component, item["kind"], tuple(point))
                endpoints.setdefault(key, (s, item, point))
                members = parts[matches[0]]["members"] if parts else [c["handle"] for c in fr.get("candidates", ()) if c["kind"] in ("INDOOR", "OUTDOOR")]
                recorded = parts[matches[0]].get("recordedConnection", False) if parts else False
                components[id(item)] = (component, set(members), recorded)
        by_point = {}
        for row in endpoints.values():
            by_point.setdefault(tuple(row[2]), []).append(row)
        unique = [next((row for row in rows if row[1]["kind"] == "OPEN"), rows[0]) for rows in by_point.values()
                  if len({components[id(row[1])][0] for row in rows}) == 1]
        self.total = len(endpoints)
        self.all_endpoints = unique
        if shuffle_seed is not None:
            Random(shuffle_seed).shuffle(unique)
        self.targets = {f"P{i + 1}": row for i, row in enumerate(unique)}
        self.target_components = {t: components[id(item)][0] for t, (_, item, _) in self.targets.items()}
        self.target_members = {t: components[id(item)][1] for t, (_, item, _) in self.targets.items()}
        self.target_recorded = {t for t, (_, item, _) in self.targets.items() if components[id(item)][2]}
        self.candidates = [row for s in fragments for row in s["graph"].get("suggestions", ())]
        if self.evaluation:
            known = {_link_signature(row) for row in self.candidates}
            self.candidates += [{**r, "candidate": r["id"], "strong": True, "evidenceHandles": r["handles"]}
                                for s in fragments for r in s["graph"].get("excludedAutomaticLinks", ()) if _link_signature(r) not in known]
        self.candidates = list({(r["candidate"], _link_signature(r)): r for r in self.candidates}.values())
        if self.independent:
            self.candidates = []
        self.source_records = {}
        self.ambiguous_sources = set()
        self.raw_source_records = list({json.dumps(r, sort_keys=True): r
                                       for s in graph["systems"] for r in s["graph"].get("sourceConnectionFacts", ())}.values())
        groups = defaultdict(list)
        for target, (s, item, point) in self.targets.items():
            records = [r for r in s["graph"].get("sourceConnectionFacts", ()) if math.dist(r["point"], point) <= 1
                       and r["level"] == item.get("level")]
            if len(records) == 1:
                row = records[0]
                self.source_records[target] = row
                groups[row["scope"], row["name"], row["sourceType"]].append(target)
            elif records:
                self.ambiguous_sources.add(target)
        self.source_pairs = set()
        for group in groups.values():
            if len(group) == 2 and self.source_ground(*group):
                self.source_pairs.add(tuple(sorted(group)))
        self.recommendation_facts = {}
        self.fact_handles = {}
        self.recommendation_pairs = self.candidate_pairs()
        self.recommendation_targets = {t for pair in self.recommendation_pairs for t in pair}
        self.preferred_pairs = self.recommendation_pairs | self.source_pairs
        self.preferred_targets = {t for a, b in self.preferred_pairs for t in (a, b)}

    def candidate_pairs(self):
        by_point = defaultdict(list)
        for target, (_, _, point) in self.targets.items():
            by_point[tuple(round(v, 3) for v in point)].append(target)
        pairs = set()
        for row in self.candidates:
            if row.get("strong") or row["candidate"].startswith(("GAP-", "CONTACT-")):
                a, b = (by_point.get(point, []) for point in _pair(row["from"], row["to"]))
                if len(a) == len(b) == 1 and a != b:
                    pairs.add(tuple(sorted((a[0], b[0]))))
        return pairs

    def batches(self):
        # 첫 후보 수를 자르는 대신 관련된 끝을 같은 조사 범위에 둔다.
        adjacent = defaultdict(set)
        for a, b in self.preferred_pairs:
            adjacent[a].add(b)
            adjacent[b].add(a)
        preferred, seen = [], set()
        for target in self.targets:
            if target not in adjacent or target in seen:
                continue
            group, pending = [], [target]
            while pending:
                current = pending.pop()
                if current in seen:
                    continue
                seen.add(current)
                group.append(current)
                pending.extend(sorted(adjacent[current] - seen))
            if len(group) <= 2 * BATCH_TRIALS:
                preferred.append(group)
            else:
                chunk = set()
                for pair in sorted(p for p in self.preferred_pairs if set(p) <= set(group)):
                    if len(chunk | set(pair)) > 2 * BATCH_TRIALS:
                        preferred.append(sorted(chunk))
                        chunk = set()
                    chunk.update(pair)
                if chunk:
                    preferred.append(sorted(chunk))
        named, other = defaultdict(list), []
        for target, (s, item, point) in self.targets.items():
            if target in seen:
                continue
            if not self.evaluation and (not self.graph.get("planFrames") or item.get("level") is None):
                self.precluded.add(target)
                continue
            names = tuple(s["graph"].get("systemNames", ()))
            if names:
                named[names].append(target)
            else:
                other.append(target)
        def pack(groups, size):
            packed, current = [], []
            for group in groups:
                for i in range(0, len(group), size):
                    chunk = group[i:i + size]
                    if len(current) + len(chunk) > size:
                        packed.append(current)
                        current = []
                    current.extend(chunk)
            if current:
                packed.append(current)
            return packed
        batches = pack(preferred, 2 * BATCH_TRIALS)
        background = list(named.values())
        for batch in batches:
            for group in list(background):
                if len(batch) + len(group) <= BATCH_TARGETS:
                    batch.extend(group)
                    background.remove(group)
                if len(batch) == BATCH_TARGETS:
                    break
            count = min(BATCH_TARGETS - len(batch), len(other))
            batch.extend(other[:count])
            del other[:count]
        batches += pack(background, BATCH_TARGETS)
        batches += [other[i:i + BATCH_TARGETS] for i in range(0, len(other), BATCH_TARGETS)]
        order = {target: i for i, target in enumerate(self.targets)}
        return [sorted(set(batch), key=order.__getitem__) for batch in batches]

    def has_confirmed_candidate(self, batch):
        ids = set(batch)
        return any(a in ids and b in ids for a, b in self.preferred_pairs)

    def has_remaining_evidence(self, batch):
        return any(t not in self.resolved and (t in self.preferred_targets or t in self.source_records
                   or self.targets[t][0]["graph"].get("systemNames")) for t in batch)

    def can_end_drawing(self):
        active = set(self.active_targets())
        unresolved = set(self.targets) - self.resolved
        return not self.has_remaining_evidence(unresolved - active)

    def label(self, target):
        s, item, _ = self.targets[target]
        return f"{s['key']} {safe_text(item.get('floor'))} {item['kind']} ({target})"

    def describe(self, target):
        s, item, _ = self.targets[target]
        record = self.source_records.get(target)
        return {"id": target, "fragment": s["key"], "kind": item["kind"], "floor": item.get("floor"),
                "level": item.get("level"), "names": [safe_text(n) for n in s["graph"].get("systemNames", ())],
                "hold": s["graph"]["holdReason"], "hasConfirmedCandidate": target in self.preferred_targets and not self.independent,
                **({"source": {"name": safe_text(record["name"]), "scope": record["scope"][:12],
                               "side": record["kind"], "quantity": len(record["members"]),
                               "type": record["sourceType"]}} if record else {})}

    def ends(self, args):
        offset = args["offset"]
        if type(offset) is not int:
            return self.failed("", "목록 위치는 정수로 지정해야 합니다.")
        ids = self.active_targets()[offset:offset + BATCH_TARGETS]
        return self.fact("ends", "all", f"남은 끝 {len(ids)}곳을 확인했습니다.", [self.describe(t) for t in ids])

    def inspect_many(self, args, kind):
        results = [self.inspect({"target": target}, kind) for target in dict.fromkeys(args["targets"])]
        return {"ok": any(r["ok"] for r in results), "fact": f"원본 근거 {sum(r['ok'] for r in results)}곳을 확인했습니다.",
                "results": results}

    def try_many(self, args):
        results = self.verify_pairs(args["pairs"])
        return {"ok": any(r["ok"] for r in results), "fact": f"연결 검산 {sum(r['ok'] for r in results)}건에 성공했습니다.",
                "results": results}

    def propose_many(self, args):
        results = [self.propose(row) for row in args["proposals"]]
        return {"ok": any(r["ok"] for r in results), "fact": f"검산을 통과한 배관 연결 제안 {sum(r['ok'] for r in results)}건을 남겼습니다.",
                "results": results}

    def inspect(self, args, kind):
        target = args["target"]
        if target not in self.active_targets():
            return self.failed(target, "없는 연결 대상 번호입니다.")
        s, item, point = self.targets[target]
        fr = s["graph"]
        related = f"{self.label(target)}"
        if kind in ("diagram", "equipment", "nearby") and (self.independent or target not in self.recommendation_targets):
            if record := self.source_records.get(target):
                data = {k: v for k, v in record.items() if k not in ("point", "name", "scope", "floor")}
                data.update(name=safe_text(record["name"]), scope=record["scope"][:12], quantity=len(record["members"]))
                return self.fact("source", target, f"{related} 원본 {record['sourceType']} 표기의 {safe_text(record['name'])} 소속과 실제 장비 {len(record['members'])}대를 확인했습니다.", data)
        ok = False
        if kind == "nearby":
            rows = [{"text": safe_text(n.get("text")), "kind": n.get("kind"), "medium": n.get("medium")}
                    for n in self.graph.get("pipeNotes", ()) if n.get("systemKey") == s["key"]
                    or (n.get("point") and math.dist(point, n["point"]) <= 5000 and n.get("floor") == item.get("floor"))][:8]
            recommendations = []
            for row in self.candidates:
                if not (row.get("strong") or row["candidate"].startswith(("GAP-", "CONTACT-"))):
                    continue
                for other in self.active_targets():
                    _, _, endpoint = self.targets[other]
                    if other != target and _pair(point, endpoint) == _pair(row["from"], row["to"]):
                        starts_here = tuple(round(v, 3) for v in point) == tuple(round(v, 3) for v in row["from"])
                        delta = row["floors"] if starts_here else -row["floors"]
                        recommendations.append((row, other, delta))
            data = {"notes": rows, "reasons": [safe_text(r) for r in fr.get("connectionReasons", ())[:4]],
                    "confirmedRecommendations": [{"key": r["candidate"], "other": other, "floors": delta,
                                                   "reason": safe_text(r.get("reason") or "도면 접속 위치"), "handles": r.get("evidenceHandles", [])}
                                                  for r, other, delta in recommendations[:6]]}
            ok = bool(recommendations)
            detail = f"접속 후보 {', '.join(other for _, other, _ in recommendations[:6])}의 도면 근거를 확인했습니다." if ok else "주변 글씨는 참고 자료이며 접속 상대는 확인되지 않았습니다."
        elif kind == "diagram":
            names = set(fr.get("systemNames", ()))
            shown = [m for m in fr.get("diagramMembers", ()) if m.get("name") in names][:20]
            data = [{"name": safe_text(m.get("name")), "kind": m.get("kind"), "floor": m.get("floor"), "capacity": m.get("capacityValue"), "quantity": m.get("quantity")}
                    for m in shown]
            ok = bool(data)
            detail = f"계통도 {', '.join(sorted(safe_text(n) for n in names))}의 장비 표기 {len(data)}개를 확인했습니다." if ok else "대응하는 계통도 소속을 확인하지 못했습니다."
        elif kind == "floor":
            data = [self.describe(key) for key in self.active_targets() if self.targets[key][1].get("level") == item.get("level")][:20]
            ok = bool(data and item.get("level") is not None)
            detail = f"{safe_text(item.get('floor'))}의 열린 끝 또는 실외기 {len(data)}개를 확인했습니다." if ok else "확정된 층 이름이 없습니다."
        else:
            models = {n.get("model") for n in fr.get("nodes", ()) if n.get("model")}
            rows = self.graph.get("schedule", ())
            matched = [r for r in rows if r.model in models or r.mark in fr.get("systemNames", ())]
            selected = matched or rows[:8]
            shown = list(fr.get("unitMemberships", ()))[:20]
            data = {"members": [{"name": safe_text(m.get("name")), "kind": m.get("kind"), "capacity": m.get("capacityValue"), "floor": m.get("floor")}
                                for m in shown],
                    "scheduleMatched": bool(matched), "schedule": [{"mark": safe_text(r.mark), "model": safe_text(r.model), "capacityKw": r.cooling_kw, "quantity": r.quantity, "kind": r.kind}
                                 for r in selected[:16]]}
            ok = bool(data["members"] or matched)
            detail = f"장비 이름표 {len(data['members'])}개와 대응 일람표 {len(matched)}개를 확인했습니다." if ok else "해당 장비의 이름표나 일람표 대응을 확인하지 못했습니다."
        fact = self.fact(kind, target, f"{related} {detail}", data, ok=ok)
        if kind == "nearby" and ok:
            self.recommendation_facts[fact["evidenceId"]] = {(row["candidate"], _link_signature(row)) for row, _, _ in recommendations[:6]}
        elif kind in ("diagram", "equipment") and ok:
            self.fact_handles[fact["evidenceId"]] = {h for m in shown if m.get("name") in fr.get("systemNames", ()) for h in m.get("handles", ())}
        return fact

    def source_ground(self, a, b):
        ra, rb = self.source_records.get(a), self.source_records.get(b)
        if not ra or not rb or ra["kind"] == rb["kind"] or self.target_components[a] == self.target_components[b]:
            return False
        if ({a, b} & self.target_recorded or any(r.get("portConflict") or r.get("recordedConnection") for r in (ra, rb))):
            return False
        if any(ra[k] != rb[k] for k in ("name", "scope", "sourceType")) or ra["level"] == rb["level"]:
            return False
        if sum(all(r[k] == ra[k] for k in ("name", "scope", "sourceType")) for r in self.raw_source_records) != 2:
            return False
        if set(ra["handles"]) & set(rb["handles"]):
            return False
        if not all(set(r["members"]) == self.target_members[t] for t, r in ((a, ra), (b, rb))):
            return False
        upper, lower = (ra, rb) if ra["kind"] == "OUTDOOR" else (rb, ra)
        actual = len(lower["members"])
        if upper["sourceType"] == "ZONE_PORT":
            if not upper.get("capacity") or not lower.get("hp") or lower.get("planQuantity") != actual:
                return False
            groups = defaultdict(list)
            for record in self.raw_source_records:
                if record["sourceType"] == "ZONE_PORT" and record["scope"] == upper["scope"]:
                    groups[record["name"]].append(record)
            ratios = []
            for group in groups.values():
                if len(group) == 2:
                    top = next((r for r in group if r["kind"] == "OUTDOOR"), {})
                    bottom = next((r for r in group if r["kind"] == "INDOOR"), {})
                    if top.get("capacity") and bottom.get("hp"):
                        ratios.append(round(top["capacity"] / bottom["hp"], 8))
            return upper.get("port") == lower.get("port") == upper["name"] and len(ratios) >= 2 and len(set(ratios)) == 1
        if (not upper.get("directEnd") or not upper.get("capacity") or upper.get("diagramCapacities") != [upper["capacity"]]):
            return False
        declared = upper.get("diagramQuantity")
        quantity = lower.get("planQuantity")
        if type(declared) is not int or declared < 1:
            return False
        actual_signature = Counter(dict(lower.get("planSignature") or ()))
        diagram_signature = Counter(dict(upper.get("diagramSignature") or ()))
        diagram_unknown = upper.get("diagramUnknownQuantity", 0)
        plan_unknown = lower.get("planUnknownQuantity", 0)
        if sum((actual_signature - diagram_signature).values()) > diagram_unknown:
            return False
        if upper.get("requirePort") or lower.get("requirePort") or upper.get("port") or lower.get("port"):
            return (upper.get("port") == lower.get("port") == upper["name"] and declared == actual
                    and (quantity is None or quantity <= actual))
        if diagram_unknown or not actual_signature or not diagram_signature or not quantity or quantity > actual:
            return False
        if not plan_unknown and actual == declared == quantity and actual_signature == diagram_signature:
            return True
        floor = re.match(r"^(\d+)(?:F|층)(?:$|[-_/])", upper["name"])
        if not floor or lower["floor"] != f"{floor[1]}층":
            return False
        same_floor = [r for r in self.raw_source_records if r["kind"] == "OUTDOOR" and r["scope"] == upper["scope"]
                      and re.match(rf"^{floor[1]}(?:F|층)(?:$|[-_/])", r["name"]) and r.get("diagramQuantity") == declared]
        if len(same_floor) != 1:
            return False
        return (actual == declared and not actual_signature - diagram_signature
                or actual == declared + 1 == quantity and not diagram_signature - actual_signature
                and sum((actual_signature - diagram_signature).values()) == 1)

    def ground(self, a, b):
        sa, pa, fp = self.targets[a]
        sb, pb, tp = self.targets[b]
        if self.target_components[a] == self.target_components[b] or pa["kind"] == pb["kind"] == "OUTDOOR":
            return None
        pair = _pair(fp, tp)
        if self.excluded_auto:
            points = [self.source_records.get(t, {}).get("point", p) for t, p in ((a, fp), (b, tp))]
            raw = [[item["x"] / (cad_graph.PORT_MM / s["graph"].get("mmPerUnit", 1)),
                    item["y"] / (cad_graph.PORT_MM / s["graph"].get("mmPerUnit", 1))] for s, item in ((sa, pa), (sb, pb))]
            if any(cad_system_marks.automatic_link_key(coords) in self.excluded_auto
                   for coords in (points, points[::-1], [fp, tp], [tp, fp], raw, raw[::-1])):
                return None
        existing = [r for r in self.candidates if _pair(r["from"], r["to"]) == pair]
        if self.evaluation and any(not r["candidate"].startswith("AUTO-") for r in existing):
            existing = [r for r in existing if not r["candidate"].startswith("AUTO-")]
        if len(existing) == 1:
            candidate = existing[0]
            if sum(r["candidate"] == candidate["candidate"] for r in self.candidates) != 1:
                return None
            if candidate.get("strong") or candidate["candidate"].startswith(("GAP-", "CONTACT-")):
                return dict(candidate)
            choice = candidate.get("choiceGroup")
            if choice and sum(r.get("choiceGroup") == choice for r in self.candidates) != 1:
                return None
        if len(existing) > 1:
            return None
        if {a, b} & (self.target_recorded | self.ambiguous_sources):
            return None
        if tuple(sorted((a, b))) in self.source_pairs:
            ra, rb = self.source_records[a], self.source_records[b]
            floors = rb["level"] - ra["level"]
            if abs(floors) > 100:
                return None
            link = {"from": fp, "to": tp, "floors": floors}
            link["candidate"] = "AGENT-" + hashlib.sha256(repr(_link_signature(link)).encode()).hexdigest()[:16]
            if existing:
                if _link_signature(existing[0]) != _link_signature(link):
                    return None
                link = dict(existing[0])
            return {**link,
                    "reason": "원본 계통 소속과 양쪽 장비 배치 근거가 일치합니다.", "strong": False,
                    "evidenceHandles": sorted(set(ra["handles"]) | set(rb["handles"])),
                    "fromLabel": self.label(a), "toLabel": self.label(b), "_sourceVerified": True}
        if existing:
            return None
        if a in self.source_records or b in self.source_records:
            return None
        names_a, names_b = set(sa["graph"].get("systemNames", ())), set(sb["graph"].get("systemNames", ()))
        if (sa is sb or not self.graph.get("planFrames") or len(names_a) != 1 or names_a != names_b
                or type(pa.get("level")) is not int or type(pb.get("level")) is not int):
            return None
        if any(sum(s is system and p.get("level") == item.get("level") for s, p, _ in self.all_endpoints) != 1
               for system, item in ((sa, pa), (sb, pb))):
            return None
        if any(s is not sa and s is not sb and names_a.intersection(s["graph"].get("systemNames", ())) for s in self.graph["systems"]):
            return None
        members = [m for s in (sa, sb) for m in s["graph"].get("unitMemberships", ()) if m.get("name") in names_a]
        if len({m.get("handle") for m in members}) != len(members):
            return None
        physical = {c["handle"] for s in (sa, sb) for c in s["graph"].get("candidates", ()) if c["kind"] in ("INDOOR", "OUTDOOR")}
        outdoor_scope = [s for s in (sa, sb) if any(m.get("kind") == "OUTDOOR" for m in s["graph"].get("unitMemberships", ()))]
        if len(outdoor_scope) != 1 or physical != {m.get("handle") for m in members}:
            return None
        diagrams = [m for m in outdoor_scope[0]["graph"].get("diagramMembers", ()) if m.get("name") in names_a]
        if any(s is not outdoor_scope[0] and any(m.get("name") in names_a for m in s["graph"].get("diagramMembers", ())) for s in self.graph["systems"]):
            return None
        scopes = {m.get("sourceScope") for m in (*members, *diagrams)}
        plan_handles = {h for m in members for h in m.get("handles", ())}
        diagram_handles = {h for m in diagrams for h in m.get("handles", ())}
        if len(scopes) != 1 or None in scopes or not plan_handles or not diagram_handles or plan_handles & diagram_handles:
            return None
        def capacity_rows(rows, diagram=False):
            counts = Counter()
            for row in rows:
                cap, kind, quantity = row.get("capacityValue"), row.get("kind"), row.get("quantity") if diagram else 1
                if type(cap) not in (int, float) or not math.isfinite(cap) or cap <= 0 or type(quantity) is not int or quantity < 1:
                    return None
                counts[kind, round(cap, 3)] += quantity
            return counts
        actual, declared = capacity_rows(members), capacity_rows(diagrams, True)
        if not actual or actual != declared or sum(n for (kind, _), n in actual.items() if kind == "OUTDOOR") != 1:
            return None
        handles = sorted({h for m in (*members, *diagrams) for h in m.get("handles", ()) if isinstance(h, str)})
        if not handles:
            return None
        floors = pb["level"] - pa["level"]
        if abs(floors) > 100:
            return None
        key = "AGENT-" + hashlib.sha256(repr(_link_signature({"from": fp, "to": tp, "floors": floors})).encode()).hexdigest()[:16]
        return {"from": fp, "to": tp, "floors": floors, "candidate": key, "reason": "계통도와 장비 이름표의 소속이 일치합니다.",
                "strong": False, "evidenceHandles": handles, "fromLabel": self.label(a), "toLabel": self.label(b),
                "_groundHandles": set(handles)}

    def prepare_pair(self, args):
        a, b = args["a"], args["b"]
        if a not in self.active_targets() or b not in self.active_targets() or a == b or not self.can_trial():
            return self.failed(a, "연결 대상 번호 또는 검산 상한을 확인해 주세요.")
        self.visited.update((a, b))
        row = self.ground(a, b)
        if row is None:
            sa, pa, _ = self.targets[a]
            sb, pb, _ = self.targets[b]
            if self.target_components[a] == self.target_components[b]:
                reason = "두 끝이 같은 배관 조각에 있습니다."
            elif pa["kind"] == pb["kind"] == "OUTDOOR":
                reason = "두 대상이 모두 실외기입니다."
            elif not self.graph.get("planFrames") or pa.get("level") is None or pb.get("level") is None:
                reason = "평면 구역 또는 층 번호가 확인되지 않습니다."
            elif not set(sa["graph"].get("systemNames", ())) & set(sb["graph"].get("systemNames", ())):
                reason = "두 조각의 계통 이름이 일치하는지 확인할 수 없습니다."
            else:
                reason = "접속 상대가 유일한지 또는 원본 장비 수량과 용량이 일치하는지 확인할 수 없습니다."
            return self.failed(a, reason)
        link = {k: row[k] for k in ("from", "to", "floors", "candidate", "fromLabel", "toLabel") if k in row}
        if row["candidate"].startswith("AUTO-"):
            link.pop("candidate")
        members = self.target_members[a] | self.target_members[b]
        if len(members) < 2:
            return self.failed(a, "실제 연결될 양쪽 장비를 확인하지 못했습니다.")
        return a, b, row, link, members

    def verify_pairs(self, pairs):
        failures, prepared, fragments, physical = [], [], set(), set()
        hints = self.inp.get("topologyHints") or {}
        old_links = list(hints.get("links") or ())
        for pair in pairs:
            result = self.prepare_pair(pair)
            if isinstance(result, dict):
                failures.append(result)
                continue
            a, b, _, _, members = result
            selected = {self.target_components[t] for t in (a, b)}
            if (fragments & selected or physical & members or self.checked + len(prepared) >= self.batch_trial_limit
                    or len(old_links) + len(prepared) >= 500):
                failures.append(self.failed(a, "검산 상한 또는 같은 배관 조각의 중복 연결을 확인해 주세요."))
                continue
            fragments.update(selected)
            physical.update(members)
            prepared.append(result)
        if not prepared:
            return failures
        self.checked += len(prepared) - 1
        trial = self.build(self.inp["layerRoles"], {**self.inp, "topologyHints": {
            **hints, "links": [*old_links, *(p[3] for p in prepared)]}})
        added = role_check._added_trees(self.graph, trial) if trial else None
        restored = {_link_signature(p[3]) for p in prepared} if self.evaluation else ()
        if (not added or len(added) != len(prepared) or not preserves_connections(self.graph, trial, restored)
                or trial["stats"]["unmatchedLinkHints"] != self.graph["stats"]["unmatchedLinkHints"]):
            return failures + [self.failed(a, "여러 쌍의 실제 계통과 기존 지정 보존을 확인하지 못했습니다. 다른 조합으로 검산해 주세요.")
                               for a, *_ in prepared]
        matched = []
        for a, b, row, link, members in prepared:
            matching_trees = [tree for tree in added if
                {c["handle"] for c in tree.get("candidates", ()) if c["kind"] in ("INDOOR", "OUTDOOR")} == members
                and any(_link_signature(applied) == _link_signature(link) and applied.get("candidate") == link.get("candidate")
                        for applied in tree.get("appliedLinks", ()))]
            if len(matching_trees) != 1:
                return failures + [self.failed(p[0], "각 검산의 예상 장비 소속과 접속 기록을 확인하지 못했습니다.") for p in prepared]
            matched.append(matching_trees[0])
        if len({id(t) for t in matched}) != len(prepared):
            return failures + [self.failed(p[0], "검산 결과의 새 계통이 서로 겹칩니다.") for p in prepared]
        results = []
        for a, b, row, _, members in prepared:
            if row.get("_sourceVerified"):
                requests = [(a, "diagram"), (b, "diagram")]
            elif row.get("_groundHandles"):
                requests = [(a, "equipment"), (b, "equipment"), (a, "diagram"), (b, "diagram")]
            else:
                requests = [(a, "nearby")]
            proof = []
            for target, kind in requests:
                known = [i for i, (tool, t, _, ok) in self.facts.items() if ok and t == target
                         and (tool == ("source" if row.get("_sourceVerified") else kind))]
                if kind == "nearby":
                    known = [i for i in known if (row["candidate"], _link_signature(row)) in self.recommendation_facts.get(i, ())]
                if not known:
                    proof.append(self.inspect({"target": target}, kind))
            verified = self.trial_result(a, f"{self.label(a)}와 {self.label(b)}를 연결해 새 계통 1개를 검산했습니다.",
                                         (a, b, row, members))
            if proof:
                verified["evidence"] = proof
            results.append(verified)
        return failures + results

    def trial(self, args):
        return self.verify_pairs([args])[0]

    def trial_targets(self, trial_id):
        return list(self.trials[trial_id][:2])

    def evidence_for(self, trial_id):
        a, b, row, _, _ = self.trials[trial_id]
        if row.get("_sourceVerified"):
            source = [number for number, (tool, target, _, ok) in self.facts.items() if ok and tool == "source" and target in (a, b)]
            return source if {self.facts[number][1] for number in source} == {a, b} else []
        if row.get("_groundHandles"):
            evidence = [number for number, (tool, target, _, ok) in self.facts.items() if ok and target in (a, b)
                        and tool in ("diagram", "equipment") and self.fact_handles.get(number, set()) & row["_groundHandles"]]
            return evidence if {self.facts[i][1] for i in evidence} == {a, b} and row["_groundHandles"] <= set().union(*(self.fact_handles[i] for i in evidence)) else []
        available = [number for number, (tool, target, _, ok) in self.facts.items() if ok and target in (a, b)
                     and tool == "nearby" and (row["candidate"], _link_signature(row)) in self.recommendation_facts.get(number, ())]
        return available

    def propose(self, args):
        trial = self.trials.get(args["trial"])
        if trial is None:
            return self.failed("", "같은 실행의 성공 검산 번호가 필요합니다.")
        a, b, row, members, message = trial
        if (not {a, b} <= set(self.active_targets()) or not args["evidence"]
                or len(set(args["evidence"])) != len(args["evidence"])
                or not set(args["evidence"]) <= set(self.evidence_for(args["trial"]))):
            return self.failed(a, "검산의 대상과 실제 원본 근거 번호를 확인해 주세요.", availableTrials=self.available_trials())
        if row.get("_sourceVerified") and {self.facts[i][1] for i in args["evidence"]} != {a, b}:
            return self.failed(a, "양쪽 원본 근거 번호가 필요합니다.", availableTrials=self.available_trials())
        if row.get("_groundHandles") and ({self.facts[i][1] for i in args["evidence"]} != {a, b}
                or not row["_groundHandles"] <= set().union(*(self.fact_handles[i] for i in args["evidence"]))):
            return self.failed(a, "양쪽 장비와 계통도 원본 근거 번호가 필요합니다.", availableTrials=self.available_trials())
        if any(set(p["members"]) & members for p in self.proposals):
            return self.failed(a, "같은 장비를 쓰는 다른 제안이 있습니다.")
        self.proposals.append({"candidate": row["candidate"], "targets": [a, b], "row": {k: v for k, v in row.items() if not k.startswith("_")}, "members": sorted(members),
                               "evidence": [self.facts[i][2] for i in args["evidence"]] + [message]})
        fragments = {self.target_components[t] for t in (a, b)}
        self.resolved.update(t for t in self.targets if self.target_components[t] in fragments)
        return self.fact("propose", a, "검산을 통과한 배관 연결 제안을 남겼습니다.")

    def run(self, provider):
        def tools():
            if not self.active_targets():
                return {}
            if self.active and self.has_confirmed_candidate(self.active) and not self.has_confirmed_candidate(self.active_targets()):
                return {}
            target = self.target_schema()
            targets = {"type": "array", "items": target, "minItems": 1, "maxItems": BATCH_TARGETS}
            out = {"nearby_text": Tool("선택한 여러 배관 끝의 원본 접속 추천과 근거를 한 번에 조회합니다.", {"targets": targets}, lambda a: self.inspect_many(a, "nearby")),
                   "diagram": Tool("선택한 여러 끝의 계통도 소속을 확인합니다.", {"targets": targets}, lambda a: self.inspect_many(a, "diagram")),
                   "floor": Tool("같은 층의 배관 끝을 확인합니다.", {"target": target}, lambda a: self.inspect(a, "floor")),
                   "equipment": Tool("선택한 여러 끝의 장비 이름표와 용량을 확인합니다.", {"targets": targets}, lambda a: self.inspect_many(a, "equipment")),
                   "stop": self.stop_tool()}
            if single := self.proposal_tool("propose_link", self.propose).get("propose_link"):
                out["propose_link"] = Tool("성공한 검산별 T 번호와 E 근거 번호를 묶어 제안합니다.",
                    {"proposals": {"type": "array", "items": single.schema(), "minItems": 1, "maxItems": BATCH_TRIALS}}, self.propose_many)
            if self.can_trial() and len(self.active_targets()) >= 2:
                pair = Tool("", {"a": target, "b": target}, self.trial).schema()
                out["try_link"] = Tool("서로 다른 배관 끝의 접속 후보 쌍을 골라 각각 실제 계통으로 검산합니다.",
                    {"pairs": {"type": "array", "items": pair, "minItems": 1, "maxItems": BATCH_TRIALS}}, self.try_many)
            return out

        def initial():
            active = self.active_targets()
            evidence = [{"evidenceId": i, "target": t, "tool": tool, "fact": message}
                        for i, (tool, t, message, ok) in self.facts.items() if t in active and ok]
            return {"total": self.total, "ends": [self.describe(t) for t in self.active_targets()],
                    **({"confirmedMatches": [{"a": a, "b": b} for a, b in sorted(self.recommendation_pairs) if a in active and b in active]}
                       if not self.independent else {}),
                    "availableEvidence": evidence, "availableTrials": self.available_trials(), "resolvedCount": len(self.resolved)}
        report = self.finish(provider, tools, "LINKS", initial)
        report["linkProposals"] = [{"candidate": p["candidate"], "evidence": p["evidence"]} for p in self.proposals]
        if not self.evaluation:
            for p in self.proposals:
                if not any(r["candidate"] == p["candidate"] for r in self.candidates):
                    self.targets[p["targets"][0]][0]["graph"].setdefault("suggestions", []).append(p["row"])
        return report
