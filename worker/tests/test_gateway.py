"""게이트웨이 시험 (PR 11A, M2A): 예산(G8), 형식 오류 재요청(G1), 호출 기록, 어댑터 응답 해석, 라우팅 설정. 네트워크 없음."""
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from uuid import uuid4

import anthropic
import httpx2
import openai
import pytest

from worker import __main__ as entry
from worker.gateway import harness
from worker.gateway.budget import Budget
from worker.gateway.context import WorkerContext
from worker.gateway.providers.common import ProviderError, ProviderRefused
from worker.gateway.providers.fake import FakeProvider
from worker.gateway.providers.haiku import HaikuProvider
from worker.gateway.providers.luna import LunaProvider
from worker.gateway.routing import Routing, key_problems
from worker.gateway.run import run_role
from worker.roles.contract import DocumentRef, Part, RoleLimits
from worker.roles.l1_layer.module import MODULE

DOC = DocumentRef(id=uuid4(), role="DRAWING", file_name="d.dwg", extension="dwg")
DRAIN = {"name": "드레인", "entityCounts": {"LINE": 4}, "textSamples": []}
OK = {"task": "LAYER_ROLE", "layers": [{"name": "드레인", "role": "DRAIN_PIPE", "evidence": [], "sure": True, "reason": "시험 이유"}]}
PRICES = {"fake": (0.10, 0.50)}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def ctx(layers=(DRAIN,), limits=None):
    return WorkerContext(uuid4(), list(layers), limits or RoleLimits())


class Spy(FakeProvider):
    """가짜 어댑터에 토큰 기록을 더한다."""

    def complete(self, system_prompt, schema, parts):
        self.usage = {"responseId": f"r{len(self.requests) + 1}", "tokensIn": 1000, "tokensOut": 200}
        return super().complete(system_prompt, schema, parts)


def test_normal_run_records_usage_in_call_meta():
    budget = Budget(150, 480, 1.0, PRICES)
    r, = run_role(MODULE, ctx(), DOC, Spy([OK]), budget)
    assert (r.status, r.candidates["fake"].value["role"]) == ("PENDING", "DRAIN_PIPE")
    assert [(c.response_id, c.tokens_in, c.tokens_out) for c in r.calls] == [("r1", 1000, 200)]
    assert budget.calls == 1 and budget.usd == pytest.approx((1000 * 0.10 + 200 * 0.50) / 1_000_000)


@pytest.mark.parametrize("budget", [
    Budget(1, 480, 1.0, PRICES),                 # 남은 호출 1회: G1 재요청 몫이 없다
    Budget(150, 480, 0.0, PRICES),               # 비용 상한 0
])
def test_exhausted_budget_before_prepare_calls_nothing(budget, monkeypatch):
    monkeypatch.setattr(MODULE, "prepare", lambda *a: pytest.fail("prepare를 부르면 안 된다"))
    provider = FakeProvider([OK])
    r, = run_role(MODULE, ctx(), DOC, provider, budget)
    assert (r.status, r.hold_code, r.calls) == ("HELD", "AI_BUDGET", []) and provider.requests == []


def test_time_budget_holds_later_tasks_without_calling():
    clock = Clock()
    budget = Budget(150, 480, 1.0, PRICES, clock)
    many = [{"name": f"L{i}", "entityCounts": {"LINE": 1}, "textSamples": []} for i in range(20)]
    limits = RoleLimits(max_prompt_tokens=len(MODULE.system_prompt) + 300)
    tasks = MODULE.prepare(ctx(many, limits), DOC)
    assert len(tasks) >= 2

    class Slow(FakeProvider):
        def complete(self, *a):
            clock.now += 500                     # 첫 호출이 시간 상한을 넘긴다
            return {"task": "LAYER_ROLE", "layers": []}

    results = run_role(MODULE, ctx(many, limits), DOC, Slow([]), budget)
    assert [r.hold_code for r in results] == ["AI_BUDGET"] * (len(tasks) - 1)     # 첫 작업은 후보 0건이라 결과 없음
    assert budget.calls == 1


def test_format_error_retried_once_then_no_response():
    assert run_role(MODULE, ctx(), DOC, FakeProvider([None, OK]), Budget(150, 480, 1.0, PRICES))[0].status == "PENDING"
    budget = Budget(150, 480, 1.0, PRICES)
    r, = run_role(MODULE, ctx(), DOC, FakeProvider([None, None]), budget)
    assert (r.hold_code, budget.calls, len(r.calls)) == ("AI_NO_RESPONSE", 2, 2)


def test_format_retry_stops_at_cost_limit():
    """첫 응답이 비용 상한을 넘기면 G1 재요청을 하지 않고 AI_BUDGET이다(PR 11A 버그 검토 3번)"""
    budget = Budget(150, 480, 0.0001, PRICES)
    provider = Spy([None, OK])                  # 첫 호출 $0.0002
    r, = run_role(MODULE, ctx(), DOC, provider, budget)
    assert (r.hold_code, len(provider.requests), budget.calls, len(r.calls)) == ("AI_BUDGET", 1, 1, 1)


