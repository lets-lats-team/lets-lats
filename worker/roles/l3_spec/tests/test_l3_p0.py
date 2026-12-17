"""L3 시연(P0) 모듈 시험: 계약 1.2 표준 키, G2(D-021), 문서 읽기. 모델, 네트워크 없음. 원문은 모두 합성 문장이다.

기준: AI 설계 v0.8 11.4 '계약 1.2' L3 행. item은 outdoor_unit, indoor_unit, piping,
attribute는 piping_mode(4종 코드), model(공백과 하이픈 지운 대문자), capacity_kw(kW 숫자로 환산). 표준 키 밖은 보류.
"""
import json
import re
import sys
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest

APP = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from l3_minipdf import write_pdf  # noqa: E402  (pymupdf 없이 시험용 PDF)

from worker.roles import registry  # noqa: E402
from worker.roles.contract import AITask, DocumentRef, Evidence, Part, RoleInputError, RoleLimits  # noqa: E402
from worker.roles.l3_spec import checks, clauses, module, reader  # noqa: E402
from worker.roles.l3_spec.clauses import read_clauses, split_clauses  # noqa: E402
from worker.roles.l3_spec.reader import Line, SpecText  # noqa: E402
from worker.roles.l3_spec.module import MODULE  # noqa: E402
from worker.roles.testing import FakeContext, run_task  # noqa: E402

DOC = uuid4()

SRC = {
    "2. 1)": "1) 실외기는 XY-K800AB(냉방능력 28.0 kW 이상) 또는 동등 이상의 제품으로 한다.",
    "2. 2)": "2) 실내기 모델: XY-C120A, XY-C090B",
    "2. 3)": "3) 실내기 1대의 냉방능력은 9,000 W 이하로 한다.",
    "2. 4)": "4) 실외기 용량은 8 HP 이상으로 한다.",
    "3. 1)": "1) 기존 냉매배관은\n세관 후 재사용하며, 드레인 배관은 신설한다.",
    "3. 2)": "2) 배관 지지 간격은 2 m 이하로 한다.",
    "2. 5)": "5) 실내기 1대의 냉방능력은 9,000 kcal/hr 이하로 한다.",
    "2. 6)": "6) 실외기 냉방능력은 28 ㎾ 이상, 난방능력은 20,000 kcal / h 이상으로 한다.",
    "2. 7)": "7) 실외기는 XY-K800AB, 실내기는 XY-C120A",
    "3. 3)": "3) 기존 Ø15.88 냉매배관을 그대로 사용한다.",
    "3. 4)": "4) 기존 장비는 철거한다. 신규 자재를 사용한다.",
    "3. 5)": "5) 기존 배관 해체 후 신설한다.",
    "3. 6)": "6) 기존 배관 루트로 신규 포설한다.",
    "3. 7)": "7) 기존 배관 존치.",
    "4. 1)": "1) 모델: XY-K800AB 1대, 실외기 AB 100 대, 실내기 XY-K800 AB 2대",
}


def task():
    return AITask(role="L3", target_key=f"spec:{DOC}:0", parts=[Part(kind="text", text="…")],
                  source=Evidence(kind="PDF", document_id=DOC, location={"clause_no": "2. 1)", "chunk": 0, "page": 3}),
                  affects_output=True,
                  private={"kind": "PDF", "document_id": str(DOC), "chunk": 0, "clauses": SRC,
                           "pages": {k: [3] for k in SRC}, "owned": list(SRC), "image_pages": []})


def rule(no="2. 1)", item="outdoor_unit", attr="model", op="=", value="XY-K800AB", unit="",
         quote="실외기는 XY-K800AB(냉방능력 28.0 kW 이상) 또는 동등 이상의 제품으로 한다"):
    return {"clause_no": no, "item": item, "attribute": attr, "operator": op, "value": value, "unit": unit, "quote": quote}


def one(module=MODULE, **kw):
    out = module.postprocess(task(), {"task": "SPEC_RULES", "rules": [rule(**kw)]})
    assert len(out) == 1
    return out[0]


# ---- 모듈 설정 ----

def test_module_is_p0_contract_1_2():
    assert MODULE.prompt_version == "l3-v7" and MODULE.contract_version == "1.2"
    assert MODULE.document_roles == ("SPEC", "NOTICE") and MODULE.allow_empty is True
    props = MODULE.schema["properties"]["rules"]["items"]["properties"]
    assert props["item"]["enum"] == list(checks.SCHEMA_ITEMS)
    assert props["attribute"]["enum"] == list(checks.SCHEMA_ATTRIBUTES)
    assert props["operator"]["enum"] == checks.OPERATORS
    here = APP / "worker" / "roles" / "l3_spec"
    assert [f.name for f in (here / "prompts").iterdir()] == ["l3-v7.md"]
    assert [f.name for f in (here / "schemas").iterdir()] == ["l3-v7.json"]


def test_schema_uses_allowed_keywords_only():
    """11.4 응답 스키마 허용 범위: type, enum, items, properties (+ required, additionalProperties)."""
    allowed = {"type", "enum", "items", "properties", "required", "additionalProperties"}

    def walk(n):
        if isinstance(n, dict):
            assert set(n) - allowed - set(n.get("properties", {})) <= set(), set(n) - allowed
            if n.get("type") == "object":
                assert n["additionalProperties"] is False and set(n["required"]) == set(n["properties"])
            for k, v in n.items():
                walk(v) if k != "properties" else [walk(x) for x in v.values()]
    walk(MODULE.schema)


# ---- 정규화 (표준 키) ----

def test_model_normalized_upper_no_space_hyphen():
    c = one(value="xy-k800 ab", quote="실외기는 XY-K800AB(냉방능력 28.0 kW 이상)")
    assert c.hold_code is None and c.value == {"item": "outdoor_unit", "attribute": "model", "operator": "=",
                                               "value": "XYK800AB", "unit": ""}


def test_several_models_one_rule():
    c = one(no="2. 2)", item="indoor_unit", value="XY-C120A, XY-C090B", quote="실내기 모델: XY-C120A, XY-C090B")
    assert c.hold_code is None and c.value["value"] == "XYC090B,XYC120A"
    # 중복 제거와 정렬, != 연산자(목록에 없음) 모두 통과
    c2 = one(no="2. 2)", item="indoor_unit", op="!=", value="XY-C120A, XY-C090B, xy-c120a",
             quote="실내기 모델: XY-C120A, XY-C090B")
    assert c2.hold_code is None and c2.value["value"] == "XYC090B,XYC120A" and c2.value["operator"] == "!="


def test_other_enum_passes_g1_and_held_out_of_domain():
    # item이나 attribute가 'other'면 G1 스키마는 통과하고 postprocess에서 AI_OUT_OF_DOMAIN 보류
    r_item = rule(no="3. 2)", item="other", attr="model", value="동등 이상", quote="배관 지지 간격은 2 m 이하로 한다")
    r_attr = rule(no="3. 2)", item="piping", attr="other", value="2", unit="m", quote="배관 지지 간격은 2 m 이하로 한다")
    res = {r.pair_key: r for r in run_task(MODULE, task(),
                                           lambda _t, m: {"task": "SPEC_RULES", "rules": [r_item, r_attr]},
                                           "claude-haiku-5-5", None)}
    assert res["3. 2)|other|model|="].status == "HELD"
    assert res["3. 2)|other|model|="].hold_code == "AI_OUT_OF_DOMAIN"
    assert res["3. 2)|piping|other|="].status == "HELD"
    assert res["3. 2)|piping|other|="].hold_code == "AI_OUT_OF_DOMAIN"
    # 인용문이 원문에 없는 other는 G2 우선이라 AI_NO_EVIDENCE
    bad_q = one(no="3. 2)", item="other", attr="other", value="2", quote="원문에 없는 문장")
    assert bad_q.hold_code == "AI_NO_EVIDENCE"


