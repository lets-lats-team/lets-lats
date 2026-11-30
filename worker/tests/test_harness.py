"""가짜 어댑터로 역할 모듈을 돌리는 실행 틀: 정상, G1 재요청, G1 두 번 실패, 판독 불가, G2, 키 중복, 빈 문서."""
import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest

from worker.gateway.harness import run_document
from worker.gateway.providers.fake import FakeProvider
from worker.roles.contract import DocumentRef, RoleInputError
from worker.roles.testing import FakeContext

TEXT = "제2조 공사 방식\n실외기는 기존 배관을 재사용한다.\n모델은 RPUW082X9V로 한다."


def _load_example():
    path = Path(__file__).parent / "fixtures" / "roles" / "example" / "module.py"
    spec = importlib.util.spec_from_file_location("example_role", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.MODULE


MODULE = _load_example()


@pytest.fixture
def doc_and_ctx(tmp_path):
    doc = DocumentRef(id=uuid4(), role="SPEC", file_name="spec.pdf", extension="pdf")
    f = tmp_path / "spec.txt"
    f.write_text(TEXT, encoding="utf-8")
    return doc, FakeContext(paths={doc.id: f})


def rule(attribute, value, quote):
    return {"attribute": attribute, "value": value, "quote": quote}


def ok(*rules_):
    return {"unreadable": False, "rules": list(rules_)}


def test_valid_response_gives_pending_results(doc_and_ctx):
    doc, ctx = doc_and_ctx
    fake = FakeProvider([ok(rule("piping_mode", "REUSE_PIPE", "기존 배관을 재사용한다"),
                            rule("model", "RPUW082X9V", "모델은 RPUW082X9V로 한다"))])
    results = run_document(MODULE, ctx, doc, fake)
    assert [(r.pair_key, r.status, r.hold_code) for r in results] == [
        ("piping_mode", "PENDING", None), ("model", "PENDING", None)]
    assert len(fake.requests) == 1 and results[0].agreed is None
    assert results[0].source.document_id == doc.id
    assert results[0].candidates["fake"].evidence[0].quote == "기존 배관을 재사용한다"


def test_schema_failure_is_asked_again_once(doc_and_ctx):
    doc, ctx = doc_and_ctx
    fake = FakeProvider([{"rules": "틀린 형식"}, ok(rule("model", "RPUW082X9V", "RPUW082X9V"))])
    results = run_document(MODULE, ctx, doc, fake)
    assert [(r.status, r.hold_code) for r in results] == [("PENDING", None)]
    assert len(fake.requests) == 2 and len(results[0].calls) == 2


def test_null_response_is_asked_again_in_the_same_task(doc_and_ctx):
    doc, ctx = doc_and_ctx
    fake = FakeProvider([None, ok(rule("model", "RPUW082X9V", "RPUW082X9V"))])
    results = run_document(MODULE, ctx, doc, fake)
    assert [(r.status, len(r.calls)) for r in results] == [("PENDING", 2)]


def test_two_schema_failures_give_no_response(doc_and_ctx):
    doc, ctx = doc_and_ctx
    fake = FakeProvider([{"rules": []}, {"unreadable": "아니요", "rules": []}])
    results = run_document(MODULE, ctx, doc, fake)
    assert [(r.pair_key, r.status, r.hold_code, r.candidates) for r in results] == [
        (None, "HELD", "AI_NO_RESPONSE", {})]
    assert len(fake.requests) == 2


def test_provider_error_holds_that_task_and_keeps_call_record(doc_and_ctx):
    doc, ctx = doc_and_ctx
    fake = FakeProvider([TimeoutError("응답 없음")])
    results = run_document(MODULE, ctx, doc, fake)
    assert [(r.status, r.hold_code, len(r.calls)) for r in results] == [("HELD", "AI_NO_RESPONSE", 1)]


def test_capacity_must_be_a_number_g3(doc_and_ctx):
    doc, ctx = doc_and_ctx
    text = "실내기 용량은 28 kW 이하로 한다"
    f = ctx.document_path(doc.id)
    f.write_text(text, encoding="utf-8")
    fake = FakeProvider([ok(rule("capacity_kw", "28", text)), ok(rule("capacity_kw", "abc", text))])
    good = run_document(MODULE, ctx, doc, fake)
    bad = run_document(MODULE, ctx, doc, fake)
    assert [(r.status, r.candidates["fake"].value["value"]) for r in good] == [("PENDING", 28.0)]
    assert [(r.status, r.hold_code) for r in bad] == [("HELD", "AI_OUT_OF_DOMAIN")]


def test_unreadable_response_is_held(doc_and_ctx):
    doc, ctx = doc_and_ctx
    results = run_document(MODULE, ctx, doc, FakeProvider([{"unreadable": True, "rules": []}]))
    assert [(r.status, r.hold_code) for r in results] == [("HELD", "AI_UNREADABLE")]


def test_quote_not_in_source_is_held(doc_and_ctx):
    doc, ctx = doc_and_ctx
    results = run_document(MODULE, ctx, doc, FakeProvider([ok(rule("model", "XYZ", "모델은 XYZ로 한다"))]))
    assert [(r.status, r.hold_code) for r in results] == [("HELD", "AI_NO_EVIDENCE")]


def test_duplicate_pair_keys_are_out_of_domain_but_keep_higher_priority(doc_and_ctx):
    doc, ctx = doc_and_ctx
    fake = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"), rule("model", "XYZ", "없는 인용문"))])
    results = run_document(MODULE, ctx, doc, fake)
    assert [r.hold_code for r in results] == ["AI_OUT_OF_DOMAIN", "AI_NO_EVIDENCE"]


def test_no_candidates_follow_allow_empty(doc_and_ctx, monkeypatch):
    doc, ctx = doc_and_ctx
    assert run_document(MODULE, ctx, doc, FakeProvider([ok()])) == []
    monkeypatch.setattr(MODULE, "allow_empty", False)
    results = run_document(MODULE, ctx, doc, FakeProvider([ok()]))
    assert [(r.pair_key, r.status, r.hold_code, r.candidates) for r in results] == [
        (None, "HELD", "AI_UNREADABLE", {})]


def test_empty_document_raises_role_input_error(tmp_path):
    doc = DocumentRef(id=uuid4(), role="SPEC", file_name="empty.pdf", extension="pdf")
    f = tmp_path / "empty.txt"
    f.write_text("  \n", encoding="utf-8")
    with pytest.raises(RoleInputError) as e:
        run_document(MODULE, FakeContext(paths={doc.id: f}), doc, FakeProvider([]))
    assert e.value.code == "EMPTY" and e.value.document_id == doc.id


@pytest.mark.parametrize("layer", [
    {"name": None, "entityCounts": {}, "textSamples": []},
    {"name": "A", "entityCounts": {"LINE": "many"}, "textSamples": []},
    {"name": "A", "entityCounts": {"LINE": True}, "textSamples": []},
    {"name": "A", "entityCounts": {"LINE": -1}, "textSamples": []},
    {"name": "A", "entityCounts": {}, "textSamples": [None]},
    {"name": "A", "entityCounts": {}, "textSamples": ["t"] * 11},
    {"name": "A", "textSamples": []},
])
def test_fake_context_accepts_only_contract_layer_summary(layer):
    with pytest.raises(ValueError):
        FakeContext(layers=[layer])


def test_fake_context_keeps_valid_layer_summary():
    layers = [{"name": "냉매", "entityCounts": {"LWPOLYLINE": 12}, "textSamples": ["Ø9.52"]}]
    assert FakeContext(layers=layers).layer_summary() == layers


# ---- 교차 확인(G5): 확인 모델을 주면 pair_key로 짝지어 value를 비교한다 ----

def test_cross_check_agreement_and_disagreement(doc_and_ctx):
    from worker.gateway.harness import run_task
    doc, ctx = doc_and_ctx
    task = MODULE.prepare(ctx, doc)[0]
    a = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"), rule("piping_mode", "REUSE_PIPE", "재사용한다"))],
                     name="haiku")
    b = FakeProvider([ok(rule("model", " RPUW082X9V ", "RPUW082X9V"), rule("piping_mode", "NEW_ROUTE", "재사용한다"))],
                     name="luna")
    res = {r.pair_key: r for r in run_task(MODULE, task, a, b)}
    assert (res["model"].status, res["model"].agreed, set(res["model"].candidates)) == ("PENDING", True, {"haiku", "luna"})
    assert (res["piping_mode"].hold_code, res["piping_mode"].agreed) == ("AI_DISAGREE", False)
    assert [c.is_primary for c in res["model"].calls] == [True, False]


