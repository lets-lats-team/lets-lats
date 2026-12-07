"""L4 실내기 형식 정규화 시험. 네트워크 없음. 형식 이름은 실제 제품과 무관하게 지어 글자 목록에 기대지 않는지 본다."""
import json
from uuid import uuid4

from worker.roles import registry
from worker.roles.contract import DocumentRef
from worker.roles.l4_type.module import MAX_TEXTS, TEXT_CHARS, L4TypeModule
from worker.roles.testing import FakeContext, run_document

DOC = DocumentRef(id=uuid4(), role="DRAWING", file_name="d.dwg", extension="dwg")
TYPES = ("천장형 가", "벽형 나")


def answer(*pairs):
    return {"task": "UNIT_TYPE", "units": [{"no": no, "type": t} for no, t in pairs]}


def run(texts, luna, haiku):
    """두 모델의 응답으로 돌려 글자별 결과를 낸다."""
    _, results = run_document(L4TypeModule(texts, TYPES), FakeContext(), DOC,
                              lambda task, model: luna if model == "luna" else haiku, "luna", "haiku")
    return {r.pair_key: r for r in results}


def test_registered_and_idle_without_input():
    module = registry.discover()["L4"]
    assert module.prepare(FakeContext(), DOC) == []
    assert L4TypeModule(["처음 보는 이름"], ()).prepare(FakeContext(), DOC) == []      # 카탈로그가 없다


def test_same_answer_is_candidate_and_different_answer_keeps_both():
    r = run(["새이름1", "새이름2"], answer((1, "천장형 가"), (2, "천장형 가")), answer((1, "천장형 가"), (2, "벽형 나")))
    assert (r["새이름1"].status, r["새이름1"].agreed) == ("PENDING", True)
    assert (r["새이름2"].status, r["새이름2"].hold_code) == ("HELD", "AI_DISAGREE")
    assert {m: c.value["type"] for m, c in r["새이름2"].candidates.items()} == {"luna": "천장형 가", "haiku": "벽형 나"}


def test_unknown_is_allowed_and_name_outside_list_is_held():
    r = run(["가", "나"], answer((1, "UNKNOWN"), (2, "없는 형식")), answer((1, "UNKNOWN"), (2, "없는 형식")))
    assert (r["가"].status, r["가"].candidates["luna"].value["type"]) == ("PENDING", "UNKNOWN")
    assert (r["나"].status, r["나"].hold_code) == ("HELD", "AI_OUT_OF_DOMAIN")      # 둘이 같아도 목록 밖이면 보류


def test_one_model_silent_is_not_a_candidate():
    r = run(["가"], answer((1, "천장형 가")), {"틀린": "응답"})
    assert (r["가"].status, r["가"].hold_code) == ("HELD", "AI_NO_RESPONSE")


def test_unknown_number_is_dropped_and_missing_number_is_disagree():
    r = run(["가", "나"], answer((1, "천장형 가"), (9, "벽형 나")), answer((1, "천장형 가"), (2, "벽형 나")))
    assert set(r) == {"가", "나"} and r["나"].hold_code == "AI_DISAGREE"


def test_texts_are_cleaned_and_split_into_tasks():
    texts = ["  가  형 ", "가 형", "", "글" * (TEXT_CHARS + 1)] + [f"이름{i}" for i in range(MAX_TEXTS)]
    tasks = L4TypeModule(texts, TYPES).prepare(FakeContext(), DOC)
    assert [len(t.private["texts"]) for t in tasks] == [MAX_TEXTS, 1]
    lines = [json.loads(line) for line in tasks[0].parts[0].text.splitlines()]
    assert lines[0] == {"types": list(TYPES)} and lines[1] == {"no": 1, "text": "가 형"}
    assert tasks[1].private["texts"] == {1: f"이름{MAX_TEXTS - 1}"}