def test_capacity_converted_to_kw():
    c = one(no="2. 3)", item="indoor_unit", attr="capacity_kw", op="<=", value="9,000", unit="W",
            quote="실내기 1대의 냉방능력은 9,000 W 이하로 한다")
    assert c.hold_code is None and (c.value["value"], c.value["unit"]) == (9.0, "kW")
    assert isinstance(c.value["value"], float)                                    # 계약 1.2: capacity_kw value는 숫자
    c = one(attr="capacity_kw", op=">=", value="28.0", unit="kW", quote="실외기는 XY-K800AB(냉방능력 28.0 kW 이상)")
    assert c.hold_code is None and (c.value["value"], c.value["unit"]) == (28.0, "kW")
    assert isinstance(c.value["value"], float)
    assert checks.to_kw("20000", "kcal/h") == (23.26, None)


def test_capacity_unknown_unit_held():
    q = "실외기 용량은 8 HP 이상으로 한다"
    c = one(no="2. 4)", attr="capacity_kw", op=">=", value="8", unit="HP", quote=q)
    assert checks.check_standard_quote(q, SRC["2. 4)"], "capacity_kw", "8", "HP") is None   # HP가 인용문에 있어 G2 통과
    assert c.hold_code == "AI_OUT_OF_DOMAIN"                                                # G3: kW 환산 기준 없음
    assert "kW로 바꾸는 기준" in checks.check_standard("outdoor_unit", "capacity_kw", ">=", "8", "HP")


def test_piping_mode():
    ok = one(no="3. 1)", item="piping", attr="piping_mode", value="reuse pipe",
             quote="기존 냉매배관은 세관 후 재사용하며")
    assert ok.hold_code is None and ok.value["value"] == "REUSE_PIPE"
    wrong_item = one(no="3. 1)", item="outdoor_unit", attr="piping_mode", value="REUSE_PIPE",
                     quote="기존 냉매배관은 세관 후 재사용하며")
    assert wrong_item.hold_code == "AI_OUT_OF_DOMAIN"


# ---- 표준 키 밖은 보류 ----

@pytest.mark.parametrize("kw", [
    dict(item="냉매 배관", attr="model"),                         # item 표준 키 밖
    dict(attr="지지 간격"),                                        # attribute 표준 키 밖
    dict(item="piping", attr="model"),                            # model은 장비만
    dict(op=">=",),                                               # model 연산자
    dict(value="동등 이상", quote="동등 이상의 제품으로 한다"),       # 모델명 형식 아님
])
def test_out_of_standard_keys_held(kw):
    c = one(**kw)
    assert c.hold_code in ("AI_OUT_OF_DOMAIN", "AI_NO_EVIDENCE") and c.hold_code is not None


def test_capacity_range_value_held():
    c = one(attr="capacity_kw", op=">=", value="23~28", unit="kW", quote="실외기는 XY-K800AB(냉방능력 28.0 kW 이상)")
    assert c.hold_code is not None


# ---- G2 (D-021) ----

def test_g2_normalize_text_substring():
    # 원문 줄바꿈은 공백 하나로 → 공백으로 이은 인용문은 통과
    assert one(no="3. 1)", item="piping", attr="piping_mode", value="REUSE_PIPE",
               quote="기존 냉매배관은 세관 후 재사용하며").hold_code is None
    # 공백을 지운 인용문은 시연 G2에서 탈락 (전체 설정은 공백 전부 제거라 통과)
    squashed = dict(no="3. 1)", item="piping", attr="piping_mode", value="REUSE_PIPE", quote="기존냉매배관은세관후재사용하며")
    assert one(**squashed).hold_code == "AI_NO_EVIDENCE"
    # 모델명이 인용문에 없으면 탈락
    assert one(value="XY-K900AB").hold_code == "AI_NO_EVIDENCE"
    # 용량 숫자가 인용문에 없으면 탈락
    assert one(attr="capacity_kw", op=">=", value="30", unit="kW",
               quote="실외기는 XY-K800AB(냉방능력 28.0 kW 이상)").hold_code == "AI_NO_EVIDENCE"


# ---- pair_key, 엔진 흐름 (교차 확인 끔: 확인 모델 None) ----

def test_pair_key_and_single_model_flow():
    c = one()
    assert MODULE.pair_key(c) == "2. 1)|outdoor_unit|model|="
    t = task()
    res = run_task(MODULE, t, lambda _t, m: {"task": "SPEC_RULES", "rules": [rule()]}, "claude-haiku-5-5", None)
    assert len(res) == 1 and res[0].status == "PENDING" and res[0].agreed is None


def test_duplicate_key_held():
    two = [rule(value="XY-K800AB"), rule(value="XY-K800AB", quote="XY-K800AB")]
    res = run_task(MODULE, task(), lambda _t, m: {"task": "SPEC_RULES", "rules": two}, "claude-haiku-5-5", None)
    assert all(r.hold_code == "AI_OUT_OF_DOMAIN" for r in res)


# ---- 프롬프트 예 ----

def _clauses(block: str) -> dict[str, str]:
    out, no = {}, None
    for line in block.splitlines():
        if m := re.fullmatch(r"\[\[(.+)\]\]", line.strip()):
            no = m.group(1)
            out[no] = ""
        elif no:
            out[no] += line + "\n"
    return out


def test_prompt_example_passes_checks():
    """프롬프트 예 출력이 시연 G2, G3를 모두 통과해야 한다 (보류될 답을 가르치지 않게)."""
    blocks = re.findall(r"```(?:json)?\n(.*?)```", MODULE.system_prompt, re.S)
    src, out = _clauses(blocks[0]), json.loads(blocks[1])
    assert {r["attribute"] for r in out["rules"]} == set(checks.STANDARD_ATTRIBUTES)
    for r in out["rules"]:
        assert checks.check_standard_quote(r["quote"], src[r["clause_no"]], r["attribute"], r["value"],
                                           r["unit"], r["item"]) is None, r
        assert checks.check_standard(r["item"], r["attribute"], r["operator"], r["value"], r["unit"]) is None, r


# ---- prepare: 텍스트 PDF만 ----

def _pdf(tmp_path):
    return write_pdf(tmp_path / "spec.pdf", [["1. Unit", "1) outdoor unit XY-K800AB", "2. Pipe", "1) reuse existing pipe"]])


def _check_tasks(tasks, ctx, doc):
    """작업마다 역할과 입력 조각이 있고 시스템 프롬프트를 더한 입력이 한도 안이며 키가 겹치지 않는다.
    같은 문서로 다시 만들면 같은 작업이 나온다(G6)."""
    keys = [t.target_key for t in tasks]
    assert tasks and len(keys) == len(set(keys))
    limit = ctx.limits().max_prompt_tokens
    for t in tasks:
        assert t.role == MODULE.role and t.parts and all(p.kind == "text" and p.text for p in t.parts)
        assert ctx.count_tokens(MODULE.system_prompt) + sum(ctx.count_tokens(p.text) for p in t.parts) <= limit
    assert [t.model_dump() for t in tasks] == [t.model_dump() for t in MODULE.prepare(ctx, doc)]


def _check_module(ctx, docs, handled=True):
    """엔진이 이 모듈을 L3로 등록한다. handled면 문서마다 대상 역할이고 작업이 계약을 지키며, 아니면 대상 밖 역할이다."""
    assert type(registry.discover()["L3"]) is type(MODULE)
    for doc in docs:
        assert (doc.role in MODULE.document_roles) is handled
        if handled:
            _check_tasks(MODULE.prepare(ctx, doc), ctx, doc)


