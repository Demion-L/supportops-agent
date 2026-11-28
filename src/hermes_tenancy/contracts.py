"""Tenancy contracts v1 (``hermes-tenancy-contracts-v1``): interfaces only.

Who implements what
-------------------
* ``TenantConfigRepository`` ........ Claude 2 (PostgreSQL, ``hermes_service``)
* ``RunStore`` ...................... Claude 2 (PostgreSQL claim/fencing, ``hermes_service``)
* ``RunExecutor`` ................... Claude 2 (``hermes_service``), against ``TenantComposer``
* ``CapabilityFactory`` ............. Claude 3 (SupportOps / Property Maintenance), structurally
* ``TenantDataProvider`` store factories ... Claude 3 (seed data), generic provider is in ``data.py``
* ``TenantComposer`` ................ Claude 1 (``hermes_tenancy``)

Object lifecycle (normative; the cache must never share tenant-specific mutable state)
--------------------------------------------------------------------------------------
L1 Business stores: process-lifetime, one per (tenant, capability), thread-safe, owned by the
   ``TenantDataProvider`` (see ``data.py``).
L2 ``Capability`` / ``ResolvedProfile``: built per (tenant_id, config_version, config_hash,
   profile) and cached under exactly that key. ``CapabilityFactory.build`` must create fresh
   pre-steps, composers, tool wrappers and classifiers on EVERY call: no module-level or
   factory-level instances holding state, no memoisation across tenants. What a built capability
   may reference: immutable data and its own tenant's store. Cache entries are never shared between
   tenants (the tenant is part of the key AND of the cached object).
L3 ``AgentRuntime``: one new instance per run; never cached or pooled (it owns per-run state).
L4 LLM client: injected per run by the caller; must carry no tenant state in Phase 03.
L5 Revocation: the repository's active config is read on EVERY ``compose``; the cache is only a
   memo of pure construction. A disabled tenant/profile is therefore refused immediately.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from hermes_core.contracts import Capability, RunRequest
from hermes_core.registry import ResolvedProfile
from hermes_core.runtime import AgentRuntime
from hermes_tenancy.config import TenantConfig
from hermes_tenancy.data import TenantDataScope

__all__ = [
    "CapabilityFactory",
    "Composition",
    "RunClaim",
    "RunExecutor",
    "RunInput",
    "RunStore",
    "TenantComposer",
    "TenantConfigRepository",
    "TicketInput",
]


@dataclass(frozen=True)
class TicketInput:
    """What the service knows about a ticket (all tenant-asserted business data, not identity).

    Capability-specific interpretation is the factory's ``prepare`` concern. Known limitation L-1:
    the Property Maintenance factory reads ``customer_id`` as the resident and ``order_id`` as the
    unit reference (the v1 API has no generic attribute field); a missing reference fails closed
    inside the capability (degraded answer), never by guessing.
    """

    ticket_id: str
    customer_id: str
    message: str
    order_id: str | None = None


@dataclass(frozen=True)
class RunInput:
    """Capability's reading of a ticket. ``trusted_ids`` must not contain ``tenant_id``."""

    subject_id: str
    message: str
    trusted_ids: Mapping[str, str]
    payload: object | None = None


@runtime_checkable
class CapabilityFactory(Protocol):
    capability_id: str
    trusted_keys: frozenset[str]  # domain keys only; the composer adds the reserved tenant key

    def build(self, settings: Mapping[str, object], scope: TenantDataScope) -> Capability:
        """Fresh ``Capability`` bound to ``scope``'s stores (L2). Invalid settings ->
        ``CapabilityConfigurationError``. Must not read module-level mutable business state."""
        ...

    def prepare(self, ticket: TicketInput) -> RunInput:
        """Pure mapping from a ticket to domain run input. No I/O, no identity invention."""
        ...


class TenantConfigRepository(Protocol):
    """Append-only, versioned, tenant-scoped. Every method takes the tenant explicitly and can
    only ever return that tenant's rows. Unknown tenant/version -> ``None`` (not an exception)."""

    def get_active(self, tenant_id: str) -> TenantConfig | None: ...

    def get_version(self, tenant_id: str, version: int) -> TenantConfig | None: ...

    def publish(self, config: TenantConfig, *, activate: bool = True) -> None:
        """Insert a new immutable version (``(tenant_id, version)`` unique; same content
        re-publish is a no-op, different content for an existing version is an error) and
        optionally make it active. Provisioning/admin API is out of scope (Phase 10): this exists
        for seeding and tests."""
        ...


@dataclass(frozen=True)
class Composition:
    """Result of composing one tenant profile. Immutable; safe to hold for one run."""

    tenant_id: str
    profile_name: str
    config_version: int
    config_hash: str
    resolved: ResolvedProfile
    factory: CapabilityFactory


class TenantComposer(Protocol):
    def compose(self, tenant_id: str, requested_profile: str | None) -> Composition:
        """Read the tenant's active config (L5), select the profile, build/lookup the resolved
        profile. Raises ``CompositionRejected`` with a code from ``EXECUTION_FAILURE_CODES``;
        never returns a half-built result and never falls back to another profile/tenant."""
        ...

    def prepare_run(self, composition: Composition, ticket: TicketInput) -> RunRequest:
        """Build the ``RunRequest``; the only place that sets the tenant trusted key."""
        ...

    def new_runtime(self, composition: Composition, client: object) -> AgentRuntime:
        """A fresh tenant-bound runtime (L3): refuses (``TenantMismatch``), before any mutation,
        a request whose trusted tenant differs from the composition's."""
        ...


@dataclass(frozen=True)
class RunClaim:
    """A claimed run. ``(run_id, attempt, lease_owner)`` is the fencing token: every state
    change is conditional on it and returns ``False`` when it no longer matches."""

    run_id: str
    tenant_id: str  # from the runs row (written by the authenticated path; immutable trigger)
    attempt: int
    lease_owner: str
    ticket: TicketInput
    execution_profile: str | None  # effective profile frozen at ticket creation; None: legacy


class RunStore(Protocol):
    def claim_next(self, *, lease_owner: str, lease_seconds: int) -> RunClaim | None:
        """accepted -> running, ``attempt`` = 1 (``max_attempts`` = 1: no retry). ``None``: nothing
        to do. A ``running`` run is NEVER re-claimed (no reclaim in Phase 03, D6)."""
        ...

    def record_config_version(self, claim: RunClaim, config_version: int) -> bool: ...

    def complete(self, claim: RunClaim, answer: str) -> bool:
        """running -> completed, only with a non-empty answer, only if the fence matches."""
        ...

    def fail(self, claim: RunClaim, failure_code: str) -> bool:
        """running -> failed, ``failure_code`` in ``EXECUTION_FAILURE_CODES``, fence-checked."""
        ...


class RunExecutor(Protocol):
    def execute_next(self) -> bool:
        """Claim and execute at most one run. Returns whether a run was claimed.

        Normative sequence (no false success):
        1. ``claim_next``; 2. ``compose`` (on ``CompositionRejected`` -> ``fail(code)``);
        3. ``record_config_version``; 4. ``prepare_run`` + ``new_runtime(...).run`` ;
        5. ``complete`` ONLY if the run returned normally AND ``runtime.last_run.status`` is
        COMPLETED AND the answer is a non-empty string; every other outcome -> ``fail`` with a
        closed code (exceptions never leak text). If a fence check returns ``False`` nothing else
        is written. A run left ``running`` by a crash stays ``running`` (known limitation)."""
        ...
