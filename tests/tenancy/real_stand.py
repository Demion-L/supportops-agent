"""HX-1-MT stand on the REAL components (E2P03-08, independent part).

Real: ``SupportOpsCapabilityFactory`` / ``PropertyMaintenanceCapabilityFactory``, tenant-scoped
``SupportStore`` / ``PropertyStore`` (colliding identifiers, different data per tenant), the real
``DefaultTenantComposer`` / ``TenantBoundRuntime`` / ``InMemoryTenantDataProvider`` and the real core
runtime. Only the LLM client is a deterministic script (no network, no cost).

The stand is neutral about WHERE configuration is read from: it takes any ``TenantConfigRepository``
(in-memory here, ``PgTenantConfigRepository`` in the PG variants).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace

from hermes_capabilities.property_maintenance.factory import PropertyMaintenanceCapabilityFactory
from hermes_capabilities.property_maintenance.store import ALT_VARIANT as PM_ALT, property_store_factory
from hermes_capabilities.supportops.factory import SupportOpsCapabilityFactory
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig
from hermes_tenancy.contracts import TicketInput
from hermes_tenancy.data import InMemoryTenantDataProvider
from hermes_tenancy.memory import InMemoryTenantConfigRepository
from supportops_agent.business.tenant_seed import ALT_VARIANT as SUPPORT_ALT, support_store_factory

SUPPORT, MAINT = "supportops", "property_maintenance"
SUPPORT_TOOLS = frozenset({"lookup_order", "lookup_customer", "get_order_tracking", "create_support_case"})
PM_TOOLS = frozenset({"get_unit_details", "list_open_work_orders", "create_work_order"})

SUPPORT_CALLS = [("lookup_order", {"order_id": "order_001"}),
                 ("create_support_case", {"reason": "where is it", "priority": "low"})]
PM_CALLS = [("get_unit_details", {}),
            ("create_work_order", {"category": "plumbing", "urgency": "routine",
                                   "description": "dripping tap", "estimated_cost": 100})]

# Distinct, recognisable facts of each enterprise (identifiers collide on purpose).
FACTS = {
    ("A", SUPPORT): "'amount_cents': 12999",   # default SupportOps enterprise: order_001 amount (structural: ids are random)
    ("C", SUPPORT): "'amount_cents': 2500",    # alt enterprise: same order id, other amount
    ("B", MAINT): "Maple Court",      # default PM enterprise
    ("C", MAINT): "Harbor Point",     # alt PM enterprise
}


def profile(name: str, cap: str, tools: frozenset[str], **over) -> ExecutionProfileConfig:
    base = dict(name=name, capabilities=(cap,), allowed_tools=tools, model="fake-model", max_steps=6)
    base.update(over)
    return ExecutionProfileConfig(**base)


def config_a(tenant: str, version: int = 1, *, status: str = "active", settings=None, **over) -> TenantConfig:
    return TenantConfig(tenant, version, status, "support", {"support": profile("support", SUPPORT, SUPPORT_TOOLS, **over)},
                        capability_settings=settings or {})


def config_b(tenant: str, version: int = 1, *, status: str = "active", **over) -> TenantConfig:
    return TenantConfig(tenant, version, status, "maintenance",
                        {"maintenance": profile("maintenance", MAINT, PM_TOOLS, **over)})


def config_c(tenant: str, version: int = 1, *, status: str = "active") -> TenantConfig:
    return TenantConfig(tenant, version, status, "support", {
        "support": profile("support", SUPPORT, SUPPORT_TOOLS),
        "maintenance": profile("maintenance", MAINT, PM_TOOLS)})


class RoutingClient:
    """Stateless, thread-safe scripted model: the first request of a run asks for the tool calls
    selected by the user message (``<<kind>>`` marker); the follow-up echoes the tool outputs."""

    def __init__(self, scripts: dict[str, list[tuple[str, dict]]]):
        self._scripts = scripts
        self.calls = 0
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls += 1  # approximate under threads; only used where exactness is not asserted
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, total_tokens=2)
        if "previous_response_id" not in kw:
            text = json.dumps(kw["input"], default=str)
            for kind, calls in self._scripts.items():
                if f"<<{kind}>>" in text:
                    out = [SimpleNamespace(type="function_call", name=n, arguments=json.dumps(a), call_id=f"c{i}")
                           for i, (n, a) in enumerate(calls)]
                    return SimpleNamespace(id="r1", output=out, output_text="", usage=usage)
            return SimpleNamespace(id="r1", output=[], output_text="no-script", usage=usage)
        echoed = "|".join(str(i["output"]) for i in kw["input"] if isinstance(i, dict) and "output" in i)
        return SimpleNamespace(id="r2", output=[], output_text=f"answer:{echoed}", usage=usage)


SCRIPTS = {"support": SUPPORT_CALLS, "maint": PM_CALLS}


def ticket(i: int, kind: str, customer: str, order: str) -> TicketInput:
    return TicketInput(ticket_id=f"t-{kind}-{i}", customer_id=customer, message=f"help <<{kind}>>", order_id=order)


@dataclass
class RealStand:
    repository: object
    provider: InMemoryTenantDataProvider
    factories: dict
    composer: DefaultTenantComposer

    def store(self, tenant: str, cap: str):
        return self.provider.scope_for(tenant).store(cap)

    def run(self, tenant: str, profile_name: str | None, tk: TicketInput, client=None):
        """compose -> prepare_run -> fresh tenant-bound runtime -> run. Returns (answer, runtime)."""
        comp = self.composer.compose(tenant, profile_name)
        request = self.composer.prepare_run(comp, tk)
        runtime = self.composer.new_runtime(comp, client or RoutingClient(SCRIPTS))
        return runtime.run(request), runtime


def build_real_stand(tenants: tuple[str, str, str] = ("tenant-a", "tenant-b", "tenant-c"), *, repository=None,
                     seed: bool = True) -> RealStand:
    a, b, c = tenants
    repo = repository if repository is not None else InMemoryTenantConfigRepository()
    provider = InMemoryTenantDataProvider({
        SUPPORT: support_store_factory({c: SUPPORT_ALT}),
        MAINT: property_store_factory({c: PM_ALT}),
    })
    factories = {SUPPORT: SupportOpsCapabilityFactory(), MAINT: PropertyMaintenanceCapabilityFactory()}
    if seed:
        for cfg in (config_a(a), config_b(b), config_c(c)):
            repo.publish(cfg)
    return RealStand(repo, provider, factories, DefaultTenantComposer(repo, factories, provider))
