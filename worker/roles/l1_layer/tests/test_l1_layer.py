"""L1 계약 1.2 (LAYER_ROLE) 시험. 가짜 어댑터로 실행 틀(run_task)까지 돌린다. 모델, 네트워크 없음.

기준: AI 설계 v2 6.2 L1, 11.4 계약 1.2 L1 행, 개발 계획 7장 M2A L1 검사.
"""
from uuid import uuid4

from worker.gateway import harness
from worker.gateway.providers.fake import FakeProvider
from worker.roles import registry
from worker.roles.contract import DocumentRef, RoleLimits, schema_violations
from worker.roles.l1_layer.module import MODULE, diagram_copies
from worker.roles.testing import FakeContext

DOC = DocumentRef(id=uuid4(), role="DRAWING", file_name="sample.dwg", extension="dwg")
PIPE = {"name": "DVM_PIPE", "entityCounts": {"LWPOLYLINE": 125, "TEXT": 2}, "textSamples": ["Ø9.52", "Ø15.88 RG"]}
DRAIN = {"name": "드레인", "entityCounts": {"LINE": 40}, "textSamples": []}
LEGEND = {"name": "범례", "entityCounts": {"MTEXT": 3}, "textSamples": ["기호표\n① Ø9.52 액관"]}
EMPTY = {"name": "DEFPOINTS", "entityCounts": {}, "textSamples": []}


def layer(name, role, *evidence):
    return {"name": name, "role": role, "evidence": list(evidence), "sure": True, "reason": "시험 이유"}


def run(response, layers=(PIPE, DRAIN, LEGEND), limits=None):
    ctx = FakeContext(layers=list(layers), role_limits=limits)
    results = []
    for task in MODULE.prepare(ctx, DOC):
        results += harness.run_task(MODULE, task, FakeProvider(list(response)))
    return {r.pair_key: r for r in results}


def ok(*items):
    return {"task": "LAYER_ROLE", "layers": list(items)}


def test_registered_and_schema_in_allowed_subset():
    assert registry.discover()["L1"] is MODULE
    assert schema_violations(MODULE.schema) == []


def test_normal_candidates_are_pending():
    r = run([ok(layer("DVM_PIPE", "REFRIGERANT_PIPE", "Ø9.52"), layer("드레인", "DRAIN_PIPE"),
                layer("범례", "LEGEND_TABLE", "Ø9.52 액관"))])
    assert {k: (v.status, v.candidates["fake"].value["role"]) for k, v in r.items()} == {
        "DVM_PIPE": ("PENDING", "REFRIGERANT_PIPE"), "드레인": ("PENDING", "DRAIN_PIPE"), "범례": ("PENDING", "LEGEND_TABLE")}
    assert r["범례"].candidates["fake"].raw["evidence"] == ["Ø9.52 액관"]   # MTEXT 한 구절 인용


def test_thirteenth_role_holds_only_that_layer():
    r = run([ok(layer("DVM_PIPE", "GAS_PIPE", "Ø9.52"), layer("드레인", "DRAIN_PIPE"))])
    assert (r["DVM_PIPE"].hold_code, r["드레인"].status) == ("AI_OUT_OF_DOMAIN", "PENDING")


def test_evidence_not_in_text_samples_is_held():
    r = run([ok(layer("DVM_PIPE", "REFRIGERANT_PIPE", "Ø22.22"), layer("드레인", "DRAIN_PIPE", "D32"))])
    assert r["DVM_PIPE"].hold_code == r["드레인"].hold_code == "AI_NO_EVIDENCE"


def test_layer_with_text_needs_evidence():
    r = run([ok(layer("DVM_PIPE", "REFRIGERANT_PIPE"))])
    assert r["DVM_PIPE"].hold_code == "AI_NO_EVIDENCE"


