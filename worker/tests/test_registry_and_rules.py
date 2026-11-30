"""역할 모듈 등록(버전 규칙, 상대 import, 실패 격리)과 금지 규칙 검사."""
from pathlib import Path
from uuid import uuid4

import pytest

from worker.roles import registry, rules

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE = (FIXTURES / "roles" / "example" / "module.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("version, ok", [
    ("1.2", True), ("1.1", True), ("1.0", True), ("1.3", False), ("2.0", False),
    ("1.-1", False), ("1.2.0", False), ("1", False), ("", False), ("1.2\n", False), (1.2, False),
    ("1." + "9" * 4301, False), ("1.00001", True)])
def test_compatible(version, ok):
    assert registry.compatible(version, "1.2") is ok


def _package(tmp_path, monkeypatch, roles: dict[str, str]) -> str:
    """임시 역할 패키지를 만든다. 실제 roles/처럼 contract를 두어 상대 import(..contract)가 되게 한다."""
    name = f"tmproles_{uuid4().hex[:8]}"
    pkg = tmp_path / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "contract.py").write_text("from worker.roles.contract import *  # noqa: F403\n", encoding="utf-8")
    for role_dir, src in roles.items():
        (pkg / role_dir).mkdir()
        (pkg / role_dir / "module.py").write_text(src, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    return name


@pytest.mark.parametrize("version, registered", [
    ("1.2", True), ("1.1", True), ("1.3", False), ("2.0", False), ("1.2.0", False)])
def test_discover_applies_version_rule(tmp_path, monkeypatch, version, registered):
    src = EXAMPLE.replace('contract_version = "1.2"', f'contract_version = "{version}"')
    pkg = _package(tmp_path, monkeypatch, {"example": src})
    assert ("L3" in registry.discover(pkg)) is registered


def test_discover_supports_relative_imports(tmp_path, monkeypatch):
    # 팀원 역할 모듈처럼 from ..contract import, from . import helper를 쓰는 경우
    src = EXAMPLE.replace("from worker.roles.contract import", "from ..contract import") \
        .replace('MODULE = ExampleModule()', 'from . import helper\nMODULE = ExampleModule()\nassert helper.OK')
    pkg = _package(tmp_path, monkeypatch, {"example": src})
    (tmp_path / pkg / "example" / "helper.py").write_text("from ..contract import normalize_text\nOK = True\n",
                                                          encoding="utf-8")
    assert set(registry.discover(pkg)) == {"L3"}


def test_one_broken_role_does_not_block_others(tmp_path, monkeypatch):
    broken = "import not_installed_package\n"
    # properties가 목록인 깨진 스키마. 예외로 등록 전체가 멈추면 안 된다
    bad_schema = EXAMPLE + ('\nMODULE.schema = {"type": "object", "properties": [], "required": [], '
                            '"additionalProperties": False}\n')
    bool_schema = EXAMPLE + '\nMODULE.schema = {"type": "array", "items": True}\n'
    pkg = _package(tmp_path, monkeypatch, {"a_broken": broken, "b_bad_schema": bad_schema,
                                           "b_bool_schema": bool_schema, "c_ok": EXAMPLE})
    assert set(registry.discover(pkg)) == {"L3"}


def test_discover_rejects_role_outside_contract(tmp_path, monkeypatch):
    list_role = EXAMPLE + '\nMODULE.role = ["L3"]\n'
    unknown_role = EXAMPLE.replace('role = "L3"', 'role = "L9"')
    pkg = _package(tmp_path, monkeypatch, {"a_list": list_role, "b_unknown": unknown_role, "c_ok": EXAMPLE})
    assert set(registry.discover(pkg)) == {"L3"}


def test_discover_rejects_schema_outside_subset(tmp_path, monkeypatch):
    src = EXAMPLE.replace('"value": {"type": "string"}', '"value": {"type": ["string", "null"]}')
    pkg = _package(tmp_path, monkeypatch, {"example": src})
    assert registry.discover(pkg) == {}


def test_discover_finds_fixture_example():
    assert set(registry.discover("worker.tests.fixtures.roles")) == {"L3"}


def test_rules_catch_forbidden_uses():
    joined = "\n".join(rules.scan(FIXTURES / "forbidden"))
    for expected in ("금지 모듈 socket", "금지 모듈 urllib", "공통 엔진 worker.gateway",
                     "다른 역할 모듈 worker.roles.badx", "다른 역할 모듈 worker.roles.l2_boq",
                     "다른 역할 모듈 worker.roles.l3_spec", "환경 변수 os.environ", "환경 변수 system.getenv",
                     "환경 변수 from os import getenv", "공통 엔진 worker.gateway.harness",
                     "다른 역할 모듈 worker.roles.l2_boq"):
        assert expected in joined, expected
    assert "worker.roles.contract" not in joined
    assert "own_helper" not in joined


def test_rules_judge_roles_against_scanned_package(tmp_path):
    role = tmp_path / "teamroles" / "l3_spec"
    role.mkdir(parents=True)
    (role / "module.py").write_text("from ..l2_boq import checks\nfrom ..contract import normalize_text\n",
                                    encoding="utf-8")
    found = rules.scan(tmp_path / "teamroles", "teamroles")
    assert found and all(f.startswith("l3_spec/module.py:1 다른 역할 모듈 teamroles.l2_boq") for f in found)


def test_rules_track_os_alias_only_in_its_scope(tmp_path):
    role = tmp_path / "roles" / "l1_layer"
    role.mkdir(parents=True)
    (role / "module.py").write_text(
        "def a():\n    import os as config\n    return config.getenv('X')\n\n"
        "def b(config):\n    return config.getenv('X')\n\n"
        "def c():\n    config = object()\n    return config.getenv\n", encoding="utf-8")
    assert rules.scan(tmp_path / "roles") == ["l1_layer/module.py:3 환경 변수 config.getenv"]


def test_rules_follow_python_name_resolution(tmp_path):
    role = tmp_path / "roles" / "l1_layer"
    role.mkdir(parents=True)
    (role / "module.py").write_text(
        "import os as config\n"
        "def outer():\n"
        "    def inner():\n"
        "        config = object()\n"
        "        return config\n"
        "    return config.getenv('X')\n"           # 6행: 바깥 별칭은 그대로 os
        "def reset():\n"
        "    import os as env\n"
        "    env = {'getenv': 1}\n"
        "    return env.getenv\n"                   # 다시 대입한 뒤라 os가 아님
        "def default(v=config.environ):\n"         # 11행: 기본값은 바깥 범위에서 평가
        "    return v\n", encoding="utf-8")
    assert rules.scan(tmp_path / "roles") == ["l1_layer/module.py:6 환경 변수 config.getenv",
                                              "l1_layer/module.py:11 환경 변수 config.environ"]


def test_rules_report_one_line_once(tmp_path):
    role = tmp_path / "roles" / "l3_spec"
    role.mkdir(parents=True)
    (role / "module.py").write_text("from worker.roles.conformance import check_imports\n"
                                    "from worker.roles import l2_boq\n", encoding="utf-8")
    assert rules.scan(tmp_path / "roles") == [
        "l3_spec/module.py:1 다른 역할 모듈 worker.roles.conformance",
        "l3_spec/module.py:2 다른 역할 모듈 worker.roles.l2_boq"]


def test_rules_let_role_tests_use_registry_rules_and_harness(tmp_path):
    tests = tmp_path / "roles" / "l3_spec" / "tests"
    tests.mkdir(parents=True)
    src = ("from worker.roles import registry, rules\nfrom worker.gateway.harness import run_task\n"
           "from worker.roles.l2_boq import checks\n")
    (tests / "test_x.py").write_text(src, encoding="utf-8")
    (tests.parent / "module.py").write_text("from worker.roles import registry\n", encoding="utf-8")
    assert rules.scan(tmp_path / "roles") == ["l3_spec/module.py:1 다른 역할 모듈 worker.roles.registry",
                                              "l3_spec/test_x.py:3 다른 역할 모듈 worker.roles.l2_boq"]


def test_rules_allow_example_module():
    assert rules.scan(FIXTURES / "roles", "worker.tests.fixtures.roles") == []


def test_production_roles_follow_rules():
    assert rules.scan(registry.ROLES_DIR) == []