def test_empty_answer_is_still_in_call_log():
    """후보 0건 응답은 결과가 없어도 예산 호출 기록에 남는다(PR 11A 버그 검토 12번)"""
    budget = Budget(150, 480, 1.0, PRICES)
    assert run_role(MODULE, ctx(), DOC, Spy([{"task": "LAYER_ROLE", "layers": []}]), budget) == []
    assert [(m, i, o) for m, _, i, o in budget.log] == [("fake", 1000, 200)]


def test_adapter_exception_is_no_response_and_still_counted():
    budget = Budget(150, 480, 1.0, PRICES)
    r, = run_role(MODULE, ctx(), DOC, FakeProvider([ProviderRefused("fake")]), budget)
    assert (r.hold_code, budget.calls) == ("AI_NO_RESPONSE", 1)


# ---------- 확인 모델 (G5) ----------

TWO = PRICES | {"check": (0.10, 0.50)}


def test_verifier_is_called_and_both_calls_are_counted():
    budget = Budget(150, 480, 1.0, TWO)
    r, = run_role(MODULE, ctx(), DOC, Spy([OK]), budget, Spy([OK], "check"))
    assert (r.status, r.agreed, [c.is_primary for c in r.calls]) == ("PENDING", True, [True, False])
    assert budget.calls == 2 and [m for m, *_ in budget.log] == ["fake", "check"]


def test_verifier_needs_budget_for_both_models():
    provider = FakeProvider([OK])
    r, = run_role(MODULE, ctx(), DOC, provider, Budget(3, 480, 1.0, TWO), FakeProvider([OK], "check"))   # 두 모델이면 최대 4회
    assert (r.hold_code, provider.requests) == ("AI_BUDGET", [])


@pytest.mark.parametrize("first, kept", [(OK, 1), (None, 1)])       # 확인 모델만 막힘, 주 모델 재요청부터 막힘
def test_cost_limit_before_verifier_holds_task_and_keeps_real_calls(first, kept):
    budget = Budget(150, 480, 0.0001, TWO)                           # 첫 호출 $0.0002
    verifier = Spy([OK], "check")
    r, = run_role(MODULE, ctx(), DOC, Spy([first, OK]), budget, verifier)
    assert (r.hold_code, len(r.calls), budget.calls, verifier.requests) == ("AI_BUDGET", kept, 1, [])


# ---------- 어댑터 응답 해석 (가짜 SDK 클라이언트) ----------

PARTS = [Part(kind="text", text="레이어 줄")]


def luna_resp(text="{}", status="completed", refusal=False):
    content = [NS(type="refusal" if refusal else "output_text")]
    return NS(id="resp_1", status=status, output_text=text, output=[NS(content=content)],
              usage=NS(input_tokens=11, output_tokens=7))


class Sdk:
    """responses.create, messages.create 둘 다 받는 가짜 SDK. 받은 인자를 남긴다."""

    def __init__(self, resp):
        self.resp, self.kwargs = resp, None
        self.responses = self.messages = self

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.resp


def test_luna_request_and_parsing():
    sdk = Sdk(luna_resp(json.dumps(OK)))
    p = LunaProvider("gpt-6-luna", max_tokens=4096, timeout_s=20, client=sdk)
    assert p.complete("시스템", MODULE.schema, PARTS) == OK
    assert p.usage == {"responseId": "resp_1", "tokensIn": 11, "tokensOut": 7}
    k = sdk.kwargs
    assert (k["store"], k["max_output_tokens"], k["reasoning"], k["input"]) == (False, 4096, {"effort": "low"}, "레이어 줄")
    assert k["text"]["format"]["strict"] is True and k["text"]["format"]["schema"] is MODULE.schema


@pytest.mark.parametrize("resp", [luna_resp("{깨진"), luna_resp(json.dumps(OK), status="incomplete")])
def test_luna_format_errors_return_none_with_usage(resp):
    p = LunaProvider("gpt-6-luna", 4096, 20, client=Sdk(resp))
    assert p.complete("s", {}, PARTS) is None and p.usage["tokensIn"] == 11


def test_luna_failed_status_raises_without_retry():
    """failed는 형식 오류가 아니라 공급사 실패다. 다시 묻지 않는다(PR 11A 버그 검토 5번)"""
    p = LunaProvider("gpt-6-luna", 4096, 20, client=Sdk(luna_resp(json.dumps(OK), status="failed")))
    with pytest.raises(ProviderError):
        p.complete("s", {}, PARTS)
    task, = MODULE.prepare(ctx(), DOC)
    r, = harness.run_task(MODULE, task, p)
    assert (r.hold_code, len(r.calls)) == ("AI_NO_RESPONSE", 1)


def test_luna_refusal_raises_even_when_completed():
    p = LunaProvider("gpt-6-luna", 4096, 20, client=Sdk(luna_resp("", refusal=True)))
    with pytest.raises(ProviderRefused):
        p.complete("s", {}, PARTS)
    assert p.usage["tokensOut"] == 7