def test_entity_kind_checks():
    no_line = {"name": "냉매", "entityCounts": {"TEXT": 1}, "textSamples": ["RG"]}
    no_text = {"name": "LEG", "entityCounts": {"INSERT": 4}, "textSamples": []}
    r = run([ok(layer("냉매", "REFRIGERANT_PIPE", "RG"), layer("LEG", "LEGEND_TABLE"), layer("드레인", "ROOM_NAME"))],
            layers=(no_line, no_text, DRAIN))
    assert {k: v.hold_code for k, v in r.items()} == {
        "냉매": "AI_OUT_OF_DOMAIN", "LEG": "AI_OUT_OF_DOMAIN", "드레인": "AI_OUT_OF_DOMAIN"}


def test_g2_wins_over_g3():
    r = run([ok(layer("드레인", "GAS_PIPE", "없는 글자"))])
    assert r["드레인"].hold_code == "AI_NO_EVIDENCE"


def test_unknown_name_dropped_and_duplicate_name_held():
    task, = MODULE.prepare(FakeContext(layers=[PIPE, DRAIN, LEGEND]), DOC)
    reply = ok(layer("없는레이어", "UNKNOWN"), layer("드레인", "DRAIN_PIPE"), layer("드레인", "UNKNOWN"))
    results = harness.run_task(MODULE, task, FakeProvider([reply]))
    assert [(r.pair_key, r.status, r.hold_code) for r in results] == [("드레인", "HELD", "AI_OUT_OF_DOMAIN")] * 2


def test_reason_is_not_compared_by_cross_check_and_is_cleaned():
    """판단 이유는 표시용이라 교차 확인(G5)에서 표현만 다르면 일치로 본다. 공백뿐이면 None, 길면 80자에서 자른다"""
    task, = MODULE.prepare(FakeContext(layers=[DRAIN]), DOC)
    a, b = layer("드레인", "DRAIN_PIPE"), layer("드레인", "DRAIN_PIPE")
    a["reason"], b["reason"] = "이름이 드레인", "레이어 이름 드레인"
    r, = harness.run_task(MODULE, task, FakeProvider([ok(a)], name="luna"), FakeProvider([ok(b)], name="haiku"))
    assert (r.status, r.agreed) == ("PENDING", True)
    assert MODULE.reason({"reason": " \n "}) is None and MODULE.reason({}) is None
    assert MODULE.reason({"reason": " 이름이\t드레인 " + "가" * 100}) == ("이름이 드레인 " + "가" * 100)[:80]


def test_format_error_is_asked_again_once():
    provider = FakeProvider([None, ok(layer("드레인", "DRAIN_PIPE"))])
    task, = MODULE.prepare(FakeContext(layers=[DRAIN]), DOC)
    results = harness.run_task(MODULE, task, provider)
    assert [r.status for r in results] == ["PENDING"] and len(provider.requests) == 2
    assert harness.run_task(MODULE, task, FakeProvider([{"task": "LAYER_ROLE"}, None]))[0].hold_code == "AI_NO_RESPONSE"


def test_empty_layers_are_not_sent():
    tasks = MODULE.prepare(FakeContext(layers=[EMPTY, DRAIN]), DOC)
    assert [list(t.private["layers"]) for t in tasks] == [["드레인"]]
    assert "DEFPOINTS" not in tasks[0].parts[0].text
    assert MODULE.prepare(FakeContext(layers=[EMPTY]), DOC) == []


def lay(name, **counts):
    return {"name": name, "entityCounts": counts, "textSamples": []}


def test_diagram_copies_are_not_sent_and_base_layers_are_sent():
    layers = [lay("LATS_EQ_IDU", INSERT=78), lay("LATS_EQ_IDU_DIA", INSERT=78),
              lay("LATS_PIPE_REFRIGERANT", LWPOLYLINE=168, LINE=17), lay("LATS_PIPE_REFRIGERANT_dia", LWPOLYLINE=148),
              lay("lats_eq_odu", INSERT=3), lay("LATS_EQ_ODU_DIA", INSERT=2)]
    assert diagram_copies(layers) == {"LATS_EQ_IDU_DIA", "LATS_PIPE_REFRIGERANT_dia", "LATS_EQ_ODU_DIA"}
    tasks = MODULE.prepare(FakeContext(layers=layers), DOC)
    assert [n for t in tasks for n in t.private["layers"]] == ["LATS_EQ_IDU", "LATS_PIPE_REFRIGERANT", "lats_eq_odu"]


