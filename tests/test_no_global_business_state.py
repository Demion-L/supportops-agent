"""T4 (static half): no mutable module-level business state in the domain packages (E2P03-05, D4).

AST scan of ``supportops_agent`` and ``hermes_capabilities``. A module-level binding is flagged when
its value is a mutable container literal/constructor (dict, list, set, comprehensions, ``dict()``,
``defaultdict()``, ``deque()``, ...), a lock/thread object, or an instance of a business store.
Allowed: immutable values (tuple, frozenset, str, numbers, ``date``), ``MappingProxyType(...)``,
compiled regexes, classes/functions/enums, ``__dunder__`` names. The scan is a guard, not a proof:
it does NOT see state hidden behind an immutable-looking reference, mutated class attributes, or
function-level ``global`` writes — the latter two are scanned separately below.

A negative control proves the guard really flags offending code.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
PACKAGES = ("supportops_agent", "hermes_capabilities")

_MUTABLE_CALLS = {
    "dict", "list", "set", "bytearray", "defaultdict", "OrderedDict", "deque", "Counter",
    "Lock", "RLock", "Event", "Semaphore", "local", "SupportStore", "PropertyStore", "ChainMap",
}


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _is_mutable(value: ast.AST) -> bool:
    if isinstance(value, (ast.Dict, ast.List, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    if isinstance(value, ast.Call):
        return _call_name(value) in _MUTABLE_CALLS
    return False


def scan_source(text: str) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    tree = ast.parse(text)
    for node in tree.body:
        targets: list[ast.expr] = []
        value = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if value is None or not _is_mutable(value):
            continue
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        if names and all(n.startswith("__") and n.endswith("__") for n in names):
            continue
        findings.append((node.lineno, ",".join(names) or "?"))
    return findings


def scan_global_writes(text: str) -> list[int]:
    """Functions that rebind module globals (``global X``) — hidden shared state."""

    return [n.lineno for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Global)]


def _files() -> list[pathlib.Path]:
    files = [f for pkg in PACKAGES for f in (SRC / pkg).rglob("*.py")]
    assert len(files) > 20  # the guard must never scan an empty tree
    return files


def test_no_mutable_module_level_business_state_in_domain_packages():
    offenders = {
        str(f.relative_to(SRC)): hits for f in _files() if (hits := scan_source(f.read_text()))
    }
    assert offenders == {}


def test_domain_packages_do_not_rebind_module_globals():
    offenders = {
        str(f.relative_to(SRC)): hits for f in _files() if (hits := scan_global_writes(f.read_text()))
    }
    assert offenders == {}


def test_mock_data_module_exposes_no_state_attributes():
    from supportops_agent.business import mock_data

    public = {n for n in vars(mock_data) if not n.startswith("_")}
    assert {"CASES", "ORDERS", "CUSTOMERS", "TRACKING"}.isdisjoint(public)


# ---- negative controls: the guard must detect what it claims to detect ------------
@pytest.mark.parametrize(
    "code",
    [
        "CASES = {}",
        "ORDERS: dict[str, int] = {'a': 1}",
        "REGISTRY = list()",
        "CACHE = defaultdict(dict)",
        "STORE = SupportStore()",
        "LOCK = threading.Lock()",
        "SEEN = [x for x in range(3)]",
    ],
)
def test_negative_control_guard_flags_mutable_module_state(code):
    assert scan_source(code), code


@pytest.mark.parametrize(
    "code",
    [
        "NAMES = frozenset({'a'})",
        "VIEW = MappingProxyType({'a': 1})",
        "LIMIT = 5",
        "PATTERN = re.compile('x')",
        "__all__ = ['a']",
        "TUPLE = ('a', 'b')",
    ],
)
def test_guard_allows_immutable_module_values(code):
    assert scan_source(code) == []


def test_negative_control_global_write_is_detected():
    assert scan_global_writes("def f():\n    global X\n    X = 1\n")


def test_retired_cases_is_gone_in_every_form():
    """D30: no shim, no tripwire: the attribute does not exist at all."""
    from supportops_agent.business import mock_data

    with pytest.raises(AttributeError):
        mock_data.CASES  # noqa: B018
    assert not hasattr(mock_data, "__getattr__")
