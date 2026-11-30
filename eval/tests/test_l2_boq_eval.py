"""L2 계약 1.2 평가 실행기 시험. 정답 엑셀, 원본이 없으면 건너뛴다. 실제 모델, 네트워크 없음."""
import subprocess
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from l2_eval import answers as A  # noqa: E402
import run_l2_boq_eval  # noqa: E402
from worker.roles.l2_boq.module import MODULE  # noqa: E402


@pytest.fixture(scope="module")
def ans():
    if not A.DEFAULT_ANSWERS.exists():
        pytest.skip("정답 엑셀 없음")
    try:
        return A.load()
    except FileNotFoundError:
        pytest.skip("내역서 원본 없음")


def _row(report: str, sid: str) -> list[str]:
    return [x.strip() for x in next(line for line in report.splitlines() if line.startswith(f"| {sid} |")).split("|")[1:-1]]


def test_gt_self_check(ans, tmp_path):
    rd = run_l2_boq_eval.run(Namespace(primary="gt", sets="S24,S25,S26", answers=A.DEFAULT_ANSWERS, out=tmp_path), ans)
    rep = (rd / "report.md").read_text(encoding="utf-8")
    head = [x.strip() for x in rep.splitlines()[4].split("|")[1:-1]]
    for sid in ("S24", "S25", "S26"):
        r = dict(zip(head, _row(rep, sid)))
        groups, rows = map(int, r["정답 묶음/행"].split("/"))
        assert int(r["열 대응 맞음"]) == groups and int(r["행 맞음"]) == rows, (sid, r)
        assert r["열 대응 틀린 PENDING"] == r["행 틀린 PENDING"] == r["행 놓침"] == r["수량 다름"] == r["보류"] == "0", (sid, r)
    assert (rd / "S26_L2_BOQ_MAP.csv").exists()


def test_fake_wrong_columns_never_pending_wrong(ans, tmp_path):
    rd = run_l2_boq_eval.run(Namespace(primary="fake-wrong", sets="S24,S25,S26", answers=A.DEFAULT_ANSWERS, out=tmp_path), ans)
    rep = (rd / "report.md").read_text(encoding="utf-8")
    head = [x.strip() for x in rep.splitlines()[4].split("|")[1:-1]]
    for sid in ("S24", "S25", "S26"):
        r = dict(zip(head, _row(rep, sid)))
        assert r["열 대응 틀린 PENDING"] == "0" and r["정답에 없는 행 PENDING"] == "0", (sid, r)   # 머리글 없는 열, 보내지 않은 행은 보류


BOQ_REPLY = '{"task":"BOQ_MAP","columns":{"item":"A","spec":"","unit":"","qty":"D"},"rows":[]}'


def _task():
    from worker.roles.contract import AITask, Evidence, Part
    return AITask(role="L2", target_key="boq:x:0:0", parts=[Part(kind="text", text="시트")],
                  source=Evidence(kind="XLSX", document_id=uuid4(), location={"sheet": "s", "cell": "A1"}),
                  affects_output=True)


def test_openai_caller_gets_l2_prompt_schema():
    from l2_eval import boq_callers as C
    seen = {}

    class Resp:
        def create(self, **kw):
            seen.update(kw)
            return NS(status="completed", usage=NS(input_tokens=1, output_tokens=1), output_text=BOQ_REPLY)

    n0 = len(C.CALL_LOG)
    out = C.openai_caller(module=MODULE, client=NS(responses=Resp()))(_task(), "gpt-6-luna")
    assert out["task"] == "BOQ_MAP"
    assert seen["instructions"] == MODULE.system_prompt and seen["text"]["format"]["name"] == "boq_map"
    assert seen["text"]["format"]["schema"] == MODULE.schema and seen["text"]["format"]["strict"] is True
    assert seen["store"] is False and seen["max_output_tokens"] == C.L2_MAX_TOKENS
    assert len(C.CALL_LOG) == n0 + 1 and C.CALL_LOG[-1]["error"] == ""
    del C.CALL_LOG[n0:]


def test_anthropic_caller_gets_l2_prompt_schema():
    from l2_eval import boq_callers as C
    seen = {}

    class Msgs:
        def create(self, **kw):
            seen.update(kw)
            return NS(stop_reason="end_turn", usage=NS(input_tokens=1, output_tokens=1),
                      content=[NS(type="text", text=BOQ_REPLY)])

    n0 = len(C.CALL_LOG)
    out = C.anthropic_caller(module=MODULE, client=NS(messages=Msgs()))(_task(), "claude-haiku-5-5")
    assert out["task"] == "BOQ_MAP"
    assert seen["system"] == MODULE.system_prompt and seen["output_config"]["format"]["schema"] == MODULE.schema
    assert seen["thinking"] == {"type": "disabled"} and seen["max_tokens"] == C.L2_MAX_TOKENS
    del C.CALL_LOG[n0:]


def test_runner_uses_l2_call_log():
    from l2_eval import boq_callers as C
    assert run_l2_boq_eval.CALL_LOG is C.CALL_LOG


def test_l2_eval_imports_without_l3_eval():
    """L2 브랜치(feature/l2-boq-map)에는 l3_eval이 없다. l3_eval import를 막아도 실행기, 호출 함수를 불러올 수 있어야 한다."""
    code = ("import sys\n"
            "class Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'l3_eval' or name.startswith('l3_eval.'):\n"
            "            raise ModuleNotFoundError(name)\n"
            "sys.meta_path.insert(0, Block())\n"
            f"sys.path[:0] = [{str(HERE.parent)!r}, {str(HERE)!r}]\n"
            "import run_l2_boq_eval, l2_eval.boq_callers\n"
            "assert not any(m == 'l3_eval' or m.startswith('l3_eval.') for m in sys.modules), 'l3_eval loaded'\n"
            "print('ok')\n")
    r = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code], capture_output=True, text=True,
                       encoding="utf-8", cwd=str(HERE.parent))
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


def test_real_model_needs_env_key(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        run_l2_boq_eval.run(Namespace(primary="gpt-6-luna", sets="S24", answers=Path("x.xlsx"), out=tmp_path), {})
