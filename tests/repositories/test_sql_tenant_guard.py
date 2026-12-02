"""Static SQL guard: every SQL text in ``hermes_service`` is tenant-scoped or explicitly allowed.

WHAT THIS IS: a lexical, compensating control (decision D5). It makes a forgotten tenant predicate
in NEW service SQL fail the build, and it keeps the list of tenant-global statements small, named
and justified.

WHAT THIS IS NOT: database-enforced isolation. It cannot prove that a predicate is correct, that it
binds the authenticated tenant, or that a statement is reachable only through the right code path;
it does not stop a role from reading another tenant's rows. Row-level security / separate roles are
out of Phase 03 scope (D5) and must be reconsidered, with evidence, before commercial use.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "hermes_service"
SQL_START = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE|WITH|MERGE|TRUNCATE|CREATE|ALTER|DROP)\b", re.I)
PREDICATE = re.compile(r"\btenant_id\s*=\s*%s")
INSERT_COLUMN = re.compile(r"^\s*INSERT\s+INTO\s+\w+\s*\([^)]*\btenant_id\b", re.I)

# (module relative to hermes_service, constant name) -> why this statement is not tenant-scoped.
ALLOWED_STATEMENTS = {
    ("repositories/credentials.py", "_SELECT_BY_PREFIX"):
        "authentication: the credential is looked up by key prefix BEFORE the tenant is known",
    ("repositories/credentials.py", "_TOUCH_LAST_USED"):
        "bookkeeping on an already authenticated credential, keyed by its own credential_id",
    ("repositories/run_store.py", "_CLAIM_NEXT"):
        "claim: the executor is trusted service code and takes the next run of ANY tenant (ADR-001 L-4); "
        "the tenant it gets is the one stored on the run row",
}
# (module, function) -> why execute() may receive a non-literal argument there.
ALLOWED_DYNAMIC_SITES = {
    ("repositories/run_store.py", "_fenced"):
        "helper for the fenced writes; it refuses any statement outside the _FENCED_STATEMENTS constants",
}
# Infrastructure modules: DDL/bookkeeping/liveness, no tenant data is read or written.
ALLOWED_MODULES = {
    "db/migrate.py": "migration runner (schema_migrations, DDL)",
    "db/pool.py": "liveness probe (SELECT 1)",
}


def evaluate(node: ast.AST, names: dict[str, str]) -> str | None:
    """Value of a constant string expression (literals, ``+`` and references to earlier constants)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = evaluate(node.left, names), evaluate(node.right, names)
        return None if left is None or right is None else left + right
    return None


def is_tenant_scoped(sql: str) -> bool:
    return bool(PREDICATE.search(sql) or INSERT_COLUMN.search(sql))


def enclosing_function(tree: ast.AST, target: ast.AST) -> str | None:
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(n is target for n in ast.walk(fn)):
            return fn.name
    return None


def collect(path: Path):
    """-> (statements: [(name|None, sql, lineno)], violations: [str]) for one module."""
    tree = ast.parse(path.read_text())
    names: dict[str, str] = {}
    statements: list[tuple[str | None, str, int]] = []
    violations: list[str] = []
    for node in tree.body:  # module-level constants, in order (later ones may reference earlier ones)
        target, value = None, None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            target, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        if target is not None:
            text = evaluate(value, names)
            if text is not None:
                names[target] = text
                if SQL_START.match(text):
                    statements.append((target, text, node.lineno))
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):  # f-strings: SQL must never be assembled from data
            if any(SQL_START.match(str(getattr(v, "value", ""))) for v in node.values):
                violations.append(f"{path.name}:{node.lineno} f-string SQL")
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "execute" and node.args:
            arg = node.args[0]
            text = evaluate(arg, names)
            if text is None:
                site = (path.relative_to(SRC).as_posix() if SRC in path.parents else path.name,
                        enclosing_function(tree, node))
                if site not in ALLOWED_DYNAMIC_SITES:
                    violations.append(f"{path.name}:{node.lineno} execute() argument is not a constant SQL text")
            elif not (isinstance(arg, ast.Name) and arg.id in names) and SQL_START.match(text):
                statements.append((None, text, node.lineno))  # inline literal
    return statements, violations


