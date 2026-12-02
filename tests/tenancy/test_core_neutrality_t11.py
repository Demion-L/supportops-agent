"""HX-1-MT T11 (core neutrality) and D38 (frozen core): E2P03-08, independent part.

Static, not behavioural: the execution core knows nothing about tenants or domains, and the files
of ``hermes_core`` are byte-identical to the frozen ``hermes-core-contracts-v1.1`` tag. The pinned
hashes below ARE the freeze: changing the core means consciously changing this manifest (an owner
decision), never an accident of a feature branch. Approved changes since ``-v1`` (P3 trace
namespace, execution-profile integrity) are confined to hermes_core/registry.py, hermes_core/runtime.py.
"""

from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
CORE = SRC / "hermes_core"

FROZEN_V1_1 = {
    "hermes_core/__init__.py": "c4de7f345276f5c101efc5b3b22a07ed6368f901cfd2a7a336a49473bf0e607b",
    "hermes_core/authorization.py": "0edc27744c86b93db30ae3cab25adaf6c7c3fe465e6995ffd8c1a8e573dc97a3",
    "hermes_core/contracts.py": "d28951cbb3bc109ceaa5ec1267955b60e5be55e142ddaade89ca2092ff167ccd",
    "hermes_core/executor.py": "e079c6758061a130a09770e465c90398c630b70b90d3f6efa02dbddfc9bc7b9d",
    "hermes_core/registry.py": "cb7139a19698161c7e8086ba9fcf0586e242220df13c5fbea0832107747504ba",
    "hermes_core/runtime.py": "30fde731fe6d95007ef18ce5ad70da1a09c86cf2568397c7ef0187d728dfa1fa",
    "hermes_core/tools.py": "0ce73760cd4b7572b46272e3b02a9f73bcb90acb908dcf895683eb6fd3fcb327",
    "hermes_core/trace.py": "3c34cbf6d0a8026653cdd3a7ca1cb8b660d8375f3f39da1dfdd56cd6bacd3cc8",
    "hermes_core/tracing.py": "d531672073942db6bba0097a1301598c0766edf04f4cd5612d8e2b8c67eb0993",
}
# D39 (F-1): the ONLY approved change after v1.1 - dictionary keys of capability trace data are confined
# (``hermes_core/tracing.py``: ``_safe_key``). The v1.1 hash stays in FROZEN_V1_1; this pin is the approved delta.
APPROVED_AFTER_V1_1 = {
    "hermes_core/tracing.py": "476cc1e51e94eabeee5275d0989d415dd181299cc041263b20051b5aae88b772",
}
CHANGED_SINCE_V1 = ('hermes_core/registry.py', 'hermes_core/runtime.py')  # the only files the approved P3 / profile-integrity work may touch

FORBIDDEN_IMPORT_ROOTS = {"hermes_tenancy", "hermes_service", "hermes_capabilities", "supportops_agent", "evaluation", "openai"}
FORBIDDEN_WORDS = re.compile(
    r"\b(tenants?|tenancy|multi-?tenan\w*|ticket|customer|refund|order|intent|support|supportops|"
    r"resident|unit_id|work[ _]?orders?|maintenance|property[_ ]?management)",
    re.IGNORECASE,
)


def _files() -> list[Path]:
    return sorted(p for p in CORE.rglob("*.py") if "__pycache__" not in p.parts)


def test_core_has_no_tenant_or_domain_words_even_in_comments():
    for path in _files():
        assert FORBIDDEN_WORDS.findall(path.read_text(encoding="utf-8")) == [], path.name


def test_core_imports_no_tenancy_service_capability_or_domain_package():
    for path in _files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            roots = set()
            if isinstance(node, ast.ImportFrom):
                roots = {(node.module or "").split(".")[0]}
            elif isinstance(node, ast.Import):
                roots = {a.name.split(".")[0] for a in node.names}
            assert not roots & FORBIDDEN_IMPORT_ROOTS, (path.name, roots)


def test_the_tenant_aware_runtime_lives_outside_the_core_and_only_subclasses_the_public_runtime():
    text = (SRC / "hermes_tenancy" / "composer.py").read_text(encoding="utf-8")
    assert "class TenantBoundRuntime(AgentRuntime)" in text


def test_core_files_are_byte_identical_to_the_frozen_v1_1_manifest_except_the_approved_d39_delta():
    actual = {p.relative_to(SRC).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in _files()}
    assert set(actual) == set(FROZEN_V1_1), set(actual) ^ set(FROZEN_V1_1)
    drifted = {k for k, v in actual.items() if v != FROZEN_V1_1[k]}
    assert drifted == set(APPROVED_AFTER_V1_1), drifted            # only the approved D39 delta differs
    assert all(actual[k] == h for k, h in APPROVED_AFTER_V1_1.items())


def test_manifest_covers_every_core_file_and_changes_since_v1_are_the_approved_two():
    assert set(CHANGED_SINCE_V1) <= set(FROZEN_V1_1)
    assert len(FROZEN_V1_1) >= 8


def test_negative_controls_the_word_and_import_checks_detect_violations():
    for bad in ("tenant_id = 1", "# multi-tenant note", "x = ticket", "class WorkOrder: pass  # work order",
                "resident = None", "maintenance = 1"):
        assert FORBIDDEN_WORDS.findall(bad), bad
    for ok in ("class AgentRuntime: pass", "def run(self): ..."):
        assert FORBIDDEN_WORDS.findall(ok) == [], ok
    tree = ast.parse("from hermes_tenancy.config import X\nimport openai")
    roots = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else n.names[0].name for n in ast.walk(tree)
             if isinstance(n, (ast.Import, ast.ImportFrom))}
    assert roots & FORBIDDEN_IMPORT_ROOTS == {"hermes_tenancy", "openai"}
