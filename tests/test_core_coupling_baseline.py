"""Coupling ratchet for the *legacy SupportOps shell* (``supportops_agent/runtime`` and ``tools``).

HERMES-E2P02-01 (Domain Coupling Analysis). The domain-neutral core now lives in ``hermes_core``
and is held to zero coupling by ``tests/test_core_independence.py``. This file pins what is left
in the SupportOps-side adapter files so that it can only go down; E2P02-05 removes it.

* Importing a domain module that is not listed in ``ALLOWED_DOMAIN_IMPORTS`` fails (coupling grew).
* Domain vocabulary above the ceiling in ``VOCABULARY_CEILING`` fails (coupling grew).
* Coupling that disappears also fails, with a prompt to lower the baseline. That keeps the
  numbers honest: E2P02-04/05 must tighten them deliberately, never silently.

The target state for E2P02-05 is: no entries in ``ALLOWED_DOMAIN_IMPORTS`` and a vocabulary
ceiling of 0 for the core files (the trace/step vocabulary moves to the capability contract).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "supportops_agent"

# Domain modules (SupportOps-specific). ``models`` is mixed (SupportTicket + generic trace
# models) and is tracked separately by name below.
DOMAIN_MODULES = ("supportops_agent.business", "supportops_agent.classification")

CORE_FILES = (
    "runtime/agent.py",
    "runtime/agent_state.py",
    "runtime/run_manager.py",
    "tools/executor.py",
    "tools/authorization.py",
)

# file -> domain modules / domain symbols it imports today.
ALLOWED_DOMAIN_IMPORTS: dict[str, frozenset[str]] = {
    "runtime/agent.py": frozenset(
        {
            "supportops_agent.classification",
            "supportops_agent.business.refund_evaluation",
            "supportops_agent.business.policy",
            "supportops_agent.business.refund_response",
        }
    ),
    "runtime/agent_state.py": frozenset(),
    "runtime/run_manager.py": frozenset(),
    "tools/executor.py": frozenset(),
    "tools/authorization.py": frozenset(),
}

# Domain entities from the mixed ``models`` module (generic trace models are not listed).
DOMAIN_MODEL_NAMES = frozenset({"SupportTicket", "OrderRecord", "SupportCase", "OrderStatus", "CasePriority"})
ALLOWED_DOMAIN_MODEL_IMPORTS: dict[str, frozenset[str]] = {
    "runtime/agent.py": frozenset({"SupportTicket"}),
    "runtime/agent_state.py": frozenset({"SupportTicket"}),
    "runtime/run_manager.py": frozenset(),
    "tools/executor.py": frozenset(),
    "tools/authorization.py": frozenset(),
}

# Occurrences (case-insensitive, comments included) of domain words per file. Ceiling = today.
VOCABULARY = re.compile(r"ticket|customer|refund|order|intent|classif|support", re.IGNORECASE)
VOCABULARY_CEILING: dict[str, int] = {
    "runtime/agent.py": 222,
    "runtime/agent_state.py": 8,
    "runtime/run_manager.py": 4,
    "tools/executor.py": 12,
    "tools/authorization.py": 15,
}


def _domain_imports(path: Path) -> tuple[set[str], set[str]]:
    modules: set[str] = set()
    models: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        if any(node.module == m or node.module.startswith(m + ".") for m in DOMAIN_MODULES):
            modules.add(node.module)
        if node.module == "supportops_agent.models":
            models.update(a.name for a in node.names if a.name in DOMAIN_MODEL_NAMES)
    return modules, models


def test_core_domain_imports_do_not_grow_and_baseline_is_tight():
    for rel in CORE_FILES:
        modules, models = _domain_imports(ROOT / rel)
        assert modules == ALLOWED_DOMAIN_IMPORTS[rel], (
            f"{rel}: domain imports changed {sorted(modules)} != baseline "
            f"{sorted(ALLOWED_DOMAIN_IMPORTS[rel])}; update the baseline deliberately"
        )
        assert models == ALLOWED_DOMAIN_MODEL_IMPORTS[rel], (
            f"{rel}: domain model imports changed {sorted(models)} != baseline "
            f"{sorted(ALLOWED_DOMAIN_MODEL_IMPORTS[rel])}; update the baseline deliberately"
        )


def test_core_domain_vocabulary_does_not_grow_and_baseline_is_tight():
    for rel in CORE_FILES:
        text = (ROOT / rel).read_text(encoding="utf-8")
        count = len(VOCABULARY.findall(text))
        ceiling = VOCABULARY_CEILING[rel]
        assert count <= ceiling, f"{rel}: domain vocabulary grew ({count} > {ceiling})"
        assert count == ceiling, (
            f"{rel}: coupling decreased ({count} < {ceiling}); lower VOCABULARY_CEILING to {count}"
        )


def test_baseline_covers_exactly_the_core_files():
    assert set(ALLOWED_DOMAIN_IMPORTS) == set(CORE_FILES)
    assert set(ALLOWED_DOMAIN_MODEL_IMPORTS) == set(CORE_FILES)
    assert set(VOCABULARY_CEILING) == set(CORE_FILES)