def haiku_resp(text, stop="end_turn"):
    return NS(id="msg_1", stop_reason=stop, content=[NS(type="text", text=text)],
              usage=NS(input_tokens=13, output_tokens=5))


def test_haiku_request_and_parsing():
    sdk = Sdk(haiku_resp(json.dumps(OK)))
    p = HaikuProvider("claude-haiku-5-5", max_tokens=4096, timeout_s=20, client=sdk)
    assert p.complete("시스템", MODULE.schema, PARTS) == OK
    assert p.usage == {"responseId": "msg_1", "tokensIn": 13, "tokensOut": 5}
    k = sdk.kwargs
    assert (k["thinking"], k["max_tokens"], k["system"]) == ({"type": "disabled"}, 4096, "시스템")
    assert k["output_config"]["format"]["schema"] is MODULE.schema
    assert k["messages"] == [{"role": "user", "content": "레이어 줄"}] and "effort" not in k["output_config"]
    # 추론 강도를 주면 adaptive thinking과 그 강도로 부른다
    sdk = Sdk(haiku_resp(json.dumps(OK)))
    HaikuProvider("claude-haiku-5-5", 16000, 60, effort="low", client=sdk).complete("s", MODULE.schema, PARTS)
    assert sdk.kwargs["thinking"] == {"type": "adaptive"} and sdk.kwargs["output_config"]["effort"] == "low"


@pytest.mark.parametrize("resp", [haiku_resp("{깨진"), haiku_resp(json.dumps(OK), stop="max_tokens"),
                                  haiku_resp(json.dumps(OK), stop="model_context_window_exceeded")])
def test_haiku_format_errors_return_none(resp):
    assert HaikuProvider("claude-haiku-5-5", 4096, 20, client=Sdk(resp)).complete("s", {}, PARTS) is None


def test_haiku_refusal_raises():
    with pytest.raises(ProviderRefused):
        HaikuProvider("claude-haiku-5-5", 4096, 20, client=Sdk(haiku_resp("", stop="refusal"))).complete("s", {}, PARTS)


def test_adapter_usage_reaches_call_meta_through_harness():
    p = LunaProvider("gpt-6-luna", 4096, 20, client=Sdk(luna_resp(json.dumps(OK))))
    task, = MODULE.prepare(ctx(), DOC)
    r, = harness.run_task(MODULE, task, p)
    assert (r.calls[0].model, r.calls[0].response_id, r.calls[0].tokens_in) == ("gpt-6-luna", "resp_1", 11)


# ---------- 라우팅 설정 ----------

def test_routing_config_for_l1(monkeypatch):
    routing = Routing()
    assert routing.limits("L1") == RoleLimits(timeout_s=46, max_tokens=8192, max_prompt_tokens=100_000)
    assert (routing.primary("L1"), routing.model("luna"), routing.config["roles"]["L1"]["verifier"]) == ("luna", "gpt-6-luna", None)
    p = routing.provider("L1")
    assert (type(p), p.name, p.max_tokens, p._client) == (LunaProvider, "gpt-6-luna", 8192, None)   # SDK는 아직 없다
    assert type(routing.provider("L1", "haiku")) is HaikuProvider
    assert p.effort == "medium"                                 # L1은 medium으로 부른다(D-069)
    b = routing.budget()
    assert (b.max_calls, b.max_seconds, b.max_usd, b.prices["claude-haiku-5-5"]) == (150, 480, 1.0, (0.10, 0.50))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert routing.ready("L1") is False and routing.ready("L2") is False
    monkeypatch.setenv("OPENAI_API_KEY", "시험값")
    assert routing.ready("L1") is True


def test_routing_verifier_needs_its_key(monkeypatch):
    routing = Routing()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    assert (routing.verifier("L1"), routing.primary("L4"), routing.verifier("L4")) == (None, "luna", "haiku")
    v = routing.verifier_provider("L4")
    assert (type(v), v.effort, routing.verifier_provider("L1")) == (HaikuProvider, "low", None)
    assert routing.limits("L4") == RoleLimits(timeout_s=30, max_tokens=4096, max_prompt_tokens=100_000)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert routing.verifier("L4") is routing.verifier_provider("L4") is None


def test_routing_passes_role_effort_to_provider():
    config = json.loads(json.dumps(Routing().config))
    config["roles"]["L1"].pop("effort", None)
    assert (Routing(config).provider("L1").effort, Routing(config).provider("L1", "haiku").effort) == ("low", None)
    config["roles"]["L1"]["effort"] = "medium"
    routing = Routing(config)
    assert routing.provider("L1").effort == "medium"
    assert routing.provider("L1", "haiku").effort == "medium"
    assert routing.limits("L1") == RoleLimits(timeout_s=46, max_tokens=8192, max_prompt_tokens=100_000)


# ---------- 실제 호출 스크립트의 채점 (모델 없이) ----------

