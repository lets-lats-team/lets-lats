"""장비 단서가 필요한 레이어와 기존 입력을 보존해야 하는 경우."""
import json
from uuid import uuid4

import ezdxf
import pytest

from worker.cad import layer_summary
from worker.gateway.context import WorkerContext
from worker.roles.contract import DocumentRef, RoleLimits
from worker.roles.l1_layer.module import L1LayerModule
from worker.roles.testing import FakeContext

MODULE = L1LayerModule("l1-v4")


def drawing(names, layer="Mixed", texts=()):
    doc = ezdxf.new()
    space = doc.modelspace()
    for name in names:
        if not doc.blocks.get(name):
            doc.blocks.new(name).add_circle((0, 0), 1)
        space.add_blockref(name, (0, 0), dxfattribs={"layer": layer})
    for text in texts:
        space.add_text(text, dxfattribs={"layer": layer.upper()})
    return doc


def request(row, module=MODULE, limit=100000):
    ctx = FakeContext(layers=[row], role_limits=RoleLimits(max_prompt_tokens=limit))
    doc = DocumentRef(id=uuid4(), role="DRAWING", file_name="a.dxf", extension="dxf")
    task, = module.prepare(ctx, doc)
    return json.loads(task.parts[0].text), task.private["layers"][row["name"]]


def summary(doc):
    return next(x for x in layer_summary(doc, equipment=True) if x["name"].lower() == "mixed")


@pytest.mark.parametrize("names", [("전용_실내기", "EHP-20HP"), ("EHP-20HP", "전용_실내기")])
def test_capacity_in_full_layer_preserves_evidence_and_private_names(names):
    doc = drawing(names, texts=[f"제목 {i}" for i in range(10)] + ["2.5HP", "2.5HP"])
    row = summary(doc)
    plain = next(x for x in layer_summary(doc) if x["name"].lower() == "mixed")
    sent, used = request(row)
    assert sent["equipmentHints"] == {"unitBlocks": 1, "formBlocks": 0, "hpBlocks": 1, "hpTexts": 2}
    assert sent["textSamples"] == used["textSamples"] == plain["textSamples"][:9] + ["2.5HP"]
    assert "전용" not in str(sent) and "20HP" not in str(sent)
    assert request(row, L1LayerModule("l1-v3")) == (plain, plain)
    limit = len(MODULE.system_prompt) + len(json.dumps(plain, ensure_ascii=False))
    assert request(row, limit=limit) == (plain, plain)
    ctx = WorkerContext(uuid4(), [row], RoleLimits(max_prompt_tokens=limit))
    assert ctx.count_tokens(MODULE.system_prompt) <= ctx.count_tokens(L1LayerModule("l1-v3").system_prompt)


@pytest.mark.parametrize("names", [
    ["48HP", "12HP"], ["12HP 실외기", "12HP 실외기"], ["4way 밸브", "15HP"],
    ["냉매 분기관 실내기", "12HP"], ["기존 실외기", "12HP"], ["1way 리모컨", "12HP"],
    ["실내기", "철거 12HP"], ["실내기", "A12HPXXXX"], ["카세트", "12HP 기호표"],
])
def test_unrelated_or_repeated_symbols_do_not_supply_hints(names):
    doc = drawing(names, texts=["4.0HP"])
    assert layer_summary(doc, equipment=True) == layer_summary(doc)


@pytest.mark.parametrize("layer", ["분기관", "분지관", "밸브", "취출구", "diffuser"])
def test_auxiliary_layer_does_not_supply_hints(layer):
    doc = drawing(["실내기", "12HP"], layer=layer)
    assert layer_summary(doc, equipment=True) == layer_summary(doc)


def test_form_and_range_without_text_and_nested_blocks():
    doc = drawing(["4way카셋트정면도", "EHP-40~46HP"])
    row = summary(doc)
    assert row["equipmentHints"]["formBlocks"] == 1 and row["textSamples"] == []
    doc.modelspace().add_text("장비일람표", dxfattribs={"layer": "Mixed"})
    assert "equipmentHints" not in summary(doc)
    doc = drawing(["실내기", "컨테이너"])
    doc.blocks.new("40HP").add_circle((0, 0), 1)
    doc.blocks.get("컨테이너").add_blockref("40HP", (0, 0), dxfattribs={"layer": "Mixed"})
    assert "equipmentHints" not in summary(doc)


def test_form_has_to_come_from_a_block_and_not_the_layer():
    doc = drawing(["기호1", "12HP"], layer="실내기")
    assert layer_summary(doc, equipment=True) == layer_summary(doc)


def select(layers, module=MODULE, limit=100000):
    ctx = WorkerContext(uuid4(), layers, RoleLimits(max_prompt_tokens=limit))
    doc = DocumentRef(id=uuid4(), role="DRAWING", file_name="a.dxf", extension="dxf")
    return module.for_layers(ctx, doc)


def test_only_hint_over_limit_restores_previous_prompt_and_rows():
    row = summary(drawing(["실내기", "12HP"], texts=[str(i) for i in range(10)] + ["12HP"]))
    plain = row["_original"]
    other = {**plain, "name": "other"}
    # 두 지침의 길이를 맞춰 예시는 들어가고 추가 단서만 넘치는 경계를 만든다.
    module = L1LayerModule("l1-v4")
    module.system_prompt = L1LayerModule("l1-v3").system_prompt
    ctx = WorkerContext(uuid4(), [row, other], RoleLimits(max_prompt_tokens=100000))
    limit = ctx.count_tokens(module.system_prompt) + ctx.count_tokens(json.dumps(plain, ensure_ascii=False))
    selected, tasks = select([row, other], module, limit)
    assert selected.prompt_version == "l1-v3"
    assert [json.loads(t.parts[0].text) for t in tasks] == [plain, other]


def test_unchanged_drawing_uses_the_previous_request_without_mutating_module():
    old = L1LayerModule("l1-v3")
    plain = summary(drawing(["실내기"]))
    rich = summary(drawing(["실내기", "20HP"]))
    selected, _ = select([plain])
    assert selected.system_prompt == old.system_prompt
    assert request(plain, selected) == request(plain, old)
    assert select([rich])[0] is MODULE and MODULE.system_prompt != old.system_prompt
    assert select([rich], old)[0] is old


def test_no_hints_from_excluded_copy_or_unknown_fields():
    row = summary(drawing(["카세트", "12HP"]))
    row["equipmentHints"]["untrusted"] = "내부 문자열"
    assert "untrusted" not in str(request(row)[0])
    plain = row["_original"]
    assert select([plain, {**row, "name": plain["name"] + "_DIA"}])[0].prompt_version == "l1-v3"
