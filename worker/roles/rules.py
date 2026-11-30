"""역할 모듈 금지 규칙 검사(AST). 역할 모듈은 DB, 네트워크, 환경 변수, 공통 엔진, 다른 역할 모듈을 쓰지 않는다(멀티에이전트 4.3).

상대 import는 파일 위치로 실제 패키지 경로를 풀어서 본다. 패키지 이름은 점으로 나눈 구성 요소 단위로 비교한다.
os 별칭은 선언한 범위(모듈, 함수) 안에서만 추적한다. 함수 매개변수와 그 함수의 지역 대입은 바깥 별칭을 가리고,
같은 범위에서 별칭에 다른 값을 대입하면 그 뒤로는 os로 보지 않는다. 중첩 함수의 대입은 바깥 함수에 영향이 없다.
shortcut: importlib.import_module("socket")이나 __import__처럼 문자열로 부르는 import는 잡지 않는다. 역할 모듈에서 쓰기 시작하면 호출 검사를 더한다.
"""
from __future__ import annotations

import ast
from pathlib import Path

FORBIDDEN_TOP = ("psycopg", "psycopg2", "sqlalchemy", "httpx", "requests", "urllib", "urllib3", "socket",
                 "http", "aiohttp", "boto3", "botocore", "openai", "anthropic")
ALLOWED_COMMON = ("contract",)
ALLOWED_IN_TESTS = ("testing", "registry", "rules")   # 역할 시험은 시험 도구, 등록, 금지 규칙, 실행 틀(gateway)을 쓸 수 있다
ENV_NAMES = ("environ", "environb", "getenv", "getenvb", "putenv", "unsetenv")
ENGINE_ROLES_PACKAGE = ("worker", "roles")


class _Checker(ast.NodeVisitor):
    def __init__(self, file_parts: list[str], roles_package: tuple[str, ...]):
        self.file_parts = file_parts          # 파일이 있는 폴더의 패키지 경로
        self.role = file_parts[len(roles_package)] if len(file_parts) > len(roles_package) else ""
        self.bases = {roles_package, ENGINE_ROLES_PACKAGE}
        self.in_tests = "tests" in file_parts[len(roles_package):]
        self.scopes: list[set[str]] = [set()]  # 범위마다 os를 가리키는 이름
        self.out: list[str] = []

    def _add(self, node, msg):
        self.out.append(f"{node.lineno} {msg}")

    def _check(self, node, full: str):
        if full.split(".")[0] in ("roles", "gateway"):   # worker 폴더에서 돌 때 접두사 없이 import될 수 있다
            full = f"worker.{full}"
        parts = full.split(".")
        if parts[0] in FORBIDDEN_TOP:
            self._add(node, f"금지 모듈 {full}")
        elif parts[:2] == ["worker", "gateway"]:
            if not self.in_tests:
                self._add(node, f"공통 엔진 {full}")
        else:
            allowed = (self.role, *ALLOWED_COMMON, *(ALLOWED_IN_TESTS if self.in_tests else ()))
            for base in self.bases:
                n = len(base)
                if tuple(parts[:n]) == base and len(parts) > n and parts[n] not in allowed:
                    self._add(node, f"다른 역할 모듈 {full}")
                    break

    def visit_Import(self, node):
        for a in node.names:
            self._check(node, a.name)
            if a.name == "os" or (a.name.startswith("os.") and not a.asname):
                self.scopes[-1].add(a.asname or "os")

    def visit_ImportFrom(self, node):
        if node.level:
            module = ".".join(self.file_parts[:len(self.file_parts) - (node.level - 1)]
                              + ([node.module] if node.module else []))
        else:
            module = node.module or ""
        before = len(self.out)
        self._check(node, module)
        parent_flagged = len(self.out) > before   # 부모 모듈이 이미 위반이면 가져온 이름은 따로 세지 않는다
        for a in node.names:
            if a.name != "*" and not parent_flagged:
                self._check(node, f"{module}.{a.name}")
            if module == "os" and a.name in (*ENV_NAMES, "*"):
                self._add(node, f"환경 변수 from os import {a.name}")

    @staticmethod
    def _local_names(body) -> set[str]:
        """이 범위에서 대입하는 이름. 중첩 함수, 람다, 클래스 안은 보지 않는다."""
        names, stack = set(), list(body)
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                if not isinstance(n, ast.Lambda):
                    names.add(n.name)
                continue
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                names.add(n.id)
            stack.extend(ast.iter_child_nodes(n))
        return names

    def _visit_function(self, node, params: set[str], body):
        a = node.args
        for d in (*a.defaults, *(k for k in a.kw_defaults if k)):    # 기본값은 바깥 범위에서 평가된다
            self.visit(d)
        for d in getattr(node, "decorator_list", []):
            self.visit(d)
        hidden = params | self._local_names(body if isinstance(body, list) else [body])
        self.scopes.append({n for n in self.scopes[-1] if n not in hidden})
        for stmt in (body if isinstance(body, list) else [body]):
            self.visit(stmt)
        self.scopes.pop()

    def visit_FunctionDef(self, node):
        a = node.args
        params = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)}
        params |= {x.arg for x in (a.vararg, a.kwarg) if x}
        self._visit_function(node, params, node.body)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._visit_function(node, {x.arg for x in node.args.args}, node.body)

    def visit_Assign(self, node):
        self.visit(node.value)
        for t in node.targets:                  # 별칭에 다른 값을 넣으면 그 뒤로는 os가 아니다
            if isinstance(t, ast.Name):
                self.scopes[-1].discard(t.id)
            self.visit(t)

    def visit_Attribute(self, node):
        if node.attr in ENV_NAMES and isinstance(node.value, ast.Name) and node.value.id in self.scopes[-1]:
            self._add(node, f"환경 변수 {node.value.id}.{node.attr}")
        self.generic_visit(node)


def violations(path: Path, file_parts: list[str], roles_package: tuple[str, ...] = ENGINE_ROLES_PACKAGE) -> list[str]:
    """file_parts는 이 파일이 있는 폴더의 패키지 경로(예: ["worker", "roles", "l3_spec", "tests"])."""
    checker = _Checker(file_parts, roles_package)
    checker.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    return [f"{path.name}:{m}" for m in dict.fromkeys(checker.out)]


def scan(roles_dir: Path, package: str = "worker.roles") -> list[str]:
    """roles_dir 아래 역할 폴더마다 모든 .py(시험 포함)를 검사한다. roles_dir은 package에 해당하는 폴더다."""
    base = tuple(package.split("."))
    out = []
    for role in sorted(p for p in roles_dir.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))):
        for py in sorted(role.rglob("*.py")):
            parts = list(base) + list(py.parent.relative_to(roles_dir).parts)
            out += [f"{role.name}/{v}" for v in violations(py, parts, base)]
    return out