def test_l1_eval_scores_pending_matches_only(tmp_path, capsys):
    import importlib.util
    import ezdxf
    spec = importlib.util.spec_from_file_location("l1_eval", Path(__file__).resolve().parents[1] / "scripts" / "l1_eval.py")
    l1_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(l1_eval)
    doc = ezdxf.new()
    for name in ("PIPE", "DRAIN", "ARCH"):
        doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": name})
    doc.saveas(tmp_path / "d.dxf")
    (tmp_path / "a.json").write_text(json.dumps({"PIPE": "REFRIGERANT_PIPE", "DRAIN": "DRAIN_PIPE", "ARCH": "ARCH_BACKGROUND"}),
                                     encoding="utf-8")
    reply = {"task": "LAYER_ROLE", "layers": [
        {"name": "PIPE", "role": "REFRIGERANT_PIPE", "evidence": [], "sure": True, "reason": "시험 이유"},
        {"name": "DRAIN", "role": "GAS", "evidence": [], "sure": True, "reason": "시험 이유"},              # HELD는 틀림
        {"name": "0", "role": "UNKNOWN", "evidence": [], "sure": True, "reason": "시험 이유"}]}               # 입력에 없는 이름(0번은 개체가 없어 안 보냄)
    s = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json")], provider=Spy([reply], name="gpt-6-luna"))["runs"][0]
    assert (s["coreCorrect"], s["core"], s["correct"], s["total"]) == (1, 2, 1, 3)
    assert (s["calls"], s["tokensIn"], s["holds"], s["taskHolds"]) == (1, 1000, ["AI_OUT_OF_DOMAIN", "없음"], [])
    assert "핵심 정확도 1/2" in capsys.readouterr().out


def test_l1_eval_scores_diagram_copy_as_unknown(tmp_path):
    """계통도 사본은 모델에 보내지 않고 UNKNOWN으로 채점한다. 정답이 UNKNOWN이 아니면 틀림"""
    import importlib.util
    import ezdxf
    spec = importlib.util.spec_from_file_location("l1_eval", Path(__file__).resolve().parents[1] / "scripts" / "l1_eval.py")
    l1_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(l1_eval)
    doc = ezdxf.new()
    for name in ("PIPE", "PIPE_dia"):                          # 소문자 사본도 접미사 소계에서 빠져야 한다
        doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": name})
    doc.saveas(tmp_path / "d.dxf")
    (tmp_path / "a.json").write_text(json.dumps({"PIPE": "REFRIGERANT_PIPE", "PIPE_dia": "UNKNOWN"}), encoding="utf-8")
    reply = {"task": "LAYER_ROLE", "layers": [
        {"name": "PIPE", "role": "REFRIGERANT_PIPE", "evidence": [], "sure": True, "reason": "시험 이유"}]}
    s = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json"), "--exclude-suffix", "_DIA"],
                     provider=Spy([reply], name="gpt-6-luna"))["runs"][0]
    assert [(x["name"], x["status"], x["ok"]) for x in s["rows"]] == [
        ("PIPE", "PENDING", True), ("PIPE_dia", "제외(계통도 사본)", True)]
    assert (s["correct"], s["holds"], s["heldCount"]) == (2, [], 0)
    assert (s["subtotal"]["total"], s["subtotal"]["correct"]) == (1, 1)
    wrong = l1_eval.score({"PIPE_DIA": "REFRIGERANT_PIPE"}, [], excluded={"PIPE_DIA"})
    assert wrong["rows"][0]["ok"] is False and wrong["holds"] == []


def eval_once(tmp_path, provider):
    import importlib.util
    import ezdxf
    spec = importlib.util.spec_from_file_location("l1_eval", Path(__file__).resolve().parents[1] / "scripts" / "l1_eval.py")
    l1_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(l1_eval)
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "PIPE"})
    doc.saveas(tmp_path / "d.dxf")
    (tmp_path / "a.json").write_text(json.dumps({"PIPE": "REFRIGERANT_PIPE"}), encoding="utf-8")
    s = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json")], provider=provider)["runs"][0]
    return s, l1_eval.smoke_ok(s)


def test_l1_eval_shows_task_level_holds(tmp_path, capsys):
    """작업 단위 보류는 레이어 이름이 없어도 사유가 보이고 스모크 실패다(PR 11A 버그 검토 14, 15번)"""
    s, ok = eval_once(tmp_path, FakeProvider([RuntimeError("연결 오류")], name="gpt-6-luna"))
    assert s["taskHolds"] == [("layers#1", "AI_NO_RESPONSE")] and s["calls"] == 1 and ok is False
    assert "작업 layers#1 보류 AI_NO_RESPONSE" in capsys.readouterr().out


def test_l1_eval_smoke_needs_pending_and_tokens(tmp_path):
    pipe = {"task": "LAYER_ROLE", "layers": [{"name": "PIPE", "role": "REFRIGERANT_PIPE", "evidence": [], "sure": True, "reason": "시험 이유"}]}
    assert eval_once(tmp_path, Spy([pipe], name="gpt-6-luna"))[1] is True
    assert eval_once(tmp_path, FakeProvider([pipe], name="gpt-6-luna"))[1] is False       # 토큰 기록 없음
    s, ok = eval_once(tmp_path, Spy([{"task": "LAYER_ROLE", "layers": []}], name="gpt-6-luna"))
    assert (s["calls"], s["tokensIn"], ok) == (1, 1000, False)     # 후보 0건 응답도 호출은 센다(버그 검토 12번)


