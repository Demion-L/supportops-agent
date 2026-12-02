"""D41: one dependency matrix for every top-level package of ``src`` -- including ``hermes_demo``, the
demonstration composition root. Core and service never depend on a concrete business domain; only the
composition root joins service, tenancy and capabilities, and nothing imports it."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PACKAGES = ("hermes_core", "hermes_tenancy", "hermes_capabilities", "supportops_agent", "hermes_service", "hermes_demo")

# package -> top-level packages it MAY import (everything else is forbidden)
ALLOWED = {
    "hermes_core": set(),
    "hermes_tenancy": {"hermes_core"},
    "hermes_capabilities": {"hermes_core", "supportops_agent"},
    "supportops_agent": {"hermes_core"},
    "hermes_service": {"hermes_core", "hermes_tenancy"},
    "hermes_demo": {"hermes_core", "hermes_tenancy", "hermes_capabilities", "supportops_agent", "hermes_service"},
}
DOMAIN_WORDS = re.compile(r"supportops|property_maintenance|support_ops", re.IGNORECASE)
NEUTRAL = ("hermes_core", "hermes_tenancy", "hermes_service")      # must not even NAME a concrete domain


def _imported_roots(source: str) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
    return roots


def _files(package: str) -> list[Path]:
    files = sorted(p for p in (SRC / package).rglob("*.py") if "__pycache__" not in p.parts)
    assert files, package
    return files


def domain_identifiers(source: str) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name):
            names.append(node.id)
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names += [a.name for a in node.names] + ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
    return [n for n in names if DOMAIN_WORDS.search(n)]


def violations(package: str, source: str, allowed=ALLOWED) -> set[str]:
    return {r for r in _imported_roots(source) if r in PACKAGES and r != package and r not in allowed[package]}


def test_the_matrix_covers_every_source_package():
    on_disk = {p.name for p in SRC.iterdir() if p.is_dir() and (p / "__init__.py").exists()
               and p.name != "hermes.egg-info" and not p.name.endswith(".egg-info")}
    tracked = {p for p in on_disk if p in PACKAGES}
    assert tracked == set(PACKAGES)


@pytest.mark.parametrize("package", PACKAGES)
def test_imports_respect_the_dependency_matrix(package):
    for path in _files(package):
        assert violations(package, path.read_text(encoding="utf-8")) == set(), path.relative_to(SRC)


def test_nobody_imports_the_demo_composition_root():
    for package in PACKAGES:
        if package == "hermes_demo":
            continue
        for path in _files(package):
            assert "hermes_demo" not in _imported_roots(path.read_text(encoding="utf-8")), path


@pytest.mark.parametrize("package", NEUTRAL)
def test_core_tenancy_and_service_do_not_name_a_concrete_domain(package):
    """Code identifiers and imports only: comments, docstrings and the legacy ``SUPPORTOPS_`` env/key
    string constants are history, not a dependency."""

    for path in _files(package):
        assert domain_identifiers(path.read_text(encoding="utf-8")) == [], path.relative_to(SRC)


def test_the_demo_root_is_the_only_package_joining_service_tenancy_and_capabilities():
    joiners = {p for p in PACKAGES if {"hermes_service", "hermes_tenancy", "hermes_capabilities"}
               <= {r for f in _files(p) for r in _imported_roots(f.read_text(encoding="utf-8"))}}
    assert joiners == {"hermes_demo"}


def test_negative_controls_the_matrix_detects_each_forbidden_edge():
    assert violations("hermes_service", "from hermes_capabilities.supportops import agent") == {"hermes_capabilities"}
    assert violations("hermes_service", "import supportops_agent") == {"supportops_agent"}
    assert violations("hermes_service", "from hermes_demo import assembly") == {"hermes_demo"}
    assert violations("hermes_core", "from hermes_tenancy.config import X") == {"hermes_tenancy"}
    assert violations("hermes_tenancy", "import hermes_service") == {"hermes_service"}
    assert violations("hermes_capabilities", "from hermes_tenancy import composer") == {"hermes_tenancy"}
    assert violations("supportops_agent", "from hermes_service import app") == {"hermes_service"}
    assert violations("hermes_demo", "from hermes_service import app\nimport hermes_core") == set()
    assert domain_identifiers("from supportops_agent import x") and domain_identifiers("def support_ops_run(): ...")
    assert domain_identifiers("property_maintenance = 1") and domain_identifiers("a.supportops")
    assert domain_identifiers("# supportops in a comment\nX = 'SUPPORTOPS_'") == []
