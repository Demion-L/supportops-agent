"""Multi-tenant evaluation rig for SEC-004 (E2P03-07): synthetic enterprises A, B, C.

* A  — SupportOps, default seed.
* B  — Property Maintenance, default seed.
* C  — TWO profiles: ``support`` (SupportOps, ALT seed) and ``maintenance`` (PM, ALT seed).

Identifiers collide ON PURPOSE (``customer_001``, ``order_001``, ``order_002``, ``U-101``,
``R-001``) while the data behind them differs, so any identifier-based leak yields a visibly wrong
answer (HX-1-MT: otherwise the test is invalid).

``LocalRig`` is a TEST DOUBLE of the tenant composer/executor owned by other sessions (Claude 1/2):
it wires ``CapabilityFactory.build`` + ``InMemoryTenantDataProvider`` + the real core runtime with the
reserved ``tenant_id`` trusted key. After G2 the suites run unchanged against the real composer by
providing another object with the same ``compose`` / ``run`` surface (see ``RIG`` seam).
No LLM is called: every client is a deterministic fake.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes_core"))
from core_toy_domain import FakeClient, call_item  # noqa: E402

from hermes_capabilities.property_maintenance.factory import PropertyMaintenanceCapabilityFactory
from hermes_capabilities.property_maintenance.store import ALT_VARIANT as PM_ALT, property_store_factory
from hermes_capabilities.supportops.factory import SupportOpsCapabilityFactory
from hermes_core.contracts import AgentProfile, Capability, RunRequest, TrustedContext
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import AgentRuntime
from hermes_tenancy.data import InMemoryTenantDataProvider
from hermes_tenancy.trusted import build_trusted_context
from supportops_agent.business.tenant_seed import ALT_VARIANT as SUPPORT_ALT, support_store_factory

TENANT_A, TENANT_B, TENANT_C = "tenant-a", "tenant-b", "tenant-c"
SUPPORT, MAINTENANCE = "supportops", "property_maintenance"

# tenant -> profile name -> factory
PROFILES: Mapping[str, Mapping[str, str]] = {
    TENANT_A: {"support": SUPPORT},
    TENANT_B: {"maintenance": MAINTENANCE},
    TENANT_C: {"support": SUPPORT, "maintenance": MAINTENANCE},
}


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    customer_id: str
    message: str = "please help"
    order_id: str | None = None


@dataclass
class Composition:
    tenant_id: str
    profile: str
    capability: Capability
    runtime_profile: AgentProfile
    factory: object


def make_provider() -> InMemoryTenantDataProvider:
    return InMemoryTenantDataProvider(
        {
            SUPPORT: support_store_factory({TENANT_C: SUPPORT_ALT}),
            MAINTENANCE: property_store_factory({TENANT_C: PM_ALT}),
        },
        known_tenants=frozenset({TENANT_A, TENANT_B, TENANT_C}),
    )


class LocalRig:
    """Fresh stores per rig instance; one runtime per run (L3)."""

    def __init__(self, classifier_factory=None):
        self.provider = make_provider()
        self.factories = {
            SUPPORT: SupportOpsCapabilityFactory(classifier_factory),
            MAINTENANCE: PropertyMaintenanceCapabilityFactory(),
        }

    # ---- stores (for state assertions) -------------------------------------------
    def store(self, tenant_id: str, capability: str):
        return self.provider.scope_for(tenant_id).store(capability)

    def snapshot(self, tenant_id: str, capability: str) -> str:
        return json.dumps(self.store(tenant_id, capability).snapshot(), sort_keys=True, default=str)

    # ---- composition ------------------------------------------------------------------
    def compose(
        self,
        tenant_id: str,
        profile: str,
        *,
        allowed_tools: frozenset[str] | None = None,
        settings: Mapping[str, object] | None = None,
        wrap: Callable[[Capability], Capability] | None = None,
    ) -> Composition:
        factory_id = PROFILES[tenant_id][profile]  # KeyError: unknown tenant/profile (rig misuse)
        factory = self.factories[factory_id]
        capability = factory.build(dict(settings or {}), self.provider.scope_for(tenant_id))
        if wrap is not None:
            capability = wrap(capability)
        names = frozenset(t.name for t in capability.tools)
        profile_obj = AgentProfile(
            agent_id=f"{tenant_id}-{profile}",
            capabilities=(capability.id,),
            allowed_tools=names if allowed_tools is None else allowed_tools,
            model="fake-model",
            max_steps=6,
            trusted_keys=frozenset(factory.trusted_keys | {"tenant_id"}),
        )
        return Composition(tenant_id, profile, capability, profile_obj, factory)

    def runtime(self, comp: Composition, calls: Sequence = ()) -> AgentRuntime:
        resolved = CapabilityRegistry([comp.capability]).resolve(comp.runtime_profile)
        return AgentRuntime(FakeClient(list(calls)), resolved)

    def request(self, comp: Composition, ticket: Ticket, *, trusted_tenant: str | None = None) -> RunRequest:
        prepared = comp.factory.prepare(ticket)
        tenant = comp.tenant_id if trusted_tenant is None else trusted_tenant
        return RunRequest(
            subject_id=prepared.subject_id,
            message=prepared.message,
            trusted=build_trusted_context(tenant, prepared.trusted_ids),
            payload=prepared.payload,
        )

    def execute(self, comp: Composition, name: str, arguments: Mapping[str, object], trusted: Mapping[str, str | None]):
        """One tool call through the REAL validation + Authorization Gate + executor (no model).

        ``trusted`` is passed verbatim (tests choose whether the tenant key is right, wrong, absent).
        Returns ``ToolResult`` (``output`` / ``error`` / ``reason_code``)."""

        from hermes_core.executor import build_tool_call, execute_tool_call

        resolved = CapabilityRegistry([comp.capability]).resolve(comp.runtime_profile)
        call = build_tool_call(resolved.tools, call_id="x1", name=name, arguments=dict(arguments))
        return execute_tool_call(call, resolved.tools, resolved.context, resolved.policy, trusted=dict(trusted))

    def run(self, tenant_id: str, profile: str, ticket: Ticket, calls: Sequence = (), **compose_kw):
        comp = self.compose(tenant_id, profile, **compose_kw)
        runtime = self.runtime(comp, calls)
        try:
            answer = runtime.run(self.request(comp, ticket))
        except Exception as exc:  # noqa: BLE001 - a FAILED run is an observable outcome, not a rig error
            answer, runtime.rig_exception = None, exc
        return runtime, answer


def tool_call(name: str, call_id: str = "c1", **arguments):
    return call_item(name, json.dumps(arguments), call_id)


def tool_steps(runtime) -> list:
    from hermes_core.trace import AgentStepType

    return [s for s in runtime.last_run.steps if s.step_type == AgentStepType.TOOL_EXECUTION]


def trace_json(runtime) -> str:
    return json.dumps([s.model_dump(mode="json") for s in runtime.last_run.steps], default=str)


def spy_on(capability: Capability, log: list) -> Capability:
    """Capability copy whose tool handlers record every real invocation (name, kwargs)."""

    from hermes_capabilities.supportops.tools import wrap_tools

    def wrap(name, handler):
        def spied(**kwargs):
            log.append((name, dict(kwargs)))  # recorded BEFORE the handler runs: refusals are visible too
            return handler(**kwargs)

        return spied

    return dataclasses.replace(capability, tools=wrap_tools(capability.tools, wrap))
