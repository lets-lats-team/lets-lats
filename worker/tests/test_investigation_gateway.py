from collections import deque

import pytest

from worker.gateway.budget import Budget
from worker.gateway.investigation import Tool, run_investigation


class Model:
    name = "test"

    def __init__(self, steps):
        self.steps = deque(steps)
        self.requests = []
        self.usage = None

    def tool_step(self, prompt, data, tools, timeout):
        self.requests.append(data)
        self.usage = {"tokensIn": 100, "tokensOut": 20}
        result = self.steps.popleft()
        if isinstance(result, Exception):
            raise result
        return result


def call(name, **arguments):
    return {"name": name, "arguments": arguments}


def test_model_selects_different_tools_after_failed_trial():
    events = []
    tools = {
        "try": Tool("시험", {"target": {"type": "string"}}, lambda a: {"ok": False, "fact": "검산 실패"}),
        "look": Tool("보기", {}, lambda a: {"ok": True, "fact": "계통도 확인"}),
        "stop": Tool("종료", {}, lambda a: {"ok": True, "stop": True, "fact": "확인 종료"}),
    }
    model = Model([call("try", target="1"), call("look"), call("stop")])
    budget = Budget(5, 30, 1, {"test": (1, 1)})
    outcome = run_investigation(model, budget, tools, {}, lambda: events.append("lease"), max_calls=5)
    assert outcome["status"] == "STOPPED"
    assert [s["tool"] for s in outcome["steps"]] == ["try", "look", "stop"]
    assert model.requests[1]["history"][0]["result"]["ok"] is False
    assert budget.calls == 3 and budget.usd > 0 and len(events) >= 6


@pytest.mark.parametrize("steps,limit,expected", [
    ([call("look"), call("look"), call("look")], 8, "REPEATED"),
    ([call("look")], 1, "BUDGET"),
    ([None], 8, "NO_RESPONSE"),
    ([RuntimeError("모델 오류")], 8, "NO_RESPONSE"),
    ([call("other"), call("look", extra="없는 값"), call("stop")], 8, "STOPPED"),
])
def test_limits_and_invalid_tools(steps, limit, expected):
    executed = []
    tools = {"look": Tool("보기", {}, lambda a: executed.append(a) or {"ok": True}),
             "stop": Tool("종료", {}, lambda a: {"ok": True, "stop": True})}
    budget = Budget(limit, 30, 1, {"test": (1, 1)})
    result = run_investigation(Model(steps), budget, tools, {}, lambda: None, max_calls=8)
    assert result["status"] == expected
    assert len(executed) <= 1 and budget.calls <= limit


def test_lost_lease_does_not_execute_model_tool():
    calls, executed = [], []

    def checkpoint():
        calls.append(True)
        if len(calls) > 1:
            raise RuntimeError("lease lost")

    with pytest.raises(RuntimeError, match="lease lost"):
        run_investigation(Model([call("look")]), Budget(5, 30, 1, {"test": (1, 1)}),
                          {"look": Tool("조회", {}, lambda a: executed.append(a) or {"ok": True})}, {}, checkpoint)
    assert not executed


def test_duplicate_request_gets_one_chance_to_choose_another_tool():
    executed = []
    tools = {"look": Tool("조회", {}, lambda a: executed.append(a) or {"ok": True, "evidenceId": "E1"}),
             "stop": Tool("종료", {}, lambda a: {"ok": True, "stop": True})}
    model = Model([call("look"), call("look"), call("stop")])
    result = run_investigation(model, Budget(5, 30, 1, {"test": (1, 1)}), tools, {}, lambda: None)
    assert result["status"] == "STOPPED" and len(executed) == 1
    assert model.requests[-1]["history"][-1]["result"]["previousResult"]["evidenceId"] == "E1"


def test_final_allowed_call_can_save_its_result():
    saved = []
    tool = Tool("제안", {}, lambda a: saved.append(a) or {"ok": True})
    run_investigation(Model([call("save")]), Budget(1, 30, 1, {"test": (1, 1)}),
                      {"save": tool}, {}, lambda: None)
    assert saved == [{}]


def test_tool_data_error_returns_to_model_without_discarding_steps():
    def bad(args):
        raise TypeError('invalid')

    tools = {'look': Tool('조회', {}, lambda a: {'ok': True, 'fact': '원본 확인'}),
             'bad': Tool('검산', {}, bad), 'stop': Tool('종료', {}, lambda a: {'ok': True, 'stop': True})}
    result = run_investigation(Model([call('look'), call('bad'), call('stop')]), Budget(5, 30, 1, {'test': (1, 1)}),
                               tools, {}, lambda: None)
    assert [s['ok'] for s in result['steps']] == [True, False, True]