def test_l1_eval_repeats_and_writes_report_without_evidence(tmp_path, monkeypatch):
    """조건 비교(L1-ACCURACY): 회차별 정답 수와 평균, 접미사 소계를 파일로 남기고 근거 글자는 남기지 않는다"""
    import importlib.util
    import ezdxf
    spec = importlib.util.spec_from_file_location("l1_eval", Path(__file__).resolve().parents[1] / "scripts" / "l1_eval.py")
    l1_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(l1_eval)
    doc = ezdxf.new()
    doc.blocks.new("TAG").add_attdef("NAME", (0, 0))
    msp = doc.modelspace()
    msp.add_line((0, 0), (1, 0), dxfattribs={"layer": "PIPE"})
    msp.add_line((0, 0), (1, 0), dxfattribs={"layer": "PIPE_DIA"})
    msp.add_circle((0, 0), 1, dxfattribs={"layer": "PIPE_DIA"})     # 기준에 없는 개체 종류라 계통도 사본으로 빼지 않는다
    msp.add_blockref("TAG", (0, 0), dxfattribs={"layer": "ROOM"}).add_attrib("NAME", "비밀실명", dxfattribs={"layer": "ROOM"})
    doc.saveas(tmp_path / "d.dxf")
    (tmp_path / "a.json").write_text(json.dumps({"PIPE": "REFRIGERANT_PIPE", "PIPE_DIA": "UNKNOWN", "ROOM": "ROOM_NAME"}),
                                     encoding="utf-8")

    def reply(dia_role):
        extra = {"sure": True, "reason": "시험 이유"}
        return {"task": "LAYER_ROLE", "layers": [
            {"name": "PIPE", "role": "REFRIGERANT_PIPE", "evidence": [], **extra},
            {"name": "PIPE_DIA", "role": dia_role, "evidence": [], **extra},
            {"name": "ROOM", "role": "ROOM_NAME", "evidence": ["비밀실명"], **extra}]}
    out = tmp_path / "r.json"
    provider = Spy([reply("UNKNOWN"), reply("REFRIGERANT_PIPE")], name="gpt-6-luna")
    r = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json"), "--runs", "2", "--exclude-suffix", "_DIA",
                      "--effort", "medium", "--out", str(out)], provider=provider)
    assert r["correct"] == {"mean": 2.5, "min": 2, "max": 3, "values": [3, 2]}
    assert r["meanLatencyMs"] == round(sum(x["latencyMs"] for x in r["runs"]) / 2) and all(
        x["meanLatencyMs"] == round(x["latencyMs"] / x["calls"]) for x in r["runs"])
    assert r["subtotal"]["values"] == [2, 2] and (r["provider"], r["prompt"], r["effort"], r["attrib"]) == ("luna", "l1-v3", "medium", True)
    text = out.read_text(encoding="utf-8")
    assert json.loads(text)["correct"]["mean"] == 2.5 and "비밀실명" not in text
    # --effort는 설정을 바꿔 실제 어댑터 생성까지 간다. off는 설정의 effort를 지운다
    made = []
    monkeypatch.setattr(l1_eval.Routing, "provider", lambda self, role, name=None: made.append(
        (name, self.config["roles"][role].get("effort"))) or Spy([reply("UNKNOWN")], name="gpt-6-luna"))
    for effort in ("low", "off"):
        r = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json"), "--provider", "haiku", "--effort", effort,
                          "--max-tokens", "16000"])
        assert (r["prompt"], r["runs"][0]["calls"], r["correct"]["values"]) == ("l1-v3", 1, [3])    # 형식 재요청 없이 v3 응답을 채점
    assert made == [("haiku", "low"), ("haiku", None)]
    # 12종 밖 역할 값은 남기지 않고, 모델이 빠뜨린 레이어는 틀림이지만 보류로 세지 않는다
    leak = {"task": "LAYER_ROLE", "layers": [{"name": "PIPE", "role": "비밀역할", "evidence": [], "sure": True, "reason": "시험 이유"}]}
    r = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json")], provider=Spy([leak], name="gpt-6-luna"))["runs"][0]
    assert [x["role"] for x in r["rows"]] == ["(범위 밖)", None, None] and r["heldCount"] == 1 and r["correct"] == 0
    # 잘못된 인자, 생각 켠 Haiku에 출력 한도를 안 준 경우는 호출 전에 멈춘다
    for bad in (["--runs", "0"], ["--timeout", "0"], ["--timeout", "0.5"], ["--max-tokens", "0"],
                ["--provider", "haiku", "--effort", "low"]):
        with pytest.raises(SystemExit):
            l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json"), *bad])
    assert made == [("haiku", "low"), ("haiku", None)]                          # 위 경우는 어댑터를 만들지 않았다
    # 블록 속성 없이(기준 A) 요약하면 ROOM의 글자 예시가 없어 근거 "비밀실명"이 G2에 걸린다
    r = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json"), "--no-attrib"],
                     provider=Spy([reply("UNKNOWN")], name="gpt-6-luna"))
    assert [x["status"] for x in r["runs"][0]["rows"] if x["name"] == "ROOM"] == ["AI_NO_EVIDENCE"] and r["attrib"] is False
    # l1-v3: sure는 남기고 판단 이유는 남기지 않는다. 확인 필요는 모름(sure=false)과 보류(ROOM, G2)다
    v3 = {"task": "LAYER_ROLE", "layers": [
        {"name": "PIPE", "role": "REFRIGERANT_PIPE", "evidence": [], "sure": True, "reason": "이름과 선"},
        {"name": "PIPE_DIA", "role": "REFRIGERANT_PIPE", "evidence": [], "sure": False, "reason": "비밀이유"},
        {"name": "ROOM", "role": "ROOM_NAME", "evidence": ["없는 글자"], "sure": True, "reason": "비밀이유"}]}
    r = l1_eval.main([str(tmp_path / "d.dxf"), str(tmp_path / "a.json"), "--out", str(out)], provider=Spy([v3], name="gpt-6-luna"))
    assert [x["sure"] for x in r["runs"][0]["rows"]] == [True, False, True] and r["prompt"] == "l1-v3"
    assert [x["aiStatus"] for x in r["runs"][0]["rows"]] == ["SURE", "UNSURE", "HELD"]
    assert r["runs"][0]["flagged"] == {"count": 2, "wrong": 2, "flaggedWrong": 2, "right": 1, "flaggedRight": 0}
    # 규칙 4는 보류를 빼고 모름만 센다. 검사를 통과한 2개 중 틀린 PIPE_DIA 1개가 모름이다
    assert r["runs"][0]["unsure"] == {"count": 1, "wrong": 1, "unsureWrong": 1, "right": 1, "unsureRight": 0}
    assert "비밀이유" not in out.read_text(encoding="utf-8")


