"""Tenant business-data scopes (D4): tenant-scoped in-memory stores, no durable persistence.

Lifecycle (normative, see ADR-001 §4):
* A store is created at most once per ``(tenant_id, capability_id)`` and lives for the process:
  business state must persist across the runs of ONE tenant.
* A store is reachable only through that tenant's ``TenantDataScope``; there is no API that returns
  another tenant's store, and no module-level registry of stores outside the provider.
* A store must be thread-safe (own lock) and must expose ``tenant_id`` equal to its scope's.
* Experimental data: nothing here survives a restart (explicitly NOT durable).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Protocol

from hermes_tenancy.errors import TenantDataUnavailable

__all__ = ["InMemoryTenantDataProvider", "TenantDataProvider", "TenantDataScope"]


class TenantDataScope(Protocol):
    tenant_id: str

    def store(self, capability_id: str) -> object:
        """The tenant's store for ``capability_id`` (same object on every call)."""
        ...


class TenantDataProvider(Protocol):
    def scope_for(self, tenant_id: str) -> TenantDataScope:
        """Raise ``TenantDataUnavailable`` when the tenant has no data scope (fail-closed)."""
        ...


class _Scope:
    def __init__(self, tenant_id: str, factories: Mapping[str, Callable[[str], object]]):
        self.tenant_id = tenant_id
        self._factories = factories
        self._stores: dict[str, object] = {}
        self._lock = threading.Lock()

    def store(self, capability_id: str) -> object:
        with self._lock:
            store = self._stores.get(capability_id)
            if store is None:
                factory = self._factories.get(capability_id)
                if factory is None:
                    raise TenantDataUnavailable("no data store for capability")
                store = factory(self.tenant_id)  # one fresh, seeded store for THIS tenant
                if getattr(store, "tenant_id", self.tenant_id) != self.tenant_id:
                    raise TenantDataUnavailable("store bound to another tenant")
                self._stores[capability_id] = store
            return store


class InMemoryTenantDataProvider:
    """Creates each ``(tenant, capability)`` store lazily, exactly once, from a per-capability
    factory ``tenant_id -> store`` (the capability owner supplies seed data)."""

    def __init__(
        self,
        store_factories: Mapping[str, Callable[[str], object]],
        known_tenants: frozenset[str] | None = None,
    ):
        self._factories = dict(store_factories)
        self._known = known_tenants  # None: any validated tenant id; else allowlist
        self._scopes: dict[str, _Scope] = {}
        self._lock = threading.Lock()

    def scope_for(self, tenant_id: str) -> TenantDataScope:
        if self._known is not None and tenant_id not in self._known:
            raise TenantDataUnavailable("unknown tenant data scope")
        with self._lock:
            scope = self._scopes.get(tenant_id)
            if scope is None:
                scope = self._scopes[tenant_id] = _Scope(tenant_id, self._factories)
            return scope
