"""역할 패키지 아래 <역할>/module.py의 MODULE을 찾아 역할별로 등록한다. 모듈이 없는 역할은 감독이 건너뛴다.

모듈은 패키지 경로(worker.roles.<역할>.module)로 올려 `from ..contract import`, `from . import checks` 같은 상대 import가 된다.
한 모듈이 실패해도 그 모듈만 빼고 나머지는 등록한다.
"""
from __future__ import annotations

import importlib
import logging
import re
from pathlib import Path
from typing import get_args

from worker.roles.contract import CONTRACT_VERSION, Role, RoleModule, schema_violations

log = logging.getLogger(__name__)
PACKAGE = "worker.roles"
ROLES_DIR = Path(__file__).parent
_VERSION = re.compile(r"(\d+)\.(\d+)")
ROLES = get_args(Role)


def compatible(module_version: str, engine_version: str = CONTRACT_VERSION) -> bool:
    """주 번호가 같고 모듈의 부 번호가 엔진 이하면 등록한다. "주.부" 숫자 표기가 아니면 등록하지 않는다."""
    if not isinstance(module_version, str) or not isinstance(engine_version, str):
        return False
    m, e = _VERSION.fullmatch(module_version), _VERSION.fullmatch(engine_version)
    if not m or not e:
        return False
    try:
        return int(m[1]) == int(e[1]) and int(m[2]) <= int(e[2])
    except ValueError:  # 정수 변환 한도를 넘는 자릿수
        return False


def _reject(name: str, reason: str) -> None:
    log.warning("등록하지 않음 %s: %s", name, reason)


def discover(package: str = PACKAGE) -> dict[str, RoleModule]:
    root = Path(next(iter(importlib.import_module(package).__path__)))
    modules: dict[str, RoleModule] = {}
    for path in sorted(root.glob("*/module.py")):
        name = f"{package}.{path.parent.name}.module"
        try:
            m = getattr(importlib.import_module(name), "MODULE", None)
        except Exception as e:  # 한 역할의 import 실패가 다른 역할 등록을 막지 않게 한다
            _reject(name, f"import 실패 {e!r}")
            continue
        if not isinstance(m, RoleModule):
            _reject(name, "MODULE이 역할 모듈 계약을 따르지 않는다")
        elif not isinstance(m.role, str) or m.role not in ROLES:
            _reject(name, f"역할 {m.role!r}은 계약에 없다")
        elif not compatible(m.contract_version):
            _reject(name, f"계약 {m.contract_version}는 엔진 {CONTRACT_VERSION}와 맞지 않는다")
        elif bad := schema_violations(m.schema):
            _reject(name, f"응답 스키마 허용 범위 밖 {bad}")
        elif m.role in modules:
            _reject(name, f"역할 {m.role} 모듈이 이미 있다")
        else:
            modules[m.role] = m
    return modules
