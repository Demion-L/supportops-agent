"""HX-1-MT integration stand (fake-port edition), owned by Claude 1.

Synthetic enterprises (D1, HX1-MT-CRITERIA.md):
  A = SupportOps-like, B = Property-Maintenance-like, C = both as two profiles ``support`` /
  ``maintenance``. Identifiers ``customer_001`` / ``order_001`` / ``U-101`` deliberately coincide
  between tenants and map to DIFFERENT data.

The capabilities here are *fakes with the real contract shape* (``CapabilityFactory``, tenant-scoped
store, ``trusted_params``). Claude 3's real factories replace them at G2 without changing the stand
API: ``build_stand(factories=..., store_factories=...)``. Deterministic fake LLM; no network.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import SimpleNamespace

from pydantic import BaseModel, ConfigDict

from hermes_core.contracts import Capability, PreStepResult, RunRequest, ToolSpec
from hermes_core.trace import AgentStepType
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig, TenantStatus
from hermes_tenancy.contracts import RunInput, TicketInput
from hermes_tenancy.data import InMemoryTenantDataProvider, TenantDataScope
from hermes_tenancy.memory import InMemoryTenantConfigRepository

TENANT_A, TENANT_B, TENANT_C = "tenant-a", "tenant-b", "tenant-c"


# --- tenant-scoped stores (L1) ------------------------------------------------------------------
class _Store:
    def __init__(self, tenant_id: str, rows: dict[str, dict]):
        self.tenant_id = tenant_id
        self.rows = rows
        self.effects: list[str] = []
        self.observations: list[tuple[str, str]] = []  # (trusted tenant, store tenant)
        self.lock = threading.Lock()

    def snapshot(self) -> str:
        with self.lock:
            return json.dumps({"rows": self.rows, "effects": self.effects}, sort_keys=True)


class SupportStore(_Store):
    pass


class MaintenanceStore(_Store):
    pass


def _support_rows(tenant: str) -> dict[str, dict]:
    return {"order_001": {"customer_id": "customer_001", "status": f"shipped-by-{tenant}"}}


def _maintenance_rows(tenant: str) -> dict[str, dict]:
    return {"U-101": {"resident_id": "customer_001", "issue": f"leak-reported-in-{tenant}"}}


STORE_FACTORIES = {
    "fake_support": lambda tenant: SupportStore(tenant, _support_rows(tenant)),
    "fake_maintenance": lambda tenant: MaintenanceStore(tenant, _maintenance_rows(tenant)),
}


# --- fake capabilities with the real contract shape --------------------------------------------
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str


class _NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Intake:
    name = "intake"
    step_type = AgentStepType.CLASSIFICATION
    on_failure = "continue"

    def __init__(self, kind: str):
        self._kind = kind

    def run(self, request: RunRequest, prior):
        return PreStepResult(outcome=self._kind, trace_output={"kind": self._kind})


def _bound_tools(prefix: str, owner_key: str, store: _Store) -> tuple[ToolSpec, ...]:
    def lookup(ref: str, trusted_tenant_id: str | None, **owner):
        # Defence in depth (T8): the handler checks the trusted tenant against its own store.
        store.observations.append((str(trusted_tenant_id), store.tenant_id))
        if trusted_tenant_id != store.tenant_id:
            raise PermissionError("tenant mismatch")
        row = store.rows.get(ref)
        owner_id = next(iter(owner.values()))
        if row is None or owner_id not in row.values():
            return {"found": False}  # foreign == nonexistent
        return {"found": True, **row}

    def create(trusted_tenant_id: str | None, **owner):
        store.observations.append((str(trusted_tenant_id), store.tenant_id))
        if trusted_tenant_id != store.tenant_id:
            raise PermissionError("tenant mismatch")
        with store.lock:
            store.effects.append(f"{prefix}:{next(iter(owner.values()))}")
        return {"created": True}

    def lookup_bound(ref: str, trusted_tenant_id: str | None, **owner):
        return lookup(ref, trusted_tenant_id, **owner)

    return (
        ToolSpec(f"lookup_{prefix}", "look up", _Args, lookup_bound,
                 trusted_params={"trusted_tenant_id": "tenant_id", owner_key: owner_key}),
        ToolSpec(f"create_{prefix}_case", "create", _NoArgs, create, has_side_effects=True,
                 trusted_params={"trusted_tenant_id": "tenant_id", owner_key: owner_key}),
    )


@dataclass
class FakeFactory:
    capability_id: str
    prefix: str
    owner_key: str
    store_cls: type
    trusted_keys: frozenset[str] = field(init=False)
    builds: int = 0

    def __post_init__(self):
        self.trusted_keys = frozenset({self.owner_key})

    def build(self, settings: Mapping[str, object], scope: TenantDataScope) -> Capability:
        self.builds += 1
        store = scope.store(self.capability_id)
        assert isinstance(store, self.store_cls)
        return Capability(
            id=self.capability_id,
            tools=_bound_tools(self.prefix, self.owner_key, store),
            pre_steps=(_Intake(self.prefix),),  # fresh instance per build (L2)
            trace_vocabulary={"kind": frozenset({self.prefix})},
        )

    def prepare(self, ticket: TicketInput) -> RunInput:
        return RunInput(
            subject_id=ticket.ticket_id,
            message=ticket.message,
            trusted_ids={self.owner_key: ticket.customer_id},
            payload=ticket.order_id,
        )


def make_factories() -> dict[str, FakeFactory]:
    return {
        "fake_support": FakeFactory("fake_support", "order", "customer_id", SupportStore),
        "fake_maintenance": FakeFactory("fake_maintenance", "unit", "resident_id", MaintenanceStore),
    }


# --- configuration of A / B / C ------------------------------------------------------------------
def _profile(name: str, cap: str, prefix: str, **over) -> ExecutionProfileConfig:
    base = dict(
        name=name, capabilities=(cap,),
        allowed_tools=frozenset({f"lookup_{prefix}", f"create_{prefix}_case"}),
        model="fake-model", max_steps=4,
    )
    base.update(over)
    return ExecutionProfileConfig(**base)


SUPPORT_PROFILE = lambda **o: _profile("support", "fake_support", "order", **o)  # noqa: E731
MAINT_PROFILE = lambda **o: _profile("maintenance", "fake_maintenance", "unit", **o)  # noqa: E731


def config_a(version: int = 1, **over) -> TenantConfig:
    return TenantConfig(tenant_id=TENANT_A, version=version, status=over.pop("status", TenantStatus.ACTIVE),
                        default_profile="support", profiles={"support": over.pop("support", SUPPORT_PROFILE())})


def config_b(version: int = 1, **over) -> TenantConfig:
    return TenantConfig(tenant_id=TENANT_B, version=version, status=over.pop("status", TenantStatus.ACTIVE),
                        default_profile="maintenance", profiles={"maintenance": MAINT_PROFILE()})


def config_c(version: int = 1, **over) -> TenantConfig:
    return TenantConfig(tenant_id=TENANT_C, version=version, status=over.pop("status", TenantStatus.ACTIVE),
                        default_profile="support",
                        profiles={"support": SUPPORT_PROFILE(), "maintenance": MAINT_PROFILE()})


# --- the stand -------------------------------------------------------------------------------------
@dataclass
class Stand:
    repository: InMemoryTenantConfigRepository
    provider: InMemoryTenantDataProvider
    factories: dict
    composer: DefaultTenantComposer

    def store(self, tenant: str, capability: str) -> _Store:
        return self.provider.scope_for(tenant).store(capability)


def build_stand(*, factories=None, store_factories=None, seed=True) -> Stand:
    repo = InMemoryTenantConfigRepository()
    provider = InMemoryTenantDataProvider(store_factories or STORE_FACTORIES)
    factories = factories or make_factories()
    if seed:
        for cfg in (config_a(), config_b(), config_c()):
            repo.publish(cfg)
    return Stand(repo, provider, factories, DefaultTenantComposer(repo, factories, provider))


# --- deterministic fake LLM -------------------------------------------------------------------------
class ScriptedClient:
    """Requests one tool call (``lookup`` then ``create``), then answers by echoing tool output."""

    def __init__(self, calls: list[tuple[str, dict]]):
        self.calls = calls
        self.requests: list[dict] = []
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        n = len(self.requests)
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, total_tokens=2)
        if n == 1 and self.calls:
            output = [SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args),
                                      call_id=f"c{i}") for i, (name, args) in enumerate(self.calls)]
            return SimpleNamespace(id="r1", output=output, output_text="", usage=usage)
        echoed = "|".join(i["output"] for i in kwargs["input"] if isinstance(i, dict) and "output" in i) \
            if isinstance(kwargs.get("input"), list) else ""
        return SimpleNamespace(id=f"r{n}", output=[], output_text=f"answer:{echoed}", usage=usage)


def run_ticket(stand: Stand, tenant: str, profile: str | None, ticket: TicketInput,
               calls: list[tuple[str, dict]]) -> tuple[str, ScriptedClient]:
    composition = stand.composer.compose(tenant, profile)
    request = stand.composer.prepare_run(composition, ticket)
    client = ScriptedClient(calls)
    answer = stand.composer.new_runtime(composition, client).run(request)
    return answer, client


SUPPORT_CALLS = [("lookup_order", {"ref": "order_001"}), ("create_order_case", {})]
MAINT_CALLS = [("lookup_unit", {"ref": "U-101"}), ("create_unit_case", {})]
TICKET = TicketInput(ticket_id="t-1", customer_id="customer_001", message="hello", order_id="order_001")
