"""Layering (plan C.1): routers parse input, call a service and shape the answer.

- no module under `app/api/` imports `select`, `update`, `delete` or `insert` from sqlalchemy, or an ORM
  model other than the enums and the `User` type, or touches the session itself (`db.execute`, `db.add`, `db.commit`, ...);
- services never import from `app.api`.

The agent package is held to this without exceptions. A few older dashboard routers still do it and are
listed in LEGACY with what is left to move; the list may only shrink (a listed module that is clean fails
the test, so it gets removed).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "app"
SQL_NAMES = {"select", "update", "delete", "insert"}
SESSION_CALLS = {
    "execute",
    "add",
    "add_all",
    "delete",
    "flush",
    "refresh",
    "scalar",
    "scalars",
    "get",
    "merge",
}
ALLOWED_MODEL_MODULES = {"app.models.enums", "app.models.user"}  # user: the type of the signed-in user

# Dashboard routers that still hold persistence code. Moving it into services is their packages' work.
LEGACY = {
    "api/endpoints/health.py": "readiness probe runs its own SELECT 1",
    "api/endpoints/ingest.py": "reads the key row for the ingest source",
    "api/endpoints/portfolio.py": "positions and classifications queries",
    "api/endpoints/portfolio_sharing.py": "public share queries",
    "api/endpoints/sync.py": "job status and mail cursor queries",
    "api/deps/auth.py": "dependencies resolve keys and sessions",
}


def modules() -> list[Path]:
    return sorted((APP / "api").rglob("*.py"))


def violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text())
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = {a.name for a in node.names}
            if module == "sqlalchemy" and names & SQL_NAMES:
                found.append(f"line {node.lineno}: imports {sorted(names & SQL_NAMES)} from sqlalchemy")
            if module.startswith("app.models") and module not in ALLOWED_MODEL_MODULES:
                found.append(f"line {node.lineno}: imports {module}")
        elif isinstance(node, ast.Import):
            found += [
                f"line {node.lineno}: imports {a.name}" for a in node.names if a.name.startswith("app.models")
            ]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            target = node.func.value
            if (
                isinstance(target, ast.Name)
                and target.id in {"db", "session"}
                and node.func.attr in SESSION_CALLS
            ):
                found.append(f"line {node.lineno}: {target.id}.{node.func.attr}(...)")
    return found


def relative(path: Path) -> str:
    return path.relative_to(APP).as_posix()


def test_no_sql_in_routers():
    bad = {relative(p): violations(p) for p in modules() if relative(p) not in LEGACY and violations(p)}
    assert bad == {}, f"routers must call services, not the database: {bad}"


def touches_the_session(path: Path) -> list[int]:
    """Lines where a router calls anything on `db` itself (it may only hand `db` to a service)."""
    return [
        n.lineno
        for n in ast.walk(ast.parse(path.read_text()))
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id in {"db", "session"}
    ]


def test_the_agent_package_has_no_exceptions():
    agent = [p for p in modules() if relative(p).startswith("api/endpoints/agent/")]
    assert len(agent) >= 10
    assert {relative(p): violations(p) for p in agent if violations(p)} == {}
    assert {relative(p): touches_the_session(p) for p in agent if touches_the_session(p)} == {}
    assert not any(name.startswith("api/endpoints/agent/") for name in LEGACY)


@pytest.mark.parametrize("name", sorted(LEGACY))
def test_legacy_list_only_shrinks(name):
    assert violations(APP / name), f"{name} is clean now: remove it from LEGACY"


def test_services_do_not_import_api():
    bad = []
    for path in sorted((APP / "services").rglob("*.py")) + sorted((APP / "ingest").rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.api"):
                bad.append(f"{relative(path)}:{node.lineno}")
            elif isinstance(node, ast.Import):
                bad += [f"{relative(path)}:{node.lineno}" for a in node.names if a.name.startswith("app.api")]
    assert bad == [], f"services must not import from app.api: {bad}"
