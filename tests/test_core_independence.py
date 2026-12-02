"""K2 (HX-1): the execution core is domain-neutral, and trusted identity has one boundary.

* ``hermes_core`` imports no domain, service or evaluation package.
* ``hermes_core`` contains none of the SupportOps vocabulary (not even in comments), so the
  independence is real and not a relocation of domain names.
* ``TrustedContext`` is constructed only by application composition code.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
CORE = SRC / "hermes_core"
FORBIDDEN_ROOTS = {"supportops_agent", "hermes_service", "evaluation", "hermes_capabilities", "openai"}
VOCABULARY = re.compile(r"\b(ticket|customer|refund|order|intent|support|supportops)", re.IGNORECASE)

# Application composition code allowed to create a TrustedContext (identity boundary).
TRUSTED_CONTEXT_FACTORIES = {
    "hermes_core/contracts.py",  # the class itself
    "hermes_capabilities/supportops/agent.py",  # SupportAgent.run(): identity supplied by the app
    "hermes_capabilities/property_maintenance/capability.py",  # composition root of the second domain
    "hermes_tenancy/trusted.py",  # the ONLY tenant-aware builder (E2P03; TenantComposer calls it)
}


def _core_files() -> list[Path]:
    files = sorted(p for p in CORE.rglob("*.py") if "__pycache__" not in p.parts)
    assert len(files) >= 8
    return files


def test_core_imports_no_domain_service_or_provider_package():
    for path in _core_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert node.level == 0, f"{path.name}: relative imports are forbidden"
                roots = {(node.module or "").split(".")[0]}
            elif isinstance(node, ast.Import):
                roots = {a.name.split(".")[0] for a in node.names}
            else:
                continue
            assert not roots & FORBIDDEN_ROOTS, f"{path.name} imports {roots & FORBIDDEN_ROOTS}"


def test_core_contains_no_domain_vocabulary():
    for path in _core_files():
        hits = VOCABULARY.findall(path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name}: domain vocabulary {hits}"


def test_trusted_context_is_constructed_only_by_application_code():
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "TrustedContext"
            ):
                assert rel in TRUSTED_CONTEXT_FACTORIES, f"{rel} constructs TrustedContext"