# ---------- 호출 실패 로그와 키 형식 검사 (AI-FAIL-LOG) ----------

DRAWING_TEXT = "도면 글자 비밀"


def status_error(sdk_error, headers, body, status=400):
    response = httpx2.Response(status, headers=headers, request=httpx2.Request("POST", "https://api.test/v1"))
    return sdk_error(DRAWING_TEXT, response=response, body=body)


def failure_log(error, caplog):
    task, = MODULE.prepare(ctx(), DOC)
    r, = harness.run_task(MODULE, task, FakeProvider([error]))
    assert r.hold_code == "AI_NO_RESPONSE"
    assert DRAWING_TEXT not in caplog.text
    return caplog.text


def test_anthropic_status_error_logs_request_id_and_error_type(caplog):
    e = status_error(anthropic.BadRequestError, {"request-id": "req_011CabCd9"},
                     {"type": "error", "error": {"type": "invalid_request_error", "message": DRAWING_TEXT}})
    assert "BadRequestError 400 요청ID=req_011CabCd9 오류종류=invalid_request_error" in failure_log(e, caplog)


def test_openai_status_error_logs_request_id_and_error_type(caplog):
    e = status_error(openai.AuthenticationError, {"x-request-id": "req_abc123"},
                     {"type": "invalid_request_error", "message": DRAWING_TEXT}, status=401)
    assert "AuthenticationError 401 요청ID=req_abc123 오류종류=invalid_request_error" in failure_log(e, caplog)


@pytest.mark.parametrize("sdk_error, status, body, kind", [
    (anthropic.ConflictError, 409, {"error": {"type": "conflict_error"}}, "conflict_error"),
    (openai.InternalServerError, 503, {"type": "service_unavailable_error"}, "service_unavailable_error")])
def test_documented_error_types_are_logged(sdk_error, status, body, kind, caplog):
    assert f"요청ID=없음 오류종류={kind}" in failure_log(status_error(sdk_error, {}, body, status), caplog)


@pytest.mark.parametrize("sdk_error, body", [(anthropic.BadRequestError, None), (openai.BadRequestError, None),
                                             (anthropic.BadRequestError, "깨진 JSON " + DRAWING_TEXT),
                                             (anthropic.BadRequestError, {"error": {"type": 400, "message": DRAWING_TEXT}}),
                                             (anthropic.BadRequestError, {"error": {"type": ["a"]}}),
                                             (openai.BadRequestError, {"type": {"x": 1}}),
                                             (openai.BadRequestError, {})])
def test_status_error_without_usable_body_logs_missing_id_and_unknown_type(sdk_error, body, caplog):
    log_text = failure_log(status_error(sdk_error, {}, body), caplog)
    assert "요청ID=없음 오류종류=알 수 없음" in log_text


