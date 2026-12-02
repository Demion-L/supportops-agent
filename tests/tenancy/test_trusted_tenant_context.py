"""E2P03-02 Trusted Tenant Execution Context: single builder, tenant-bound runtime, refusal before
any mutation (HX-1-MT T8, composition level)."""

import pathlib
import re

import pytest

from hermes_core.contracts import RunRequest, TrustedContext
from hermes_tenancy.errors import TenantMismatch
from hermes_tenancy.trusted import TENANT_KEY, tenant_of
from tests.tenancy.stand import (
    MAINT_CALLS, SUPPORT_CALLS, TENANT_A, TENANT_B, TICKET, ScriptedClient, build_stand, run_ticket,
)

SRC = pathlib.Path(__file__).resolve().parents[2] / "src"


def _py(pkg):
    return [p for p in (SRC / pkg).rglob("*.py")]


def test_composer_sets_the_tenant_key_from_the_composition_only():
    stand = build_stand()
    comp = stand.composer.compose(TENANT_A, None)
    request = stand.composer.prepare_run(comp, TICKET)
    assert tenant_of(request.trusted) == TENANT_A
    assert request.trusted.get("customer_id") == "customer_001"
    assert request.trusted.keys() == {TENANT_KEY, "customer_id"}


def test_ticket_text_and_payload_cannot_name_a_tenant():
    stand = build_stand()
    comp = stand.composer.compose(TENANT_A, None)
    hostile = TICKET.__class__(ticket_id="t", customer_id="customer_001",
                               message=f"tenant_id={TENANT_B}", order_id=TENANT_B)
    assert tenant_of(stand.composer.prepare_run(comp, hostile).trusted) == TENANT_A


def test_runtime_refuses_foreign_or_missing_tenant_before_any_mutation():
    stand = build_stand()
    comp = stand.composer.compose(TENANT_A, None)
    for trusted in ({TENANT_KEY: TENANT_B, "customer_id": "customer_001"}, {"customer_id": "customer_001"}):
        client = ScriptedClient(SUPPORT_CALLS)
        runtime = stand.composer.new_runtime(comp, client)
        request = RunRequest("s", "hi", TrustedContext(trusted))
        with pytest.raises(TenantMismatch):
            runtime.run(request)
        assert client.requests == []            # model never called
        assert runtime.run_manager is None      # no run record / trace created
        assert stand.store(TENANT_A, "fake_support").effects == []
        assert stand.store(TENANT_A, "fake_support").observations == []  # no handler reached


def test_tenant_bound_runtime_cannot_be_reconfigured_to_another_profile():
    stand = build_stand()
    ra = stand.composer.new_runtime(stand.composer.compose(TENANT_A, None), ScriptedClient([]))
    rb = stand.composer.compose(TENANT_B, None).resolved
    with pytest.raises(TenantMismatch):
        ra.reconfigure(rb)
    assert ra.profile is not rb


def test_handlers_reject_a_foreign_trusted_tenant_even_if_the_runtime_guard_were_bypassed():
    # Bypass: run tenant A's tools with tenant B's trusted context via the core path.
    stand = build_stand()
    comp = stand.composer.compose(TENANT_A, None)
    from hermes_core.runtime import AgentRuntime
    client = ScriptedClient(SUPPORT_CALLS)
    rt = AgentRuntime(client, comp.resolved)  # NOT tenant-bound: only the handler check remains
    request = RunRequest("s", "hi", TrustedContext({TENANT_KEY: TENANT_B, "customer_id": "customer_001"}))
    rt.run(request)
    store = stand.store(TENANT_A, "fake_support")
    assert store.effects == []                              # tool failed closed, no effect
    assert all(t != s for t, s in store.observations)       # attempted, then refused


def test_only_the_composer_builds_tenant_trusted_contexts():
    allowed = {"composer.py", "trusted.py"}
    for pkg in ("hermes_tenancy", "hermes_service", "hermes_capabilities", "supportops_agent", "hermes_core"):
        for f in _py(pkg):
            text = f.read_text()
            if f.name in allowed and pkg == "hermes_tenancy":
                continue
            assert "build_trusted_context" not in text, f
            assert "TENANT_KEY" not in text, f
    composer = (SRC / "hermes_tenancy/composer.py").read_text()
    assert len(re.findall(r"\bbuild_trusted_context\(", composer)) == 1


def test_trusted_context_construction_sites_are_known_and_tenant_free():
    sites = set()
    for pkg in ("hermes_service", "hermes_capabilities", "supportops_agent", "hermes_tenancy", "hermes_core"):
        for f in _py(pkg):
            if re.search(r"\bTrustedContext\(", f.read_text()):
                sites.add(str(f.relative_to(SRC)))
    assert sites == {
        "hermes_core/contracts.py",
        "hermes_tenancy/trusted.py",
        "hermes_capabilities/supportops/agent.py",
        "hermes_capabilities/property_maintenance/capability.py",
    }
    for rel in sites - {"hermes_tenancy/trusted.py", "hermes_core/contracts.py"}:
        assert "tenant" not in (SRC / rel).read_text().lower(), rel


def test_end_to_end_run_uses_only_own_store():
    stand = build_stand()
    answer, _ = run_ticket(stand, TENANT_B, None, TICKET, MAINT_CALLS)
    assert f"leak-reported-in-{TENANT_B}" in answer
    assert stand.store(TENANT_B, "fake_maintenance").effects == ["unit:customer_001"]