def test_diagram_copy_is_kept_when_base_does_not_cover_it():
    layers = [lay("ALONE_DIA", LINE=1),                               # 기준 레이어 없음
              lay("EMPTY_BASE", LINE=0), lay("EMPTY_BASE_DIA", LINE=2),   # 기준에 개체 없음
              lay("BASE", LINE=1), lay("BASE_DIA", LINE=0),               # 사본에 개체 없음(로그에 남기지 않는다)
              lay("PIPE", LINE=10), lay("PIPE_DIA", LINE=3, TEXT=5),      # 기준에 없는 개체 종류
              lay("_DIA", LINE=4),                                        # 접미사만 있는 이름
              lay("P\u0131PE_DIA", LINE=1)]                               # 점 없는 ı: upper로는 PIPE와 같아지지만 다른 이름이다
    assert diagram_copies(layers) == set()
    assert [n for t in MODULE.prepare(FakeContext(layers=layers), DOC) for n in t.private["layers"]] == [
        "ALONE_DIA", "EMPTY_BASE_DIA", "BASE", "PIPE", "PIPE_DIA", "_DIA", "P\u0131PE_DIA"]


def test_diagram_named_layer_with_confirmed_plan_entities_is_kept():
    layers = [lay("PIPE", LINE=5), {**lay("PIPE_DIA", LINE=3), "cadEvidence": {"sheetPaths": {"newPlan": 1}}},
              lay("TAG", TEXT=4), {**lay("TAG_DIA", TEXT=3), "cadEvidence": {"sheetTexts": {"newPlan": 2}}}]
    assert diagram_copies(layers) == set()


def test_layers_split_when_prompt_too_long():
    many = [{"name": f"L{i:02}", "entityCounts": {"LINE": 1}, "textSamples": []} for i in range(30)]
    room = len(MODULE.system_prompt) + 400
    tasks = MODULE.prepare(FakeContext(layers=many, role_limits=RoleLimits(max_prompt_tokens=room)), DOC)
    assert len(tasks) > 1 and [t.target_key for t in tasks][:2] == ["layers#1", "layers#2"]
    assert [n for t in tasks for n in t.private["layers"]] == [x["name"] for x in many]
    assert all(len(t.parts[0].text) + len(MODULE.system_prompt) <= room for t in tasks)


def test_exact_fit_stays_in_one_task():
    """줄바꿈은 줄 사이에만 센다. 한도에 딱 맞으면 한 작업이다(PR 11A 버그 검토 8번)"""
    lines = MODULE.prepare(FakeContext(layers=[PIPE, DRAIN]), DOC)[0].parts[0].text
    room = len(MODULE.system_prompt) + len(lines)
    assert len(MODULE.prepare(FakeContext(layers=[PIPE, DRAIN], role_limits=RoleLimits(max_prompt_tokens=room)), DOC)) == 1


def test_long_samples_are_cut_and_still_count_as_evidence():
    """입력 한도에 맞춰 자른 예시에서 실제로 보낸 부분만 근거로 인정한다."""
    big = {"name": "메모", "entityCounts": {"MTEXT": 1}, "textSamples": ["가" * 100_000 + "보내지않은문자"]}
    task, = MODULE.prepare(FakeContext(layers=[big]), DOC)
    assert len(task.parts[0].text) + len(MODULE.system_prompt) <= RoleLimits().max_prompt_tokens
    r, = harness.run_task(MODULE, task, FakeProvider([ok(layer("메모", "ANNOTATION", "가" * 50))]))
    assert r.status == "PENDING"
    r, = harness.run_task(MODULE, task, FakeProvider([ok(layer("메모", "ANNOTATION", "보내지않은문자"))]))
    assert r.hold_code == "AI_NO_EVIDENCE"
    tiny = RoleLimits(max_prompt_tokens=len(MODULE.system_prompt) + 10)
    assert MODULE.prepare(FakeContext(layers=[big], role_limits=tiny), DOC) == []   # 잘라도 넘으면 보내지 않는다