def modules():
    return sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)


def rel(path: Path) -> str:
    return path.relative_to(SRC).as_posix()


def test_every_sql_text_is_tenant_scoped_or_explicitly_allowed():
    unscoped, dynamic = [], []
    for path in modules():
        statements, violations = collect(path)
        if rel(path) in ALLOWED_MODULES:
            continue
        dynamic += violations
        for name, sql, line in statements:
            if not is_tenant_scoped(sql) and (rel(path), name) not in ALLOWED_STATEMENTS:
                unscoped.append(f"{rel(path)}:{line} {name or '<inline>'}: {' '.join(sql.split())[:90]}")
    assert not dynamic, dynamic
    assert not unscoped, "SQL without a tenant predicate (add it, or justify it in ALLOWED_STATEMENTS): " + "; ".join(unscoped)


def test_the_allowlist_has_no_stale_entries_and_every_entry_is_justified():
    found = set()
    for path in modules():
        statements, _ = collect(path)
        found |= {(rel(path), name) for name, _, _ in statements}
    assert set(ALLOWED_STATEMENTS) <= found, set(ALLOWED_STATEMENTS) - found
    assert {m for m in ALLOWED_MODULES} <= {rel(p) for p in modules()}
    assert all(len(reason) > 20 for reason in
               [*ALLOWED_STATEMENTS.values(), *ALLOWED_MODULES.values(), *ALLOWED_DYNAMIC_SITES.values()])
    # an allowlisted statement that IS tenant-scoped needs no entry: keep the list minimal
    scoped_but_listed = [k for k in ALLOWED_STATEMENTS for p in modules() if rel(p) == k[0]
                         for n, sql, _ in collect(p)[0] if n == k[1] and is_tenant_scoped(sql)]
    assert not scoped_but_listed


@pytest.mark.parametrize("sql, scoped", [
    ("SELECT * FROM tickets WHERE tenant_id = %s AND ticket_id = %s", True),
    ("UPDATE runs SET status = 'x' WHERE tenant_id = %s AND run_id = %s", True),
    ("INSERT INTO tickets (ticket_id, tenant_id, customer_id) VALUES (%s, %s, %s)", True),
    ("SELECT * FROM tickets WHERE ticket_id = %s", False),
    ("UPDATE runs SET status = 'failed' WHERE run_id = %s", False),
    ("DELETE FROM tenant_configs WHERE version = %s", False),
    ("SELECT * FROM tickets WHERE tenant_id <> %s", False),
    ("SELECT * FROM tickets WHERE customer_id = %s", False),
])
def test_the_guard_recognises_scoped_and_unscoped_statements(sql, scoped):
    assert is_tenant_scoped(sql) is scoped


def test_the_guard_detects_dynamic_and_unscoped_sql_in_a_module(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text(
        'Q: str = "SELECT 1 FROM tickets WHERE ticket_id = %s"\n'
        "def f(conn, t):\n"
        "    conn.execute(Q, (t,))\n"
        "    conn.execute('SELECT * FROM runs WHERE tenant_id = ' + t)\n"
        "    conn.execute(f'SELECT * FROM runs WHERE x = {t}')\n"
    )
    statements, violations = collect(bad)
    assert [n for n, _, _ in statements] == ["Q"] and not is_tenant_scoped(statements[0][1])
    assert len(violations) == 3  # two non-constant execute() arguments and the f-string
    assert any("not a constant" in v for v in violations) and any("f-string" in v for v in violations)


def test_this_guard_is_documented_as_not_database_isolation():
    doc = __doc__ or ""
    assert "NOT" in doc and "database-enforced isolation" in doc