def test_prepare_shares_reader_extensions():
    assert module.EXTENSIONS is reader.EXTENSIONS


def test_prepare_pdf_evidence(tmp_path):
    f = _pdf(tmp_path)
    ctx = FakeContext(paths={DOC: f}, role_limits=RoleLimits())
    doc = DocumentRef(id=DOC, role="SPEC", file_name=f.name, extension="pdf", revision_label=None)
    tasks = MODULE.prepare(ctx, doc)
    assert tasks and tasks[0].source.kind == "PDF" and {"page", "clause_no", "chunk"} <= set(tasks[0].source.location)
    _check_tasks(tasks, ctx, doc)


@pytest.mark.parametrize("extension", ["hwp", "hwpx"])
def test_prepare_hwp_extensions(tmp_path, extension):
    path = tmp_path / f"spec.{extension}"
    with ZipFile(path, "w") as archive:
        archive.writestr("Contents/section0.xml", "<section><p><t>1. 시험 조항</t></p></section>")
    doc = DocumentRef(id=DOC, role="SPEC", file_name=path.name, extension=extension)
    task, = MODULE.prepare(FakeContext(paths={DOC: path}), doc)
    assert task.source.kind == "HWP"
    assert "시험 조항" in task.parts[0].text


def test_conformance_p0(tmp_path):
    f = _pdf(tmp_path)
    ctx = FakeContext(paths={DOC: f}, role_limits=RoleLimits())
    doc = DocumentRef(id=DOC, role="NOTICE", file_name=f.name, extension="pdf", revision_label=None)
    _check_module(ctx, [doc])


# ---- 2026-11-30 수정 요청 회귀 (1-1 ~ 1-5, 2-2) ----

@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "NaN", "-28", "0", "0.0"])
def test_to_kw_rejects_nonfinite_nonpositive(value):                         # 1-1
    kw, why = checks.to_kw(value, "kW")
    assert kw is None and why


@pytest.mark.parametrize("value", ["nan", "inf", "-28", "0"])
def test_capacity_bad_values_never_pending(value):                            # 1-1: G2, G3 어느 쪽이든 보류
    q = "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"
    c = one(attr="capacity_kw", op=">=", value=value, unit="kW", quote=q)
    assert c.hold_code in ("AI_NO_EVIDENCE", "AI_OUT_OF_DOMAIN")
    assert checks.check_standard_quote(q, SRC["2. 1)"], "capacity_kw", "nan") is not None   # 숫자 없는 값은 G2도 막음


@pytest.mark.parametrize("unit", ["KCAL/H", "KCAL/HR", "Kcal/hr", "kcal/h", "kcal / h"])
def test_kcal_unit_variants(unit):                                            # 1-4
    assert checks.to_kw("20000", unit) == (23.26, None)


def test_kcal_variant_postprocess():                                          # 1-4, 선행 수정 1-1: 인용문에 실제 kcal/hr
    for unit in ("KCAL/HR", "kcal/hr", "Kcal/h"):
        c = one(no="2. 5)", item="indoor_unit", attr="capacity_kw", op="<=", value="9,000", unit=unit,
                quote="실내기 1대의 냉방능력은 9,000 kcal/hr 이하로 한다")
        assert c.hold_code is None and (c.value["value"], c.value["unit"]) == (10.467, "kW"), unit


@pytest.mark.parametrize("value,quote", [
    ("XY-K800", "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"),                  # 뒤에 영숫자가 붙음
    ("Y-K800AB", "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"),                 # 앞에 영숫자가 붙음
    ("", "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"),                          # 빈 값
    (",", "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"),                         # 쉼표만
    (" , ", "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"),
])
def test_model_partial_and_empty_blocked(value, quote):                       # 1-2
    assert one(value=value, quote=quote).hold_code in ("AI_NO_EVIDENCE", "AI_OUT_OF_DOMAIN")
    assert checks.check_standard_quote(quote, SRC["2. 1)"], "model", value) is not None


def test_model_boundary_allows_korean_paren_space():                          # 1-2: 한글, 괄호, 공백 경계는 통과
    assert one(value="XY-K800AB").hold_code is None                           # 뒤가 '('
    src = {"9.": "9. 실외기 XY-K800AB형 2대, 실내기 XY-C120A 3대"}
    assert checks.check_standard_quote("실외기 XY-K800AB형 2대", src["9."], "model", "XY-K800AB") is None   # 뒤가 한글
    assert checks.check_standard_quote("실내기 XY-C120A 3대", src["9."], "model", "XY-C120A") is None       # 뒤가 공백+숫자


def _table_examples():
    rows = re.findall(r"^\| `(REUSE_PIPE|REPLACE_AFTER_DEMO|REUSE_ROUTE|NEW_ROUTE)` \|[^|]*\| \"([^\"]+)\" \|",
                      MODULE.system_prompt, re.M)
    return rows


def test_prompt_piping_mode_table_has_all_four():                             # 1-3
    assert sorted(code for code, _ in _table_examples()) == sorted(checks.PIPING_MODES)


@pytest.mark.parametrize("code,example", _table_examples())
def test_prompt_piping_mode_table_examples_pass(code, example):               # 1-3: 표의 4종 예시 문장 전부
    assert checks.check_standard_quote(example, example, "piping_mode", code) is None
    assert checks.check_standard("piping", "piping_mode", "=", code, "") is None


def test_resolve_clause_uses_strict_norm_in_p0():                             # 1-5
    """공백만 다른 '#2' 중복 조항: g2_norm(공백 전부 제거)이면 모델이 든 조항에 머물러 G2(D-021)가 거짓 탈락,
    p0는 g2_strict로 찾아 quote가 실제로 있는 '#2'로 옮긴다."""
    src = {"1. 2)": "2) 실외기 모델은 XY-K800AB 로 한다.", "1. 2)#2": "2) 실외기 모델은XY-K800AB로 한다."}
    t = AITask(role="L3", target_key=f"spec:{DOC}:0", parts=[Part(kind="text", text="…")],
               source=Evidence(kind="PDF", document_id=DOC, location={"clause_no": "1. 2)", "chunk": 0, "page": 1}),
               affects_output=True,
               private={"kind": "PDF", "document_id": str(DOC), "chunk": 0, "clauses": src,
                        "pages": {k: [1] for k in src}, "owned": list(src), "image_pages": []})
    r = rule(no="1. 2)", value="XY-K800AB", quote="실외기 모델은XY-K800AB로 한다")
    c = MODULE.postprocess(t, {"task": "SPEC_RULES", "rules": [r]})[0]
    assert c.hold_code is None and c.evidence[0].location["clause_no"] == "1. 2)#2"
    # 공백을 모두 지우는 정규화로 맞추면 '1. 2)'에 머문다 (G2와 다른 정규화를 쓰던 때의 동작)
    assert type(MODULE).resolve_clause("1. 2)", "1. 2)", r["quote"], t.private, checks.squash) == "1. 2)"
    assert type(MODULE).resolve_clause("1. 2)", "1. 2)", r["quote"], t.private, checks.g2_strict) == "1. 2)#2"


def test_candidate_without_note_field(monkeypatch):                           # 2-2: 정식 계약에 note가 없어도 동작
    from pydantic import BaseModel, ConfigDict
    from worker.roles.contract import Evidence as Ev
    from worker.roles.l3_spec import module as M

    class StrictCandidate(BaseModel):                                         # 설계서 11.4 Candidate 4필드, 남는 필드 금지
        model_config = ConfigDict(extra="forbid")
        value: dict
        raw: dict
        evidence: list[Ev]
        hold_code: str | None = None

    monkeypatch.setattr(M, "Candidate", StrictCandidate)
    monkeypatch.setattr(M, "HAS_NOTE", "note" in StrictCandidate.model_fields)
    ok, bad = MODULE.postprocess(task(), {"task": "SPEC_RULES", "rules": [rule(), rule(value="XY-K900AB")]})
    assert isinstance(ok, StrictCandidate) and ok.hold_code is None and bad.hold_code == "AI_NO_EVIDENCE"
    assert not hasattr(ok, "note")