def test_layer_count_per_task_is_capped_for_output_limit():
    """응답이 출력 한도를 넘지 않게 작업 하나의 레이어 수를 묶는다(버그 검토 9번)"""
    many = [{"name": f"L{i:04}", "entityCounts": {"LINE": 1}, "textSamples": []} for i in range(1000)]
    tasks = MODULE.prepare(FakeContext(layers=many), DOC)
    assert len(tasks) == 34 and max(len(t.private["layers"]) for t in tasks) == 30


def test_pipe_tag_with_attribute_definitions_only_passes_g3():
    """DVM_PIPE_MARK 레이어의 태그가 블록 속성 정의에만 있는 경우를 검사한다."""
    mark = {"name": "DVM_PIPE_MARK", "entityCounts": {"LWPOLYLINE": 77, "INSERT": 77, "ATTDEF": 2}, "textSamples": []}
    r = run([ok(layer("DVM_PIPE_MARK", "PIPE_TAG"))], layers=(mark,))
    assert r["DVM_PIPE_MARK"].status == "PENDING"


def test_provider_exception_is_logged_with_type(caplog):
    task, = MODULE.prepare(FakeContext(layers=[DRAIN]), DOC)
    r, = harness.run_task(MODULE, task, FakeProvider([RuntimeError("400 도면 글자")]))
    assert r.hold_code == "AI_NO_RESPONSE"
    assert "L1 layers#1 호출 실패 RuntimeError" in caplog.text and "도면 글자" not in caplog.text


# ---------- 두 모델 확인 (G5) ----------

def settled(luna, haiku, layers=(PIPE, DRAIN)):
    """두 모델의 응답으로 돌려 레이어별 (역할, 보류 코드)를 낸다. 응답이 None이면 그 모델은 답하지 못했다."""
    task, = MODULE.prepare(FakeContext(layers=list(layers)), DOC)
    results = harness.run_task(MODULE, task, FakeProvider([luna, luna], "luna"), FakeProvider([haiku, haiku], "haiku"))
    out = {}
    for r in results:
        _, c, hold = MODULE.settle(r, "luna")
        out[r.pair_key] = (c.value["role"], hold)
    return out


def test_same_role_agrees_even_if_evidence_sure_and_reason_differ():
    other = {**layer("DVM_PIPE", "REFRIGERANT_PIPE", "Ø15.88 RG"), "sure": False, "reason": "다른 이유"}
    assert settled(ok(layer("DVM_PIPE", "REFRIGERANT_PIPE", "Ø9.52")), ok(other)) == {"DVM_PIPE": ("REFRIGERANT_PIPE", None)}


def test_key_role_seen_by_either_model_is_held_when_they_differ():
    assert settled(ok(layer("드레인", "UNKNOWN")), ok(layer("드레인", "DRAIN_PIPE"))) == {"드레인": ("UNKNOWN", "AI_DISAGREE")}
    assert settled(ok(layer("드레인", "DRAIN_PIPE")), ok(layer("드레인", "UNKNOWN"))) == {"드레인": ("DRAIN_PIPE", "AI_DISAGREE")}


def test_other_roles_follow_primary_when_they_differ():
    assert settled(ok(layer("드레인", "ARCH_BACKGROUND")), ok(layer("드레인", "UNKNOWN"))) == {"드레인": ("ARCH_BACKGROUND", None)}
    # 주 모델의 답이 검사(G2)에 걸렸으면 그 보류는 남는다
    assert settled(ok(layer("드레인", "ARCH_BACKGROUND", "없는 글자")), ok(layer("드레인", "UNKNOWN")))["드레인"][1] == "AI_NO_EVIDENCE"


def test_silent_verifier_holds_key_roles_only():
    r = settled(ok(layer("DVM_PIPE", "REFRIGERANT_PIPE", "Ø9.52"), layer("드레인", "ARCH_BACKGROUND")), None)
    assert r == {"DVM_PIPE": ("REFRIGERANT_PIPE", "AI_NO_RESPONSE"), "드레인": ("ARCH_BACKGROUND", None)}