def test_cross_check_one_sided_candidate_is_disagree(doc_and_ctx):
    from worker.gateway.harness import run_task
    doc, ctx = doc_and_ctx
    task = MODULE.prepare(ctx, doc)[0]
    a = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"))], name="haiku")
    b = FakeProvider([ok()], name="luna")
    assert [(r.hold_code, r.agreed) for r in run_task(MODULE, task, a, b)] == [("AI_DISAGREE", False)]


def test_cross_check_one_model_silent_keeps_other_candidates(doc_and_ctx):
    from worker.gateway.harness import run_task
    doc, ctx = doc_and_ctx
    task = MODULE.prepare(ctx, doc)[0]
    a = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"))], name="haiku")
    b = FakeProvider([TimeoutError("응답 없음")], name="luna")
    res = run_task(MODULE, task, a, b)
    assert [(r.hold_code, set(r.candidates)) for r in res] == [("AI_NO_RESPONSE", {"haiku"})]


def test_testing_helpers_take_call_function(doc_and_ctx):
    from worker.roles.testing import run_document, run_task
    doc, ctx = doc_and_ctx
    seen = []

    def call(task, model):
        seen.append(model)
        return ok(rule("model", "RPUW082X9V", "RPUW082X9V"))
    tasks, results = run_document(MODULE, ctx, doc, call, "haiku")
    assert len(tasks) == 1 and [(r.status, r.agreed) for r in results] == [("PENDING", None)]
    assert [(r.status, r.agreed) for r in run_task(MODULE, tasks[0], call, "haiku", "luna")] == [("PENDING", True)]
    assert seen == ["haiku", "haiku", "luna"]