# ---- 2026-11-30 R2R3 1단계 선행 수정 회귀 (1-1 ~ 1-6) ----

W_QUOTE = "실내기 1대의 냉방능력은 9,000 W 이하로 한다"


@pytest.mark.parametrize("unit", ["kW", "KCAL/HR", "kcal/h"])
def test_capacity_unit_not_in_quote_blocked(unit):                            # 1-1: 9,000 W를 다른 단위로
    c = one(no="2. 3)", item="indoor_unit", attr="capacity_kw", op="<=", value="9,000", unit=unit, quote=W_QUOTE)
    assert c.hold_code == "AI_NO_EVIDENCE"
    assert "단위" in checks.check_standard_quote(W_QUOTE, SRC["2. 3)"], "capacity_kw", "9,000", unit)


def test_capacity_unit_letter_boundary():                                     # 1-1: 끝 글자 부분 일치 금지
    q = "실외기는 XY-K800AB(냉방능력 28.0 kW 이상)"
    assert one(attr="capacity_kw", op=">=", value="28.0", unit="W", quote=q).hold_code == "AI_NO_EVIDENCE"
    assert one(attr="capacity_kw", op=">=", value="28.0", unit="kW", quote=q).hold_code is None
    assert checks.check_standard_quote(W_QUOTE, W_QUOTE, "capacity_kw", "9,000", "W") is None
    assert checks.check_standard_quote("용량 9 kWh", "용량 9 kWh", "capacity_kw", "9", "kW") is not None


def test_capacity_unit_variants_in_quote():                                   # 1-1: ㎾, 'kcal / h', 대소문자
    q = "실외기 냉방능력은 28 ㎾ 이상"
    c = one(no="2. 6)", attr="capacity_kw", op=">=", value="28", unit="kW", quote=q)
    assert c.hold_code is None and (c.value["value"], c.value["unit"]) == (28.0, "kW")
    q2 = "난방능력은 20,000 kcal / h 이상"
    for unit in ("kcal/h", "KCAL/HR", "kcal / h"):
        assert checks.check_standard_quote(q2, SRC["2. 6)"], "capacity_kw", "20,000", unit) is None, unit
    assert checks.check_standard_quote(q, SRC["2. 6)"], "capacity_kw", "28", "KW") is None
    assert checks.check_standard_quote(q, SRC["2. 6)"], "capacity_kw", "28", "") is None    # 단위 빈칸은 G3가 본다


@pytest.mark.parametrize("unit,kw", [("KW", 28.0), ("kw", 28.0), ("kW", 28.0), ("w", 0.028), ("W", 0.028),
                                     ("㎾", 28.0)])
def test_to_kw_case_insensitive_units(unit, kw):                              # 1-2
    assert checks.to_kw("28", unit) == (kw, None)
    assert checks.check_standard("outdoor_unit", "capacity_kw", ">=", "28", unit) is None


@pytest.mark.parametrize("value", ["XY-K800AB1", "XY-K800AB 1"])
def test_model_trailing_quantity_blocked(value):                              # 1-3: 뒤따르는 수량이 붙음
    q = "모델: XY-K800AB 1대"
    assert checks.check_standard_quote(q, SRC["4. 1)"], "model", value) is not None
    assert one(no="4. 1)", value=value, quote=q).hold_code == "AI_NO_EVIDENCE"


@pytest.mark.parametrize("value", ["AB100", "AB 100"])
def test_model_spaced_number_blocked(value):                                  # 1-3
    assert one(no="4. 1)", value=value, quote="실외기 AB 100 대").hold_code == "AI_NO_EVIDENCE"


def test_model_with_own_space_still_passes():                                 # 1-3: 모델명 자체 공백만 허용
    q = "실내기 XY-K800 AB 2대"
    c = one(no="4. 1)", item="indoor_unit", value="XY-K800 AB", quote=q)
    assert c.hold_code is None and c.value["value"] == "XYK800AB"
    assert one(no="4. 1)", item="indoor_unit", value="XY-K800AB", quote=q).hold_code == "AI_NO_EVIDENCE"
    assert one(value="xy-k800 ab", quote="실외기는 XY-K800AB(냉방능력 28.0 kW 이상)").hold_code is None
    c = one(no="2. 2)", item="indoor_unit", value="XY-C120A, XY-C090B", quote="실내기 모델: XY-C120A, XY-C090B")
    assert c.hold_code is None and c.value["value"] == "XYC090B,XYC120A"


@pytest.mark.parametrize("value", ["XY-K800AB,", ",XY-K800AB", "XY-K800AB,,XY-C120A"])
def test_model_empty_comma_items_held(value):                                 # 1-4
    q = "실외기는 XY-K800AB, 실내기는 XY-C120A"
    c = one(no="2. 7)", value=value, quote=q)
    assert c.hold_code == "AI_OUT_OF_DOMAIN"                                    # G2는 통과, G3가 빈 항목을 막음
    v = c.value["value"]
    assert not v.startswith(",") and not v.endswith(",") and ",," not in v      # 저장 값도 오염되지 않음
    assert "빈 쉼표" in checks.check_standard("outdoor_unit", "model", "=", value, "")


def test_capacity_invalid_operator_held():                                    # 1-5
    assert "연산자" in checks.check_standard("outdoor_unit", "capacity_kw", "INVALID_OP", "28.0", "kW")
    for op in checks.OPERATORS:
        assert checks.check_standard("outdoor_unit", "capacity_kw", op, "28.0", "kW") is None


@pytest.mark.parametrize("no,code,quote", [
    ("3. 5)", "REPLACE_AFTER_DEMO", "기존 배관 해체 후 신설한다"),
    ("3. 6)", "REUSE_ROUTE", "기존 배관 루트로 신규 포설한다"),
    ("3. 7)", "REUSE_PIPE", "기존 배관 존치"),
    ("3. 3)", "REUSE_PIPE", "기존 Ø15.88 냉매배관을 그대로 사용한다"),
])
def test_piping_mode_g2_is_d021_substring_only(no, code, quote):            # 확정 결정 3-2: 근거 낱말 검사 없음
    c = one(no=no, item="piping", attr="piping_mode", value=code, quote=quote)
    assert c.hold_code is None and c.value["value"] == code
    assert checks.check_standard_quote(quote, SRC[no], "piping_mode", code) is None


def test_piping_mode_quote_must_still_be_in_source():
    c = one(no="3. 5)", item="piping", attr="piping_mode", value="REPLACE_AFTER_DEMO", quote="기존 배관을 모두 걷어 낸다")
    assert c.hold_code == "AI_NO_EVIDENCE"                                      # D-021 부분 문자열은 그대로 본다


# ---- 공통 회귀 (자유형 설정 시험에서 옮김: PDF, 시연 모듈 기준) ----

def test_pdf_evidence_has_page():
    c = one()
    assert c.evidence[0].kind == "PDF" and c.evidence[0].location == {"clause_no": "2. 1)", "chunk": 0, "page": 3}


