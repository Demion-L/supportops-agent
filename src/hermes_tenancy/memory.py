"""In-memory ``TenantConfigRepository``: the fake port for tests and the HX-1-MT stand.

Same semantics as the contract (append-only versions, explicit tenant on every call, unknown ->
``None``); the PostgreSQL implementation is owned by Claude 2. Not durable.
"""

from __future__ import annotations

import threading

from hermes_tenancy.config import TENANT_ID_PATTERN, TenantConfig
from hermes_tenancy.errors import TenantConfigInvalid

__all__ = ["InMemoryTenantConfigRepository"]


class InMemoryTenantConfigRepository:
    def __init__(self) -> None:
        self._versions: dict[tuple[str, int], TenantConfig] = {}
        self._active: dict[str, int] = {}
        self._lock = threading.Lock()

    def get_active(self, tenant_id: str) -> TenantConfig | None:
        with self._lock:
            version = self._active.get(tenant_id)
            return None if version is None else self._versions[(tenant_id, version)]

    def get_version(self, tenant_id: str, version: int) -> TenantConfig | None:
        with self._lock:
            return self._versions.get((tenant_id, version))

    def publish(self, config: TenantConfig, *, activate: bool = True) -> None:
        if not isinstance(config, TenantConfig) or not TENANT_ID_PATTERN.fullmatch(config.tenant_id):
            raise TenantConfigInvalid("invalid tenant configuration")
        key = (config.tenant_id, config.version)
        with self._lock:
            existing = self._versions.get(key)
            if existing is not None and existing.config_hash != config.config_hash:
                raise TenantConfigInvalid("version already published with different content")
            self._versions[key] = existing or config
            if activate:
                self._active[config.tenant_id] = config.version
