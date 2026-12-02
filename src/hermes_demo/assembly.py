"""Composition root for Demo Mode: real factories + in-memory tenant stores + ``DefaultTenantComposer``.

This is the ONLY place on the execution path that knows the capability catalogue. The executor, the
worker and the repositories stay free of domain imports (see ``tests/service/test_service_layering_c2.py``).
The catalogue is code; tenant configuration only selects from it (ADR-001).
"""

from __future__ import annotations

from hermes_capabilities.property_maintenance.factory import PropertyMaintenanceCapabilityFactory
from hermes_capabilities.property_maintenance.store import ALT_VARIANT as PM_ALT
from hermes_capabilities.property_maintenance.store import property_store_factory
from hermes_capabilities.supportops.factory import SupportOpsCapabilityFactory
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig
from hermes_tenancy.contracts import TenantConfigRepository
from hermes_tenancy.data import InMemoryTenantDataProvider
from supportops_agent.business.tenant_seed import ALT_VARIANT as SUPPORT_ALT
from supportops_agent.business.tenant_seed import support_store_factory

DEMO_A, DEMO_B, DEMO_C = "demo-a", "demo-b", "demo-c"
_SUPPORT_TOOLS = frozenset({"lookup_order", "create_support_case"})
_PM_TOOLS = frozenset({"get_unit_details", "create_work_order"})


def build_composer(configs: TenantConfigRepository) -> DefaultTenantComposer:
    """Demo catalogue; tenant ``demo-c`` gets the ALTERNATIVE seed (same ids, different data)."""
    provider = InMemoryTenantDataProvider({
        "supportops": support_store_factory({DEMO_C: SUPPORT_ALT}),
        "property_maintenance": property_store_factory({DEMO_C: PM_ALT}),
    })
    factories = {
        "supportops": SupportOpsCapabilityFactory(),
        "property_maintenance": PropertyMaintenanceCapabilityFactory(),
    }
    return DefaultTenantComposer(configs, factories, provider)


def _profile(name: str, capability: str, tools: frozenset[str]) -> ExecutionProfileConfig:
    return ExecutionProfileConfig(name=name, capabilities=(capability,), allowed_tools=tools,
                                  model="demo-model", max_steps=6)


def demo_configs() -> list[TenantConfig]:
    """A: SupportOps. B: Property Maintenance. C: both, as two profiles (D1)."""
    support = _profile("support", "supportops", _SUPPORT_TOOLS)
    maintenance = _profile("maintenance", "property_maintenance", _PM_TOOLS)
    return [
        TenantConfig(DEMO_A, 1, "active", "support", {"support": support}),
        TenantConfig(DEMO_B, 1, "active", "maintenance", {"maintenance": maintenance}),
        TenantConfig(DEMO_C, 1, "active", "support", {"support": support, "maintenance": maintenance}),
    ]