def tree_task():
    clauses = {"3.": "3. 장비\n가. 실외기 모델은 XY-K800AB로 한다.\n나. 실내기 모델은 XY-C120A로 한다.",
               "3. 가.": "가. 실외기 모델은 XY-K800AB로 한다.", "3. 나.": "나. 실내기 모델은 XY-C120A로 한다.",
               "□2 ①": "① 첫째 항목", "□2 ①#2": "① 실외기 모델은 XY-C090B로 한다"}
    tree = {"3.": {"own": "3. 장비", "children": ["3. 가.", "3. 나."], "pages": [5]},
            "3. 가.": {"own": clauses["3. 가."], "children": [], "pages": [5]},
            "3. 나.": {"own": clauses["3. 나."], "children": [], "pages": [6]},
            "□2 ①": {"own": clauses["□2 ①"], "children": [], "pages": [7]},
            "□2 ①#2": {"own": clauses["□2 ①#2"], "children": [], "pages": [8]}}
    t = task()
    t.private.update({"clauses": clauses, "tree": tree, "pages": {k: v["pages"] for k, v in tree.items()}})
    return t


def _post(t, r):
    return MODULE.postprocess(t, {"task": "SPEC_RULES", "rules": [r]})[0]


def test_clause_descends_to_lowest_and_fixes_dup_suffix():
    t = tree_task()
    c = _post(t, rule(no="3.", value="XY-K800AB", quote="실외기 모델은 XY-K800AB로 한다"))
    assert c.hold_code is None and c.evidence[0].location["clause_no"] == "3. 가." and c.evidence[0].location["page"] == 5
    c = _post(t, rule(no="3.", value="XY-K800AB", quote="3. 장비"))
    assert c.evidence[0].location["clause_no"] == "3."                          # 자기 본문에 있으면 그대로
    c = _post(t, rule(no="□2 ①", value="XY-C090B", quote="실외기 모델은 XY-C090B로 한다"))
    assert c.hold_code is None and c.evidence[0].location["clause_no"] == "□2 ①#2"
    c = _post(t, rule(no="3. 나.", value="XY-K800AB", quote="실외기 모델은 XY-K800AB로 한다"))
    assert c.hold_code == "AI_NO_EVIDENCE"                                       # 형제 조항으로는 옮기지 않음


def test_clause_descends_into_child_outside_chunk():                       # 회귀 R-07
    t = tree_task()
    t.private["clauses"] = {"3.": t.private["clauses"]["3."]}                  # 하위는 다른 묶음
    c = _post(t, rule(no="3.", value="XY-K800AB", quote="실외기 모델은 XY-K800AB로 한다"))
    assert c.hold_code is None and c.evidence[0].location["clause_no"] == "3. 가."


def test_blocks_split_overlong_line_without_loss():                          # 회귀 R-11
    cdoc = split_clauses(SpecText(kind="PDF", lines=[Line("1. Long"), Line("x" * 300)]))
    ctx = FakeContext(paths={})
    blocks = MODULE._blocks(cdoc, ctx, 80)
    assert len(blocks) > 1 and all(ctx.count_tokens(t) <= 80 for _, t, _ in blocks)
    assert "".join(t for _, t, _ in blocks).count("x") == 300                    # 잘려 나간 글자 없음
    assert [first for _, _, first in blocks].count(True) == 1


def _ctx(path, role="SPEC", **lim):
    doc = DocumentRef(id=DOC, role=role, file_name=path.name, extension=path.suffix.lstrip("."), revision_label=None)
    return FakeContext(paths={DOC: path}, role_limits=RoleLimits(**lim)), doc


def test_prepare_chunks_and_private(tmp_path):
    pages = [["cover"], ["1. Pipe", "1) support 1 m line", "2) drain 1/50"], ["2. Wire", "1) cable 50 mm", "- 3 -"]]
    ctx, doc = _ctx(write_pdf(tmp_path / "spec.pdf", pages), chunk_tokens=70)
    tasks = MODULE.prepare(ctx, doc)
    assert [t.target_key for t in tasks] == [f"spec:{DOC}:{i}" for i in range(len(tasks))] and len(tasks) >= 2
    first = tasks[0]
    assert first.parts[0].text.startswith("아래 조항에서 조건을 뽑는다. (묶음 1/")
    assert "[[1.]]" in first.parts[0].text and first.source.kind == "PDF" and first.source.location["page"] == 2
    assert "2) drain 1/50" in first.private["clauses"]["1."]                     # 상위 조항 원문에 하위 포함
    all_owned = [no for t in tasks for no in t.private["owned"]]
    assert sorted(all_owned) == sorted({"1.", "1. 1)", "1. 2)", "2.", "2. 1)"})  # 조항마다 한 묶음이 맡음
    _check_tasks(tasks, ctx, doc)


def test_prepare_splits_long_clause(tmp_path):
    lines = ["1. Long"] + [f"line {i:02d} xxxxxxxxxx" for i in range(30)]
    ctx, doc = _ctx(write_pdf(tmp_path / "spec.pdf", [lines]), chunk_tokens=120)
    tasks = MODULE.prepare(ctx, doc)
    assert len(tasks) > 1 and "[[1.]] (이어짐)" in tasks[1].parts[0].text
    assert tasks[0].private["owned"] == ["1."] and tasks[1].private["owned"] == []
    assert all(ctx.count_tokens(t.parts[0].text) <= 120 for t in tasks)          # 머리말 포함 한도 안


def test_prepare_errors(tmp_path):
    ctx, doc = _ctx(write_pdf(tmp_path / "spec.pdf", [["no clause numbers here", "just text"]]))
    with pytest.raises(RoleInputError) as e:
        MODULE.prepare(ctx, doc)
    assert e.value.code == "EMPTY"
    for ext, code in (("hwp", "PARSE_FAILED"), ("hwpx", "PARSE_FAILED"), ("doc", "UNSUPPORTED_FORMAT")):
        path = tmp_path / f"spec.{ext}"
        path.write_bytes(b"unknown file")
        doc = DocumentRef(id=DOC, role="SPEC", file_name=path.name, extension=ext)
        with pytest.raises(RoleInputError) as e:
            MODULE.prepare(FakeContext(paths={DOC: path}), doc)
        assert e.value.code == code


def test_module_conformance(tmp_path):
    ctx, doc = _ctx(write_pdf(tmp_path / "spec.pdf", [["1. Pipe", "1) support 1.5 m"]]))
    _check_module(ctx, [doc])


def test_notice_document_same_path(tmp_path):
    """L3는 공고문(NOTICE)도 받는다. 읽기와 조항 나누기는 시방서와 같다."""
    f = write_pdf(tmp_path / "spec.pdf", [["1. Pipe", "1) support 1.5 m"]])
    ctx, spec = _ctx(f)
    _, notice = _ctx(f, role="NOTICE")
    a, b = MODULE.prepare(ctx, spec), MODULE.prepare(ctx, notice)
    assert [t.model_dump() for t in a] == [t.model_dump() for t in b]
    _check_module(ctx, [notice])
    drawing = DocumentRef(id=DOC, role="DRAWING", file_name="a.dwg", extension="dwg", revision_label=None)
    _check_module(ctx, [drawing], handled=False)   # 대상 밖 문서는 엔진이 넘기지 않음


# ---- 번호 순서가 깨진 PDF, 번호 없는 문서 다시 읽기 ----

def _displaced(*lines):
    """번호를 제목보다 나중에 저장한 줄들. 화면에는 번호가 앞에 보인다."""
    return [[(100, title), (72, no)] for no, title in lines]


