"""Static boundaries: core and capabilities never depend on the tenancy layer."""

import pathlib
import re

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"
IMPORT = re.compile(r"^\s*(?:from|import)\s+hermes_tenancy\b", re.M)
TENANT_WORD = re.compile(r"tenant", re.I)


def _files(pkg):
    files = list((SRC / pkg).rglob("*.py"))
    assert files
    return files


def test_core_is_tenant_neutral():
    for f in _files("hermes_core"):
        text = f.read_text()
        assert not IMPORT.search(text), f
        assert not TENANT_WORD.search(text), f"{f}: core must not know tenants"


def test_capabilities_and_domain_do_not_import_tenancy():
    for pkg in ("hermes_capabilities", "supportops_agent"):
        for f in _files(pkg):
            assert not IMPORT.search(f.read_text()), f


def test_tenancy_does_not_import_service_or_domains():
    forbidden = re.compile(r"^\s*(?:from|import)\s+(hermes_service|hermes_capabilities|supportops_agent|evaluation)\b", re.M)
    for f in _files("hermes_tenancy"):
        assert not forbidden.search(f.read_text()), f