def test_cross_check_does_not_pair_duplicate_keys(doc_and_ctx):
    from worker.gateway.harness import run_task
    doc, ctx = doc_and_ctx
    task = MODULE.prepare(ctx, doc)[0]
    a = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"), rule("model", "XYZ", "RPUW082X9V"))], name="haiku")
    b = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"))], name="luna")
    res = run_task(MODULE, task, a, b)
    assert sorted((r.hold_code, r.agreed, *r.candidates) for r in res) == [
        ("AI_DISAGREE", False, "luna"), ("AI_OUT_OF_DOMAIN", False, "haiku"), ("AI_OUT_OF_DOMAIN", False, "haiku")]


def test_cross_check_skips_tasks_not_affecting_output(doc_and_ctx):
    from worker.gateway.harness import run_task
    doc, ctx = doc_and_ctx
    task = MODULE.prepare(ctx, doc)[0].model_copy(update={"affects_output": False})
    a = FakeProvider([ok(rule("model", "RPUW082X9V", "RPUW082X9V"))], name="haiku")
    b = FakeProvider([], name="luna")
    res = run_task(MODULE, task, a, b)
    assert [(r.status, r.agreed) for r in res] == [("PENDING", None)] and b.requests == []


def test_cross_check_rejects_same_model_names(doc_and_ctx):
    from worker.gateway.harness import run_task
    doc, ctx = doc_and_ctx
    task = MODULE.prepare(ctx, doc)[0]
    with pytest.raises(ValueError):
        run_task(MODULE, task, FakeProvider([], name="haiku"), FakeProvider([], name="haiku"))