def test_pdf_with_displaced_numbers_is_read_by_position(tmp_path):
    f = write_pdf(tmp_path / "spec.pdf", [_displaced(("1.", "Overview"), ("2.", "Outdoor unit XY-K800AB"), ("3.", "Pipe"))])
    assert not split_clauses(reader.read_spec(f, DOC, "pdf")).clauses                # 저장 순서로는 번호가 뒤로 밀린다
    ctx, doc = _ctx(f)
    task, = MODULE.prepare(ctx, doc)
    assert task.private["owned"] == ["1.", "2.", "3."] and task.private["pages"]["2."] == [1]
    c, = MODULE.postprocess(task, {"task": "SPEC_RULES", "rules": [
        rule(no="2.", value="XY-K800AB", quote="Outdoor unit XY-K800AB")]})
    assert c.hold_code is None


def test_few_clauses_are_reread_only_when_more_are_found(tmp_path, monkeypatch):
    spec = write_pdf(tmp_path / "few.pdf", [["1. Scope"] + ["text"] * 10, _displaced(("2.", "Unit"), ("3.", "Pipe"), ("4.", "Wire"))])
    assert list(read_clauses(spec, DOC, "pdf")[1].clauses) == ["1.", "2.", "3.", "4."]
    modes = []
    original = clauses.read_spec

    def spy(path, doc_id, ext, layout=False):
        modes.append(layout)
        if layout:
            raise RoleInputError("PARSE_FAILED", doc_id, "다시 읽기 실패")
        return original(path, doc_id, ext)

    monkeypatch.setattr(clauses, "read_spec", spy)
    assert list(read_clauses(spec, DOC, "pdf")[1].clauses) == ["1."] and modes == [False, True]     # 처음 결과를 지킨다
    modes.clear()
    many = write_pdf(tmp_path / "many.pdf", [[f"{i}. Item" for i in range(1, 6)]])
    assert len(read_clauses(many, DOC, "pdf")[1].clauses) == 5 and modes == [False]                  # 정상 PDF는 한 번만


@pytest.mark.parametrize("lines, expected", [
    (["공사개요", "○ 실외기 교체", "공사범위", "○ 배관 설치", "- 세부"], ["○1", "○2"]),
    (["○ 하나뿐인 줄", "본문"], []),
    (["1. 공사개요", "○ 실외기 교체", "○ 배관 설치"], ["1."]),                    # 번호가 있으면 ○는 본문이다
    (["○ 실외기 교체", "○ 배관 설치\n- 세부", "① 별첨"], ["○1", "○2", "①"]),      # 앞부분만 되살리고 번호 조항은 남긴다
    (["표지"] * 11 + ["1. 실외기 XY-K800AB", "2. 배관", "○ 안전모", "○ 신고", "○ 정리"], ["1.", "2."]),
])
def test_bullets_split_only_documents_without_numbers(monkeypatch, lines, expected):
    monkeypatch.setattr(clauses, "read_spec", lambda *a, **k: SpecText("HWP", [Line(x) for x in lines]))
    _, doc = read_clauses(Path("x.hwp"), DOC, "hwp")
    assert list(doc.clauses) == expected
    if lines[0] == "공사개요":
        assert doc.clauses["○2"].text == "○ 배관 설치\n- 세부" and doc.dropped_preamble == 1


@pytest.mark.parametrize("plain, placed, expected", [
    (["○ 실외기", "○ 배관"], ["실외기 ○ 배관 ○"], ["○1", "○2"]),                  # 다시 읽으면 ○가 줄 앞을 벗어남
    (["실외기", "○", "배관", "○"], ["○ 실외기", "○ 배관"], ["○1", "○2"]),
    (["1. 실외기 XY-K800AB"] + ["본문"] * 3, ["2. 배관", "3. 전선"] + ["본문"] * 3, ["1."]),   # 다시 읽으며 글자가 빠짐
    (["1. 실외기 XY-K800AB", "범위"], ["범위 1. 실외기 XY-K800AB", "2. 배관", "3. 전선"], ["1."]),      # 글자는 남고 조항에서만 빠짐
    (["○ 실외기 XY-K800AB", "○ 배관"], ["실외기 XY-K800AB", "○", "○ 배관"], ["○1", "○2"]),             # ○ 수가 같으면 그대로
    (["범위1.", "실외기2.", "다. 배관"], ["1. 범위", "2. 실외기 다.", "3. 배관"], ["1.", "2.", "3."]),   # 처음 읽은 번호는 틀릴 수 있다
    (["1. 실외기", "2. 실내기 냉방 10 kW", "배관3.", "전선4."],
     ["1. 실외기 2. 실내기 냉방 10 kW", "3. 배관", "4. 전선"], ["1.", "2."]),                           # 조항 첫 줄이 옆 단에 붙음
    (["실외기1.", "냉방 용량 28 kW 이상", "배관2.", "실내기3.", "냉방 용량 5 kW 이상", "전선4."],
     ["1. 실외기 3. 실내기", "냉방 용량 28 kW 이상 냉방 용량 5 kW 이상", "2. 배관 4. 전선"], []),        # 번호까지 밀린 두 단
    (["1. 실외기", "냉방 용량은 28 kW 이상으로 한다.", "2. 실내기 사양", "배관3.", "전선4."],
     ["1. 실외기", "냉방 용량은 28 kW 이상으로 한다. 2. 실내기 사양", "3. 배관", "4. 전선"], ["1.", "2."]),
    (["장비표1."] + [x for i in range(1, 7) for x in ("냉방능력(kW)", f"{i}8.0kW이상")] + ["배관2."],
     ["1. 장비표"] + [f"냉방능력(kW) {i}8.0kW이상" for i in range(1, 7)] + ["2. 배관"], ["1.", "2."]),     # 이름 칸이 되풀이되는 한 단 표
    (["실외기1.", "정격냉방능력", "정격난방능력", "냉방소비전력", "28 kW 이상", "31.5 kW 이상", "7.5 kW 이하", "배관2."],
     ["1. 실외기", "정격냉방능력 28 kW 이상", "정격난방능력 31.5 kW 이상", "냉방소비전력 7.5 kW 이하", "2. 배관"], ["1.", "2."]),   # 칸마다 저장된 표
    (["1) 냉방 28 kW 이상으로 한다. 2) 난방 31.5 kW 이상으로 한다.", "배관3)", "전선4)"],
     ["1) 냉방 28 kW 이상으로 한다. 2) 난방 31.5 kW 이상으로 한다.", "3) 배관", "4) 전선"], ["1)", "2)", "3)", "4)"]),   # 한 줄에 쓴 두 조항
    (["표지", "1. 실외기", "2. 실내기"], ["표지", "○ 공사명", "○ 위치", "본문", "본문", "1. 실외기", "표지 2. 실내기"], ["1.", "2."]),   # ○가 늘어도 번호가 빠짐
])
def test_layout_is_used_only_without_losing_text(monkeypatch, plain, placed, expected):
    def read(path, doc_id, ext, layout=False):
        return SpecText("PDF", [Line(x, 1) for x in (placed if layout else plain)])

    monkeypatch.setattr(clauses, "read_spec", read)
    spec, doc = read_clauses(Path("x.pdf"), DOC, "pdf")
    assert list(doc.clauses) == expected
    if expected == ["1."]:
        assert "XY-K800AB" in doc.clauses["1."].text


# ---- 용량 숫자와 단위는 한 쌍이어야 한다 ----

