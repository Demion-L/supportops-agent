"""``DefaultTenantComposer`` and ``TenantBoundRuntime`` (E2P03-02 / E2P03-04).

The composer is the only code that turns a tenant's stored configuration into an executable
``ResolvedProfile`` and the only caller of ``build_trusted_context`` (the single place the reserved
``tenant_id`` trusted key is set). Everything fails closed with a code from
``EXECUTION_FAILURE_CODES``; messages never echo configuration, identifiers or exception text.

Object lifecycle follows ``contracts`` L1-L5: the active configuration is read on every ``compose``
(L5); the cache only memoises pure construction under ``(tenant_id, version, config_hash, profile)``
(L2) and never serves one tenant's object for another; a runtime is created per run (L3).
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from hermes_core.contracts import AgentProfile, Capability, RunRequest
from hermes_core.registry import CapabilityRegistry, RegistryError
from hermes_core.runtime import AgentRuntime
from hermes_tenancy.config import TENANT_ID_PATTERN, TenantStatus, select_profile
from hermes_tenancy.contracts import (
    CapabilityFactory,
    Composition,
    TenantConfigRepository,
    TicketInput,
)
from hermes_tenancy.data import TenantDataProvider
from hermes_tenancy.errors import (
    COMPOSITION_ERROR,
    PROFILE_UNAVAILABLE,
    TENANT_CONFIG_MISSING,
    TENANT_DISABLED,
    TENANT_MISMATCH,
    CompositionRejected,
    ProfileRejected,
    TenantMismatch,
)
from hermes_tenancy.trusted import TENANT_KEY, build_trusted_context, tenant_of

__all__ = ["DefaultTenantComposer", "TenantBoundRuntime"]

_CacheKey = tuple[str, int, str, str]


class TenantBoundRuntime(AgentRuntime):
    """``AgentRuntime`` bound to the tenant its profile was composed for.

    ``run`` refuses (``TenantMismatch``) before any mutation - before the run lock, the trace or
    the model - when the request's trusted ``tenant_id`` is missing or differs. The profile of a
    tenant-bound runtime cannot be replaced (``reconfigure`` is refused): a new run gets a new
    runtime from the composer.
    """

    def __init__(self, client: Any, profile, tenant_id: str):
        super().__init__(client, profile)
        self._tenant_id = tenant_id

    @property
    def tenant_id(self) -> str:
        return self._tenant_id

    def run(self, request: RunRequest) -> str:
        if tenant_of(request.trusted) != self._tenant_id:
            raise TenantMismatch()
        return super().run(request)

    def reconfigure(self, profile) -> None:
        raise TenantMismatch()


class DefaultTenantComposer:
    def __init__(
        self,
        repository: TenantConfigRepository,
        factories: Mapping[str, CapabilityFactory],
        data: TenantDataProvider,
    ):
        checked: dict[str, CapabilityFactory] = {}
        for cap_id, factory in dict(factories).items():
            if getattr(factory, "capability_id", None) != cap_id:
                raise ValueError("factory catalogue key does not match capability_id")
            if TENANT_KEY in factory.trusted_keys:
                raise ValueError("a capability cannot declare the reserved tenant key")
            checked[cap_id] = factory
        self._repository = repository
        self._factories = checked  # the catalogue is code; configuration only selects from it
        self._data = data
        self._cache: dict[_CacheKey, Composition] = {}
        self._lock = threading.Lock()

    # -- compose ---------------------------------------------------------------------------------
    def compose(self, tenant_id: str, requested_profile: str | None) -> Composition:
        if type(tenant_id) is not str or not TENANT_ID_PATTERN.fullmatch(tenant_id):
            raise CompositionRejected(COMPOSITION_ERROR)
        try:
            config = self._repository.get_active(tenant_id)  # L5: every compose
        except Exception:
            raise CompositionRejected(COMPOSITION_ERROR) from None
        if config is None:
            raise CompositionRejected(TENANT_CONFIG_MISSING)
        if config.tenant_id != tenant_id:  # a repository must never answer for another tenant
            raise CompositionRejected(TENANT_MISMATCH)
        if config.status is not TenantStatus.ACTIVE:
            raise CompositionRejected(TENANT_DISABLED)
        try:
            profile_cfg = select_profile(config, requested_profile)
        except ProfileRejected:
            raise CompositionRejected(PROFILE_UNAVAILABLE) from None

        key: _CacheKey = (tenant_id, config.version, config.config_hash, profile_cfg.name)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            composition = self._build(config, profile_cfg, key)
            # Older versions of the same (tenant, profile) are superseded: drop them.
            for old in [k for k in self._cache if k[0] == key[0] and k[3] == key[3]]:
                del self._cache[old]
            self._cache[key] = composition
            return composition

    def _build(self, config, profile_cfg, key: _CacheKey) -> Composition:
        cap_id = profile_cfg.capabilities[0]  # D1: exactly one capability per profile
        factory = self._factories.get(cap_id)
        if factory is None:
            raise CompositionRejected(COMPOSITION_ERROR)
        try:
            scope = self._data.scope_for(config.tenant_id)
            if scope.tenant_id != config.tenant_id:
                raise CompositionRejected(TENANT_MISMATCH)
            settings = config.capability_settings.get(cap_id, {})
            capability = factory.build(settings, scope)
            if not isinstance(capability, Capability) or capability.id != cap_id:
                raise CompositionRejected(COMPOSITION_ERROR)
            profile = AgentProfile(
                agent_id=f"{cap_id}.{profile_cfg.name}",  # carries no tenant identity
                capabilities=(cap_id,),
                allowed_tools=profile_cfg.allowed_tools,
                model=profile_cfg.model,
                max_steps=profile_cfg.max_steps,
                trusted_keys=frozenset(factory.trusted_keys) | {TENANT_KEY},
            )
            resolved = CapabilityRegistry([capability]).resolve(profile)
        except CompositionRejected:
            raise
        except RegistryError:
            raise CompositionRejected(COMPOSITION_ERROR) from None
        except Exception:  # factory/scope failures: fixed code, never the exception text
            raise CompositionRejected(COMPOSITION_ERROR) from None
        return Composition(
            tenant_id=config.tenant_id,
            profile_name=profile_cfg.name,
            config_version=config.version,
            config_hash=key[2],
            resolved=resolved,
            factory=factory,
        )

    # -- run preparation ---------------------------------------------------------------------------
    def prepare_run(self, composition: Composition, ticket: TicketInput) -> RunRequest:
        """The only place the tenant trusted key is set: from the composition, never the ticket."""

        try:
            run_input = composition.factory.prepare(ticket)
            if not set(run_input.trusted_ids) <= composition.factory.trusted_keys:
                raise CompositionRejected(COMPOSITION_ERROR)
            trusted = build_trusted_context(composition.tenant_id, run_input.trusted_ids)
            return RunRequest(
                subject_id=run_input.subject_id,
                message=run_input.message,
                trusted=trusted,
                payload=run_input.payload,
            )
        except CompositionRejected:
            raise
        except Exception:
            raise CompositionRejected(COMPOSITION_ERROR) from None

    def new_runtime(self, composition: Composition, client: object) -> AgentRuntime:
        """Fresh tenant-bound runtime (L3); never pooled or cached."""

        return TenantBoundRuntime(client, composition.resolved, composition.tenant_id)