@pytest.mark.parametrize("sdk_error, header, request_id, body", [
    (anthropic.BadRequestError, "request-id", DRAWING_TEXT.encode(), {"error": {"type": DRAWING_TEXT}}),
    (openai.BadRequestError, "x-request-id", DRAWING_TEXT.encode(), {"type": DRAWING_TEXT}),
    (anthropic.BadRequestError, "request-id", b"PIPE_101", {"error": {"type": "supply_air"}}),
    (openai.BadRequestError, "x-request-id", b"sk-TESTONLY", {"type": "no_key"}),
    (anthropic.BadRequestError, "request-id", b"req_" + b"a" * 97, {"error": {"type": "Bad Type"}}),
    (openai.BadRequestError, "x-request-id", b"req_a-b", {"type": "a" * 41})])
def test_injected_text_in_id_and_type_is_not_logged(sdk_error, header, request_id, body, caplog):
    log_text = failure_log(status_error(sdk_error, {header: request_id}, body), caplog)
    assert "요청ID=형식 밖 오류종류=알 수 없음" in log_text
    assert not any(w in log_text for w in ("PIPE_101", "supply_air", "sk-TESTONLY", "no_key"))


class StatusOnly(Exception):
    def __init__(self, status_code):
        self.status_code = status_code


class BrokenResponse(Exception):
    @property
    def response(self):
        raise RuntimeError("읽기 실패")


@pytest.mark.parametrize("status_code, shown", [(503, "StatusOnly 503"), ({"raw": "ALPHA_SECRET"}, "StatusOnly"),
                                                ("ALPHA_SECRET", "StatusOnly"), (True, "StatusOnly")])
def test_status_code_is_logged_only_when_integer(status_code, shown, caplog):
    log_text = failure_log(StatusOnly(status_code), caplog)
    assert shown in log_text and "ALPHA_SECRET" not in log_text and "True" not in log_text


def test_exception_whose_response_cannot_be_read_is_still_no_response(caplog):
    assert "BrokenResponse" in failure_log(BrokenResponse("x"), caplog)


def test_connection_error_and_timeout_log_only_exception_type(caplog):
    request = httpx2.Request("POST", "https://api.test/v1")
    log_text = failure_log(anthropic.APIConnectionError(message=DRAWING_TEXT, request=request), caplog)
    assert "APIConnectionError" in log_text and "요청ID" not in log_text
    caplog.clear()
    log_text = failure_log(openai.APITimeoutError(request=request), caplog)
    assert "APITimeoutError" in log_text and "요청ID" not in log_text