@pytest.mark.parametrize("quote, value, unit, ok", [
    ("냉방 9,000 W, 난방 11 kW", "9,000", "kW", False),
    ("냉방 9,000 W, 난방 11 kW", "11", "W", False),
    ("냉방 9,000 W, 난방 11 kW", "9,000", "W", True),
    ("냉방 9,000 W, 난방 11 kW", "11", "kW", True),
    ("냉방 10 HP, 난방 28 kW", "10", "kW", False),
    ("냉방 23.2/26.0 kW", "23.2", "kW", True),              # 단위를 나눠 쓴 값과 범위는 막지 않는다
    ("냉방 5~7 kW", "5", "kW", True),
    ("냉방능력(kW) 28.0", "28.0", "kW", True),
    ("난방 20,000 kcal / hr, 냉방 23 kW", "20,000", "kcal/h", True),
    ("냉방 9,000 W, 난방 11 kW (XQ9000AB)", "9,000", "kW", False),    # 모델명 속 숫자
    ("실내기 XY-9000, 냉방 9,000 W, 난방 11 kW", "9,000", "kW", False),
    ("10) 냉방 10 HP, 난방 28 kW", "10", "kW", False),                # 항목 번호
    ("정격전압 220 V, 냉방 28 kW", "220", "kW", False),
    ("소비전력 10 kWh, 냉방 28 kW", "10", "kW", False),
    ("냉방 12,34 kW 이상", "34", "kW", False),                        # 잘못된 쉼표
    ("냉방 1,2345 kW 이상", "12345", "kW", False),
    ("냉방능력(kW)은 28 평시 기준", "28", "kW", True),
    ("냉방 2 800 W 이하, 난방 4 kW 이하", "2800", "W", False),        # 2,800 W인지 표의 2와 800 W인지 모른다
    ("실내기 수량(대) 2 풍량(CMH) 냉방능력(W) 2 800 5600", "2800", "W", False),   # 표의 다른 칸을 붙인 값
    ("실내기|냉방능력(W)|2|800|5600", "2800", "W", False),
    ("실내기|냉방능력(W)|2|800|5600", "800", "W", False),
    ("수량(대) 냉방능력(kW) 2 5.6", "2", "kW", False),
    ("냉방능력 2 800 (W) 이하", "800", "W", False),
    ("냉방능력(W) 2 800 이하", "800", "W", False),
    ("냉방 28, 31.5 kW", "28", "kW", True),
    ("실내기 번호|수량(대)|형식|냉방능력(kW) AC-1|2|천장카세트형|5.6", "2", "kW", False),   # 기기 번호 옆의 수량
    ("실내기 번호|수량(대)|형식|냉방능력(kW) AC-1|2|천장카세트형|5.6", "5.6", "kW", True),
    ("냉방능력 5. 6 kW 이상", "6", "kW", False),
    ("냉방능력 5, 600 W 이상", "600", "W", False),
    ("냉방 2 800 W 이하, 난방 4 kW 이하", "800", "W", False),
    ("냉방 2 800 W 이하, 난방 4 kW 이하", "2", "kW", False),
    ("냉방 28 kW, 12대", "12", "kW", False),
    ("냉방 12.3,45 kW", "12.3", "kW", False),
    ("Cooling 28 kW / Heating 31.5 kW", "28", "kW", True),            # '/' 뒤는 단위가 아니다
    ("Cooling 28 kW / Heating 31.5 kW", "31.5", "kW", True),
    ("열관류 100 W/㎡, 소비 5 W", "100", "W", False),
    ("소비전력 0.8 kW/ton, 냉방 28 kW", "0.8", "kW", False),
    ("냉방부하 100 W/ft²", "100", "W", False),
    ("1. 냉방 28kW,2. 난방 32kW", "2", "kW", False),
    ("(1) 냉방 28 kW, (2) 난방 32 kW", "2", "kW", False),
    ("(1) 냉방 28 kW, (2) 난방 32 kW", "32", "kW", True),
    ("냉방 용량(23, 28) kW", "28", "kW", True),
    ("(냉방 28 kW, 32)", "32", "kW", True),                           # 괄호나 문장 끝의 값은 항목 번호가 아니다
    ("냉방 28 kW, 32.", "32", "kW", True),
    ("1) 냉방 28 kW 이상 2) 난방 32 kW 이상", "2", "kW", False),        # 문장 중간의 항목 번호
    ("1) 냉방 28 kW 이상 2) 난방 32 kW 이상", "32", "kW", True),
    ("냉방 28 kW 이상 (2) 난방 32 kW 이상", "2", "kW", False),
    ("냉방 28 kW 이상 2. 난방 32 kW 이상", "2", "kW", False),
    ("냉방 28, 2) 난방 31.5 kW", "2", "kW", False),
    ("냉방 28, 2) 난방 31.5 kW", "28", "kW", True),
    ("1) (냉방 28 kW, 32) 이상", "32", "kW", True),                   # 앞에서 연 괄호를 닫는 값
    ("냉방능력 (28) kW 이상", "28", "kW", True),
    ("C 28 kW / H 31.5 kW", "28", "kW", True),
    ("난방 20,000 kcal/h 23.3 kW", "20,000", "kW", False),
    ("전원 380V,3상 60Hz, 냉방능력 28 kW", "3", "kW", False),         # 단위 없는 숫자가 다른 숫자의 kW를 빌리지 않는다
    ("3상 380V 냉방능력(kW) 28.0", "3", "kW", False),
    ("냉방 28kW,1등급", "1", "kW", False),
    ("실외기 5대 중 2 번 냉방 28 kW", "2", "kW", False),
    ("풍량 9,000(m³/h), 난방 11 kW", "9,000", "kW", False),
    ("배관 28(mm), 냉방 32 kW", "28", "kW", False),
    ("1) 28 kW 이상, 2) 32 kW 이하", "2", "kW", False),
    ("1) 28 kW 이상, 2) 32 kW 이하", "32", "kW", True),
    ("냉방 28, 난방 31.5 kW 이상", "28", "kW", True),                 # 뒤 숫자와 단위를 나눠 쓴다
    ("냉방능력은 28 이상, 난방능력은 31.5 kW 이상", "28", "kW", True),
    ("냉방 28 또는 32 kW", "28", "kW", True),
    ("냉방 23 / 26 kW", "23", "kW", True),
    ("냉방 28 kW / COP 3.5 이상", "28", "kW", True),
    ("냉방 28 kW / R410A", "28", "kW", True),
    ("C: 28 kW / H: 31.5 kW", "28", "kW", True),
    ("냉방능력은 28.0 이상 33.5 kW 이하로 한다", "28.0", "kW", True),
    ("냉방능력 28.0−33.5 kW", "28.0", "kW", True),
    ("정격능력(냉방, 난방) 28.0\u00b731.5 kW 이상", "28.0", "kW", True),    # 가운뎃점
    ("냉방능력은 28.0, 저온난방능력은 25.0 kW 이상", "28.0", "kW", True),
    ("정격능력 C:28.0kW/H:31.5kW", "28.0", "kW", True),
    ("실외기 2, 냉방 28 kW", "2", "kW", False),                       # 쉼표 앞 수량은 뒤 숫자의 kW를 나눠 쓰지 않는다
    ("냉방 실외기 2, 난방 28 kW", "2", "kW", False),
    ("냉방 23, 28, 32 kW", "28", "kW", True),
    ("냉방능력: 약 28, 난방능력: 약 31.5 kW", "28", "kW", True),
    ("1.1 냉방 28 kW 이하", "1.1", "kW", False),
    ("냉방능력 28.0,31.5,33.5 kW", "31.5", "kW", True),
    ("냉방능력 22.4kW-28.0kW", "28.0", "kW", True),
    ("냉방능력은 28 이상이며 난방능력은 31.5 kW 이상", "28", "kW", True),
    ("냉방능력(kW) | 28.0 | COP | 3.5", "28.0", "kW", True),
    ("실외기 AB-900, 냉방 28 kW", "900", "kW", False),
    (",100 kW", "100", "kW", False),                                  # '1,100 kW'에서 잘린 인용문
    ("28 kW / Max 35 kW", "28", "kW", True),
    ("소비전력 0.8 kW/heater", "0.8", "kW", False),
    ("풍량 9,000(CMH), 냉방 11 kW", "9,000", "kW", False),
    ("냉방 9,000[W] 이상, 난방 11 kW", "9,000", "kW", False),
    ("냉방 9,000(W/m2), 난방 11 kW", "9,000", "kW", False),
    ("㉑ 냉방 28 kW", "21", "kW", False),
    ("냉방 28kW,32kW", "28", "kW", True),
    ("냉방 28kW,32kW", "32", "kW", True),
    ("① 냉방 28 kW 이하", "1", "kW", False),                          # 원문자와 항목 번호
    ("① 냉방 28 kW 이하", "28", "kW", True),
    ("실외기 ② 냉방 28 kW 이하", "2", "kW", False),
    ("1. 냉방 28 kW 이하", "1", "kW", False),
    ("1. 냉방 28 kW 이하", "28", "kW", True),
    ("냉방 9,000(W) 이상, 난방 11 kW", "9,000", "kW", False),         # 괄호 안 단위
    ("냉방 9,000(W) 이상, 난방 11 kW", "9,000", "W", True),
    ("냉방 20,000 (kcal/hr), 난방 23 kW", "20,000", "kW", False),
    ("냉방능력(kW) 28.0 (EHP)", "28.0", "kW", True),                  # 단위가 아닌 괄호
])
def test_capacity_number_and_unit_are_paired(quote, value, unit, ok):
    why = checks.check_standard_quote(quote, quote, "capacity_kw", value, unit)
    assert (why is None) == ok, why


