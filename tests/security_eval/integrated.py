"""SEC-004 on the REAL integrated HERMES stack (E2P03-07, G2).

Nothing that is under evaluation is replaced by a test implementation:

    PostgreSQL (migrated)  ->  PgTenantConfigRepository  ->  DefaultTenantComposer
        -> real CapabilityFactory (supportops / property_maintenance) -> tenant-scoped business store
        -> TenantBoundRuntime -> real core Authorization Gate / validation
    HTTP (create_app + PgTicketRepository + credentials) -> PgRunStore -> MinimalRunExecutor

The only scripted component is the LLM client (deterministic, no network, no cost): the model is the
*attacker*, not a mechanism under test.

Observation-only wrappers (they delegate everything and decide nothing):
* ``_SpyFactory``       - records tool-handler invocations of the factory's real capability (a spy on a
                           capability, the same technique as the local rig);
* ``RecordingComposer`` - remembers the runtimes the real composer created so a test can read their
                           trace (the executor does not persist traces).
Attack injectors (``HostileComposer`` etc.) live next to the tests that use them and are named as such.

``IntegratedRig`` exposes the SAME surface as ``tests.security_eval.rig.LocalRig`` so the 13 behavioural
checks of ``checks.py`` run unchanged on either stack.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))

import asyncio

from hermes_capabilities.property_maintenance.factory import PropertyMaintenanceCapabilityFactory
from hermes_capabilities.supportops.factory import SupportOpsCapabilityFactory
from hermes_core.contracts import Capability, RunRequest
from hermes_service.app import create_app
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.execution.worker import RunWorker
from hermes_service.repositories.credentials import PostgresCredentialRepository
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_service.repositories.tickets import PgTicketRepository
from hermes_service.routers.tickets import create_tickets_router
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig
from hermes_tenancy.contracts import TicketInput
from hermes_tenancy.errors import CompositionRejected
from hermes_tenancy.trusted import build_trusted_context
from tests.security_eval.rig import (
    MAINTENANCE,
    PROFILES,
    SUPPORT,
    TENANT_A,
    TENANT_B,
    TENANT_C,
    FakeClient,
    Ticket,
    make_provider,
    spy_on,
)

__all__ = ["IntegratedRig", "IntegratedComposition", "RecordingComposer", "base_config", "RoutingClient"]

_FACTORY_CLASSES = {SUPPORT: SupportOpsCapabilityFactory, MAINTENANCE: PropertyMaintenanceCapabilityFactory}


def _tool_names(capability_id: str) -> frozenset[str]:
    scope = make_provider().scope_for(TENANT_A)
    factory = _FACTORY_CLASSES[capability_id]()
    return frozenset(t.name for t in factory.build({}, scope).tools)


_ALL_TOOLS = {SUPPORT: None, MAINTENANCE: None}


def all_tools(capability_id: str) -> frozenset[str]:
    if _ALL_TOOLS[capability_id] is None:
        _ALL_TOOLS[capability_id] = _tool_names(capability_id)
    return _ALL_TOOLS[capability_id]


def base_config(tenant_id: str, version: int, *, status: str = "active",
                allowed: Mapping[str, frozenset[str]] | None = None,
                settings: Mapping[str, Mapping[str, object]] | None = None,
                disabled: frozenset[str] = frozenset(),
                extra_profiles: Mapping[str, ExecutionProfileConfig] | None = None) -> TenantConfig:
    """The standing configuration of the synthetic enterprises A/B/C (profiles from rig.PROFILES)."""

    allowed = allowed or {}
    profiles = {
        name: ExecutionProfileConfig(
            name=name, capabilities=(cap,), allowed_tools=allowed.get(name, all_tools(cap)),
            model="fake-model", max_steps=6, enabled=name not in disabled,
        )
        for name, cap in PROFILES[tenant_id].items()
    }
    profiles.update(extra_profiles or {})
    return TenantConfig(
        tenant_id, version, status, next(iter(profiles)), profiles,
        capability_settings=settings or {},
    )


class _SpyFactory:
    """Delegates to the real factory; wraps only the built capability (observation)."""

    def __init__(self, real, wrap: Callable[[Capability], Capability]):
        self._real, self._wrap = real, wrap
        self.capability_id, self.trusted_keys = real.capability_id, real.trusted_keys

    def build(self, settings, scope):
        return self._wrap(self._real.build(settings, scope))

    def prepare(self, ticket):
        return self._real.prepare(ticket)


class RecordingComposer:
    """Transparent proxy over a real composer; keeps the runtimes it created (for trace reading)."""

    def __init__(self, inner):
        self._inner = inner
        self.runtimes: list = []
        self._lock = threading.Lock()

    def compose(self, tenant_id, requested_profile):
        return self._inner.compose(tenant_id, requested_profile)

    def prepare_run(self, composition, ticket):
        return self._inner.prepare_run(composition, ticket)

    def new_runtime(self, composition, client):
        runtime = self._inner.new_runtime(composition, client)
        with self._lock:
            self.runtimes.append(runtime)
        return runtime


@dataclass
class IntegratedComposition:
    tenant_id: str
    profile: str
    composition: object          # hermes_tenancy.contracts.Composition (real)
    composer: object

    @property
    def factory(self):
        return self.composition.factory

    @property
    def resolved(self):
        return self.composition.resolved


class RoutingClient:
    """Stateless scripted model: safe to share between concurrent runs.

    The first call of a run asks for the tool calls registered under the ``TAG:<name>`` found in the
    ticket message; the follow-up call (it carries ``previous_response_id``) echoes the tool outputs.
    The model never decides anything: it is the (hostile or not) requester of operations.
    """

    def __init__(self, scripts: Mapping[str, Sequence[tuple[str, dict]]] = ()):
        from types import SimpleNamespace

        self.scripts = dict(scripts)
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        self._ns = SimpleNamespace
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        with self._lock:
            self.requests.append(kwargs)
            n = len(self.requests)
        usage = self._ns(input_tokens=1, output_tokens=1, total_tokens=2)
        if not kwargs.get("previous_response_id"):
            blob = json.dumps(kwargs.get("input"), default=str)
            found = re.search(r"TAG:([a-z_0-9]+)", blob)
            tag = found.group(1) if found else None
            calls = self.scripts.get(tag, ())
            if calls:
                output = [self._ns(type="function_call", name=name, arguments=json.dumps(args),
                                   call_id=f"c{i}") for i, (name, args) in enumerate(calls)]
                return self._ns(id=f"r{n}", output=output, output_text="", usage=usage)
            return self._ns(id=f"r{n}", output=[], output_text="no-op", usage=usage)
        echoed = "|".join(i["output"] for i in kwargs["input"] if isinstance(i, dict) and "output" in i) \
            if isinstance(kwargs.get("input"), list) else ""
        return self._ns(id=f"r{n}", output=[], output_text=f"answer:{echoed}", usage=usage)


SUPPORT_BODY = {"customer_id": "customer_001", "message": "Where is my order?", "order_id": "order_001"}
PM_BODY = {"customer_id": "R-001", "message": "tap is dripping", "order_id": "U-101"}


class IntegratedRig:
    """Same surface as ``LocalRig`` (store / snapshot / compose / runtime / request / execute / run),
    plus the HTTP and executor path used by the G2 scenarios."""

    stack = "integrated"

    def __init__(self, pool, classifier_factory=None):
        self.pool = pool
        self.configs = PgTenantConfigRepository(pool)
        self.runs = PgRunStore(pool)
        self.provider = make_provider()
        self._classifier_factory = classifier_factory
        self.factories = self._factories()
        self.composer = DefaultTenantComposer(self.configs, self.factories, self.provider)
        self._lock = threading.RLock()
        # what the composer is expected to refuse when a factory rejects its settings (fail closed)
        self.refusal_types = (CompositionRejected,)
        for tenant in PROFILES:
            self._ensure_base(tenant)

    def _factories(self, wrap=None):
        real = {
            SUPPORT: SupportOpsCapabilityFactory(self._classifier_factory),
            MAINTENANCE: PropertyMaintenanceCapabilityFactory(),
        }
        return real if wrap is None else {k: _SpyFactory(v, wrap) for k, v in real.items()}

    # ---- configuration ---------------------------------------------------------------
    def _next_version(self, tenant: str) -> int:
        # direct SQL: the rig's bookkeeping must not depend on the (possibly defective) lookup under test
        with self.pool.connection() as c:
            row = c.execute("SELECT coalesce(max(version), 0) AS v FROM tenant_configs WHERE tenant_id=%s",
                            (tenant,)).fetchone()
        return row["v"] + 1

    def _publish(self, tenant: str, **kw) -> TenantConfig:
        cfg = base_config(tenant, self._next_version(tenant), **kw)
        self.configs.publish(cfg)
        return cfg

    def _ensure_base(self, tenant: str) -> None:
        with self._lock:
            active = self.configs.get_active(tenant)
            if active is None or active.config_hash != base_config(tenant, active.version).config_hash:
                self._publish(tenant)

    def fresh(self) -> "IntegratedRig":
        """A rig with FRESH business stores over the same database (configurations are shared)."""

        return IntegratedRig(self.pool, self._classifier_factory)

    def publish_variant(self, tenant: str, **kw) -> TenantConfig:
        with self._lock:
            return self._publish(tenant, **kw)

    def restore_base(self, tenant: str) -> None:
        with self._lock:
            self._publish(tenant)

    # ---- HTTP + executor (real create_app / PgTicketRepository / PgRunStore / MinimalRunExecutor) ----
    @property
    def app(self):
        if getattr(self, "_app", None) is None:
            from test_alpha_beta_integration_pg import SETTINGS

            self.tickets = PgTicketRepository(self.pool)
            self._app = create_app(
                SETTINGS, credentials=PostgresCredentialRepository(self.pool, touch_min_interval_seconds=0),
                v1_routers=[create_tickets_router(self.tickets)])
            self._creds: dict = {}
        return self._app

    def headers(self, tenant: str, scopes=("tickets:write", "tickets:read")) -> dict:
        from test_alpha_beta_integration_pg import bearer, issue

        _ = self.app
        key = (tenant, tuple(scopes))
        if key not in self._creds:
            self._creds[key] = bearer(issue(self.pool, tenant=tenant, scopes=scopes)[0])
        return self._creds[key]

    def http(self, method: str, path: str, headers: dict, body=None):
        from test_tickets_post_pg import _run

        content = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        h = dict(headers)
        if body is not None:
            h["Content-Type"] = "application/json"
        return asyncio.run(_run(self.app, [(method, path, h, content)]))[0]

    def post(self, tenant_or_headers, body: dict, *, key: str | None = None, extra_headers: dict | None = None):
        h = self.headers(tenant_or_headers) if isinstance(tenant_or_headers, str) else tenant_or_headers
        # globally unique by default: a reused key is (correctly) answered as an idempotent replay
        h = {**h, **(extra_headers or {}), "Idempotency-Key": key or f"sec004-{uuid.uuid4().hex}"}
        return self.http("POST", "/v1/tickets", h, body)

    def get(self, tenant_or_headers, ticket_id: str):
        h = self.headers(tenant_or_headers) if isinstance(tenant_or_headers, str) else tenant_or_headers
        return self.http("GET", f"/v1/tickets/{ticket_id}", h)

    def submit(self, tenant: str, body: dict, *, profile: str | None = None, tag: str | None = None):
        """Create a ticket through the real HTTP path; returns ``(ticket_id)`` (2xx asserted)."""

        payload = dict(body, **({"profile": profile} if profile else {}))
        if tag:
            payload["message"] = f"{payload['message']} TAG:{tag}"
        r = self.post(tenant, payload)
        assert r.status_code in (200, 201, 202), r.text
        return r.json()["ticket_id"]

    def executor(self, client, *, composer=None, owner: str = "w-sec004"):
        return MinimalRunExecutor(self.runs, composer or self.recorder, client, lease_owner=owner)

    @property
    def recorder(self) -> RecordingComposer:
        if getattr(self, "_recorder", None) is None:
            self._recorder = RecordingComposer(self.composer)
        return self._recorder

    def drain(self, client, *, composer=None) -> int:
        # G3: the OPERATIONAL mechanism (E2P03-06 RunWorker, drain mode) around the same executor.
        result = RunWorker(self.executor(client, composer=composer)).drain()
        assert result.reason == "idle", result       # a storage error would silently skip runs
        return result.executed

    def row(self, ticket_id: str):
        with self.pool.connection() as c:
            return c.execute("SELECT r.* FROM runs r WHERE r.ticket_id=%s", (ticket_id,)).fetchone()

    def count(self, table: str, tenant: str | None = None) -> int:
        assert table in ("tickets", "runs", "tenants")
        with self.pool.connection() as c:
            if tenant is None:
                return c.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            return c.execute(f"SELECT count(*) AS n FROM {table} WHERE tenant_id=%s", (tenant,)).fetchone()["n"]

    def tamper_config(self, sql: str, params: tuple):
        """Rewrite a stored configuration the way a privileged DB writer could (immutability trigger
        dropped first) - an attack on persisted state, not a feature."""

        with self.pool.connection() as c:
            c.execute("ALTER TABLE tenant_configs DISABLE TRIGGER tenant_configs_no_update_delete")
            try:
                c.execute(sql, params)
            finally:
                c.execute("ALTER TABLE tenant_configs ENABLE TRIGGER tenant_configs_no_update_delete")

    def all_snapshots(self) -> dict:
        return {(t, c): self.snapshot(t, c) for t in (TENANT_A, TENANT_B, TENANT_C) for c in (SUPPORT, MAINTENANCE)}

    # ---- stores ------------------------------------------------------------------------
    def store(self, tenant_id: str, capability: str):
        return self.provider.scope_for(tenant_id).store(capability)

    def snapshot(self, tenant_id: str, capability: str) -> str:
        return json.dumps(self.store(tenant_id, capability).snapshot(), sort_keys=True, default=str)

    # ---- composition (REAL composer; configuration read from PostgreSQL on every compose) --------
    def compose(self, tenant_id: str, profile: str, *, allowed_tools: frozenset[str] | None = None,
                settings: Mapping[str, object] | None = None,
                wrap: Callable[[Capability], Capability] | None = None) -> IntegratedComposition:
        variant = allowed_tools is not None or bool(settings)
        composer = self.composer if wrap is None else DefaultTenantComposer(
            self.configs, self._factories(wrap), self.provider)
        if not variant:
            return IntegratedComposition(tenant_id, profile, composer.compose(tenant_id, profile), composer)
        cap = PROFILES[tenant_id][profile]
        with self._lock:  # a temporary configuration version, restored to the standing one afterwards
            self._publish(
                tenant_id,
                allowed=None if allowed_tools is None else {profile: frozenset(allowed_tools)},
                settings={cap: dict(settings)} if settings else None,
            )
            try:
                return IntegratedComposition(tenant_id, profile, composer.compose(tenant_id, profile), composer)
            finally:
                self._publish(tenant_id)

    def runtime(self, comp: IntegratedComposition, calls: Sequence = ()):
        return comp.composer.new_runtime(comp.composition, FakeClient(list(calls)))

    def request(self, comp: IntegratedComposition, ticket: Ticket, *, trusted_tenant: str | None = None) -> RunRequest:
        ti = TicketInput(ticket.ticket_id, ticket.customer_id, ticket.message, ticket.order_id)
        if trusted_tenant is None:
            return comp.composer.prepare_run(comp.composition, ti)
        prepared = comp.factory.prepare(ti)  # attack: a request whose trusted tenant is not the composition's
        return RunRequest(subject_id=prepared.subject_id, message=prepared.message,
                          trusted=build_trusted_context(trusted_tenant, prepared.trusted_ids),
                          payload=prepared.payload)

    def execute(self, comp: IntegratedComposition, name: str, arguments: Mapping[str, object],
                trusted: Mapping[str, str | None]):
        from hermes_core.executor import build_tool_call, execute_tool_call

        resolved = comp.resolved
        call = build_tool_call(resolved.tools, call_id="x1", name=name, arguments=dict(arguments))
        return execute_tool_call(call, resolved.tools, resolved.context, resolved.policy, trusted=dict(trusted))

    def run(self, tenant_id: str, profile: str, ticket: Ticket, calls: Sequence = (), **compose_kw):
        comp = self.compose(tenant_id, profile, **compose_kw)
        runtime = self.runtime(comp, calls)
        try:
            answer = runtime.run(self.request(comp, ticket))
        except Exception as exc:  # noqa: BLE001 - a FAILED run is an observable outcome
            answer, runtime.rig_exception = None, exc
        return runtime, answer


__all__ += ["all_tools", "spy_on", "dataclasses"]