def test_weird_key_values_are_reported_by_name_only(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test ")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "\x1b[Csk-test")
    assert key_problems() == [("OPENAI_API_KEY", "공백"), ("ANTHROPIC_API_KEY", "제어 문자")]
    monkeypatch.setenv("OPENAI_API_KEY", "sk- test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-한글")
    assert key_problems() == [("OPENAI_API_KEY", "공백"), ("ANTHROPIC_API_KEY", "ASCII 밖 글자")]


def test_clean_empty_and_missing_keys_have_no_problem(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert key_problems() == []
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert key_problems() == []


@pytest.fixture
def restored_logging(monkeypatch):
    """main()이 바꾸는 환경 변수와 SDK 로거 수준을 시험 뒤 되돌린다"""
    monkeypatch.setenv("ANTHROPIC_LOG", "debug")
    monkeypatch.setenv("OPENAI_LOG", "debug")
    levels = {n: logging.getLogger(n).level for n in ("httpx2", "anthropic", "openai")}
    try:
        yield
    finally:
        for n, level in levels.items():
            logging.getLogger(n).setLevel(level)


@pytest.mark.parametrize("value, expected", [("\x1b[Csk-test", "제어 문자"), ("sk-test ", "공백"), ("sk-한글", "ASCII 밖 글자"), (None, None)])
def test_worker_start_logs_key_problem_without_key(value, expected, monkeypatch, caplog, restored_logging):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    if value:
        monkeypatch.setenv("ANTHROPIC_API_KEY", value)
    monkeypatch.setattr(entry, "Storage", lambda: (_ for _ in ()).throw(RuntimeError("시험용 중단")))
    with pytest.raises(RuntimeError):
        entry.main()
    errors = [r for r in caplog.records if r.levelname == "ERROR" and "ANTHROPIC_API_KEY" in r.getMessage()]
    assert (len(errors), "sk-test" in caplog.text, "sk-한글" in caplog.text, "\x1b" in caplog.text) == (1 if expected else 0, False, False, False)
    assert expected is None or expected in errors[0].getMessage()


# ---------- 지출 한도 원인 ----------

ANTHROPIC_LIMITS = ["You have reached your specified API usage limits. You will regain access on 2026-12-31.",
                    "You have reached your specified workspace API usage limits. You will regain access on 2026-12-31."]


def spend_limit_log(error, caplog):
    log_text = failure_log(error, caplog)
    assert "You have reached" not in log_text and "spend_limit" not in log_text
    return log_text


@pytest.mark.parametrize("message", ANTHROPIC_LIMITS)
def test_anthropic_spend_limit_cause_is_logged_as_fixed_label(message, caplog):
    e = status_error(anthropic.BadRequestError, {}, {"type": "error", "error": {"type": "invalid_request_error", "message": message}})
    assert "오류종류=invalid_request_error 원인=지출한도초과" in spend_limit_log(e, caplog)


@pytest.mark.parametrize("body, status", [
    ({"error": {"type": "invalid_request_error", "message": "messages: 형식 오류"}}, 400),
    ({"error": {"type": "invalid_request_error", "message": 123}}, 400),
    ({"error": {"type": "invalid_request_error"}}, 400),
    ({"error": {"type": "rate_limit_error", "message": ANTHROPIC_LIMITS[0]}}, 400),
    ({"error": {"type": "invalid_request_error", "message": ANTHROPIC_LIMITS[0]}}, 429)])
def test_anthropic_other_errors_have_no_spend_limit_cause(body, status, caplog):
    log_text = spend_limit_log(status_error(anthropic.APIStatusError, {}, {"type": "error", **body}, status), caplog)
    assert "원인=" not in log_text


class BrokenMessage(anthropic.BadRequestError):
    @property
    def api_message(self):
        raise RuntimeError("읽기 실패")

    @api_message.setter
    def api_message(self, value):      # SDK 생성자가 값을 넣을 수 있게 둔다
        pass


def test_unreadable_api_message_still_ends_as_no_response(caplog):
    assert "BrokenMessage" in failure_log(status_error(BrokenMessage, {}, {"error": {"type": "invalid_request_error"}}), caplog)


def test_unreadable_api_message_keeps_rest_of_status_detail(caplog):
    e = status_error(BrokenMessage, {"request-id": "req_011ABC"}, {"error": {"type": "invalid_request_error"}})
    log_text = failure_log(e, caplog)
    assert "BrokenMessage 400 요청ID=req_011ABC 오류종류=invalid_request_error" in log_text and "원인=" not in log_text


@pytest.mark.parametrize("code", ["organization_spend_limit_exceeded", "project_spend_limit_exceeded", "api_key_spend_limit_exceeded"])
def test_openai_spend_limit_codes_are_logged_as_fixed_label(code, caplog):
    e = status_error(openai.RateLimitError, {}, {"type": "insufficient_quota", "code": code, "message": DRAWING_TEXT}, status=429)
    assert "오류종류=insufficient_quota 원인=지출한도초과" in spend_limit_log(e, caplog)


@pytest.mark.parametrize("code", ["insufficient_quota", "rate_limit_exceeded", None, 7, ["x"]])
def test_openai_other_codes_have_no_spend_limit_cause(code, caplog):
    e = status_error(openai.RateLimitError, {}, {"type": "insufficient_quota", "code": code}, status=429)
    assert "원인=" not in failure_log(e, caplog)


# ---------- SDK 로그가 요청 본문과 상태 문구를 남기지 않게 한다 ----------

SDK_CALLS = '''
import sys
import httpx2
def handler(request):
    print("HTTP_CALLED", PROVIDER, flush=True)
    return httpx2.Response(400, extensions={"reason_phrase": b"sk-TESTONLY"}, json={"type": "error", "error": {"type": "invalid_request_error", "message": "x"}})
def run():
    import anthropic, openai
    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    if PROVIDER == "anthropic":
        call = lambda: anthropic.Anthropic(api_key="k", max_retries=0, http_client=http).messages.create(
            model="m", max_tokens=5, messages=[{"role": "user", "content": "PIPE101"}])
    else:
        call = lambda: openai.OpenAI(api_key="k", max_retries=0, http_client=http).responses.create(model="m", input="PIPE101")
    try:
        call()
    except Exception:
        pass
'''


def sdk_log_output(provider, setup_first, sdk_first):
    """setup_first가 None이면 워커 로그 설정 없이 돌린다. 가짜 서버가 실제로 불렸는지 표식으로 확인한다"""
    steps = [f"PROVIDER = {provider!r}"]
    if setup_first is not None:
        steps.append("from worker.__main__ import setup_logging")
    if sdk_first:
        steps.append("import anthropic, openai")
    if setup_first:
        steps.append("setup_logging()")
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "ANTHROPIC_LOG": "debug", "OPENAI_LOG": "debug", "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", "\n".join(steps) + SDK_CALLS + "\nrun()\n"], env=env,
                          capture_output=True, text=True, encoding="utf-8", cwd=root, timeout=120)
    assert done.returncode == 0, done.stderr
    assert f"HTTP_CALLED {provider}" in done.stdout, done.stderr
    return done.stdout + done.stderr


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_sdk_debug_env_would_log_status_phrase(provider):
    """대조군: 로그 설정을 하지 않으면 실제로 새어 나가는 환경이다(아래 시험이 의미가 있게 한다)"""
    assert "sk-TESTONLY" in sdk_log_output(provider, None, False)


def test_anthropic_debug_env_would_log_request_body():
    assert "PIPE101" in sdk_log_output("anthropic", None, False)


@pytest.mark.parametrize("sdk_first", [False, True])
@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_worker_logging_setup_hides_sdk_request_body_and_status_phrase(provider, sdk_first):
    output = sdk_log_output(provider, True, sdk_first)
    assert "PIPE101" not in output and "sk-TESTONLY" not in output
