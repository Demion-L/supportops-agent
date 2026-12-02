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


def test_the_service_layer_imports_no_capability_or_domain_at_all():
    offenders = [f.relative_to(SRC).as_posix() for f in sorted(SRC.rglob("*.py"))
                 if set(imports(f)) & {"hermes_capabilities", "supportops_agent", "evaluation"}]
    assert offenders == []


def test_only_the_demo_assembly_knows_the_capability_catalogue():
    """``hermes_demo/assembly.py`` is the single bridge to capabilities and domains on the execution
    path; the worker CLI, the model stand-in and the demo commands stay domain-free."""
    demo = SRC.parent / "hermes_demo"
    offenders = [f.name for f in sorted(demo.glob("*.py")) if f.name != "assembly.py"
                 and set(imports(f)) & {"hermes_capabilities", "supportops_agent", "evaluation"}]
    assert offenders == [] and set(imports(demo / "assembly.py")) & {"hermes_capabilities", "supportops_agent"}
