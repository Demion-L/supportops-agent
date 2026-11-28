"""Coupling ratchet: the execution core no longer knows about SupportOps (HERMES-E2P02-05).

History: E2P02-01 pinned the coupling of the old core files (``supportops_agent/runtime`` and
``tools/{executor,authorization}``) so it could only go down. E2P02-05 moved every SupportOps
adapter into ``hermes_capabilities.supportops`` and brought the targets to zero:

* ``hermes_core`` imports no domain module and no domain model, and contains none of the
  domain vocabulary (``DOMAIN_VOCABULARY``), with a single documented residual (``classif``)
  that is owned by the core and tracked by an exact, tight ceiling.
* The legacy core paths inside ``supportops_agent`` no longer exist, except three alias shims kept
  for the Evaluation Framework until its owner migrates the imports.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
CORE = SRC / "hermes_core"

DOMAIN_ROOTS = ("supportops_agent", "hermes_capabilities")
DOMAIN_VOCABULARY = re.compile(r"\b(ticket|customer|refund|order|intent|support)", re.IGNORECASE)

# Residual owned by hermes_core (step type ``CLASSIFICATION``, summary key ``classification_failed``,
# safe code ``classification_error``): a generic "pre-step" trace name that still uses a domain
# word. Fixing it changes core trace contracts (Claude 1 / owner decision), so it is pinned, tight.
CLASSIF_RESIDUAL = re.compile(r"classif", re.IGNORECASE)
CLASSIF_CEILING = 10

# Legacy paths that must be gone (their content lives in hermes_capabilities.supportops).
REMOVED_LEGACY_PATHS = (
    "supportops_agent/runtime/agent_state.py",
    "supportops_agent/runtime/run_manager.py",
    "supportops_agent/tools/executor.py",
)
# Alias shims allowed to remain (Evaluation Framework imports; migration owner: Claude 3).
ALIAS_SHIMS = {
    "supportops_agent/runtime/agent.py": "hermes_capabilities.supportops.agent",
    "supportops_agent/tools/definitions.py": "hermes_capabilities.supportops.tools",
    "supportops_agent/tools/authorization.py": "hermes_capabilities.supportops.authorization",
}


def _core_files() -> list[Path]:
    files = sorted(p for p in CORE.rglob("*.py") if "__pycache__" not in p.parts)
    assert len(files) >= 8
    return files


def _imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(a.name for a in node.names)
    return modules


def test_core_imports_no_domain_module_or_model():
    for path in _core_files():
        offending = {m for m in _imported_modules(path) if m.split(".")[0] in DOMAIN_ROOTS}
        assert not offending, f"{path.name} imports domain modules {sorted(offending)}"


def test_core_has_zero_domain_vocabulary():
    for path in _core_files():
        hits = DOMAIN_VOCABULARY.findall(path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name}: domain vocabulary {hits}"


def test_core_classification_residual_is_pinned_and_tight():
    count = sum(len(CLASSIF_RESIDUAL.findall(p.read_text(encoding="utf-8"))) for p in _core_files())
    assert count <= CLASSIF_CEILING, f"core classification vocabulary grew ({count} > {CLASSIF_CEILING})"
    assert count == CLASSIF_CEILING, f"coupling decreased ({count}); lower CLASSIF_CEILING to {count}"


def test_legacy_core_adapters_are_removed():
    for rel in REMOVED_LEGACY_PATHS:
        assert not (SRC / rel).exists(), f"{rel} must not exist (moved to hermes_capabilities.supportops)"


def test_remaining_legacy_paths_are_pure_alias_shims():
    for rel, target in ALIAS_SHIMS.items():
        text = (SRC / rel).read_text(encoding="utf-8")
        assert "sys.modules[__name__] = _impl" in text, rel
        imported = {m for m in _imported_modules(SRC / rel) if m.split(".")[0] in DOMAIN_ROOTS}
        assert imported == {"hermes_capabilities.supportops"}, f"{rel}: {sorted(imported)}"
        assert target in text.replace("import", " ") or target.rsplit(".", 1)[1] in text, rel
        assert len(text.splitlines()) <= 15, f"{rel} is not a thin shim"


def test_domain_layer_does_not_depend_on_the_capability_package():
    """Dependency direction: capability -> domain (never the other way, shims aside)."""

    root = SRC / "supportops_agent"
    shims = {SRC / rel for rel in ALIAS_SHIMS}
    for path in sorted(root.rglob("*.py")):
        if path in shims or "__pycache__" in path.parts:
            continue
        offending = {m for m in _imported_modules(path) if m.split(".")[0] == "hermes_capabilities"}
        assert not offending, f"{path.relative_to(SRC)} imports {sorted(offending)}"
