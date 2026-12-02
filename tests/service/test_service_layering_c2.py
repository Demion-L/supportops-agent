"""Layering of the service slice: service -> tenancy -> core; no domain, capability or LLM client."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "hermes_service"
FORBIDDEN = {"supportops_agent", "hermes_capabilities", "evaluation", "openai", "anthropic", "httpx", "requests"}


def imports(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module.split(".")[0]


def test_execution_and_repositories_import_no_domain_capability_or_model_client():
    files = [*sorted((SRC / "execution").glob("*.py")), SRC / "repositories" / "run_store.py",
             SRC / "repositories" / "tenant_configs.py"]
    assert len(files) >= 4
    for f in files:
        assert not (set(imports(f)) & FORBIDDEN), f.name


def test_executor_uses_only_ports_not_postgres_or_http():
    mods = set(imports(SRC / "execution" / "executor.py"))
    assert not (mods & {"psycopg", "psycopg_pool", "fastapi", "starlette"}), mods