@pytest.mark.parametrize("quote, value, ok", [
    ("냉방 및 난방능력은 각각 28, 31.5 kW 이상", "28", True),             # '각각'이 앞 숫자에 용량 이름을 준다
    ("냉방 및 난방능력은 각각 28, 31.5 kW 이상", "31.5", True),
    ("냉방능력 28부터 32 kW까지", "28", True),
    ("냉방능력 28 혹은 31.5 kW", "28", True),
    ("실외기 번호 2부터 냉방 28 kW 적용", "2", False),                  # 이름 없는 숫자는 '부터'로 단위를 빌리지 않는다
    ("실외기 번호 2부터 냉방 28 kW 적용", "28", True),
    ("냉방능력(kW) : (28) 이상", "28", True),                          # 용량 머리글 바로 뒤의 값은 항목 번호가 아니다
    ("냉방능력(kW) 28. 난방능력(kW) 31.5", "28", True),
    ("냉방능력(kW) 28. 난방능력(kW) 31.5", "31.5", True),
    ("1) 냉방 28 이상 2) 난방 32 kW", "28", True),
    ("1) 냉방능력(kW) 28 이상 2) 난방능력(kW) 32 이상", "28", True),
    ("1) 냉방능력(kW) 28 이상 2) 난방능력(kW) 32 이상", "2", False),
    ("냉방능력(kW) 1) 실내기 28 이상 2) 실외기 32 이상", "1", False),      # 머리글 뒤라도 품목 설명이 이어지면 항목 번호다
    ("냉방능력(kW) 1) 실내기 28 이상 2) 실외기 32 이상", "2", False),
    ("냉방능력(kW) 1) 실내기 28 이상 2) 실외기 32 이상", "28", True),
    ("냉방능력(kW) 1) 실내기 28 이상 2) 실외기 32 이상", "32", True),
    ("냉방능력(kW) (1) 실내기 28 이상 (2) 실외기 32 이상", "1", False),
    ("냉방능력(kW) (1) 실내기 28 이상 (2) 실외기 32 이상", "28", True),
    ("냉방능력(kW) 1. 실내기 28 이상 2. 실외기 32 이상", "1", False),
    ("냉방능력(kW) 1. 실내기 28 이상 2. 실외기 32 이상", "28", True),
    ("정격능력(kW) 1) 냉방 28 이상 2) 난방 32 이상", "1", False),          # 번호 뒤에 용량 낱말이 와도 번호다
    ("정격능력(kW) 1) 냉방 28 이상 2) 난방 32 이상", "2", False),
    ("정격능력(kW) 1) 냉방 28 이상 2) 난방 32 이상", "28", True),
    ("정격능력(kW) 1) 냉방 28 이상 2) 난방 32 이상", "32", True),
    ("정격능력(kW) (1) 냉방 28 이상 (2) 난방 32 이상", "1", False),
    ("정격능력(kW) (1) 냉방 28 이상 (2) 난방 32 이상", "28", True),
    ("정격능력(kW) 1. 냉방 28 이상 2. 난방 32 이상", "1", False),
    ("정격능력(kW) 1. 냉방 28 이상 2. 난방 32 이상", "28", True),
    ("실외기 수량 2 이상 각각 냉방능력 28 kW 이상", "2", False),           # '각각', '모두'는 앞 숫자의 단위를 빌려 주지 않는다
    ("실외기 수량 2 이상 각각 냉방능력 28 kW 이상", "28", True),
    ("실외기 수량 2 이상 모두 냉방능력 28 kW 이상", "2", False),
    ("실외기 수량 2 이상 모두 냉방능력 28 kW 이상", "28", True),
    ("Cooling 28 kW / Heating 31.5 kW", "28", True),
    ("실외기 2대, 냉방 28 kW", "2", False),
    ("3상 380V 60Hz, 냉방 28 kW", "3", False),
    ("냉방 23/26 kW", "23", True),
])
def test_capacity_sharing_words_and_header_values(quote, value, ok):
    why = checks.check_standard_quote(quote, quote, "capacity_kw", value, "kW")
    assert (why is None) == ok, why


@pytest.mark.parametrize("quote, value, ok", [
    ("1.5 kW 이상", "1.5", True), ("1.5 ㎾ 이상", "1.5", True), ("1.5 (kW) 이상", "1.5", True),
    ("1.1 냉방능력(kW) 28", "1.1", False), ("1.1 냉방능력(kW) 28", "28", True),
])
def test_clause_number_equal_to_value_is_kept_when_unit_follows(quote, value, ok):
    no = quote.split()[0]
    source = quote if no == "1.1" else f"1.5 실내기 냉방능력은 {quote}으로 한다."
    assert (checks.check_standard_quote(quote, source, "capacity_kw", value, "kW", clause_no=no) is None) == ok


@pytest.mark.parametrize("no, value, ok", [("1.1", "1.1", False), ("1.1#2", "1.1", False), ("1.1", "28.0", True),
                                           ("2.3", "1.1", True), ("1.", "1.1", True)])
def test_own_decimal_clause_number_is_not_capacity(no, value, ok):
    quote = "1.1 냉방능력(kW) 28.0"
    assert (checks.check_standard_quote(quote, quote, "capacity_kw", value, "kW", clause_no=no) is None) == ok


def test_postprocess_passes_the_clause_number(tmp_path):
    ctx, doc = _ctx(write_pdf(tmp_path / "spec.pdf", [["1. Scope", "2. Unit"]]))
    task = MODULE.prepare(ctx, doc)[0]
    text = "1.1 냉방능력(kW) 28.0"
    task = task.model_copy(update={"private": {**task.private, "clauses": {"1.1": text}, "tree": {}}})
    for value, code in (("1.1", "AI_NO_EVIDENCE"), ("28.0", None)):
        c, = MODULE.postprocess(task, {"task": "SPEC_RULES", "rules": [
            rule(no="1.1", attr="capacity_kw", op=">=", value=value, unit="kW", quote=text)]})
        assert c.hold_code == code


def test_to_kw_accepts_thousands_commas_only():
    assert checks.to_kw("9,000", "W") == (9.0, None)
    for value in ("1,2", "1,", "12,34"):
        assert checks.to_kw(value, "kW")[0] is None, value
