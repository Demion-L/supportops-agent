"""PostgreSQL ``TenantConfigRepository`` (contract: ``hermes_tenancy.contracts``).

Append-only and versioned: ``publish`` inserts an immutable ``(tenant_id, version)`` row (the
database refuses UPDATE/DELETE, see migration 0002) and may move the tenant's *active pointer*
forward. The pointer never moves backwards (also enforced by a trigger); reverting a bad
configuration means publishing a new, higher version.

Integrity on READ is strict and fail-closed: the stored document goes through
``TenantConfig.from_dict`` (unknown/missing keys rejected), and the tenant, the version and the
``config_hash`` of the decoded object must equal the row's. A row that fails any of these raises
``TenantConfigCorrupt`` -- it is never replaced by a default and never half-used. The hash is a
corruption/tamper *detector* for this application's reads, not a barrier against a writer that
can also rewrite ``config_hash`` (nothing in Phase 03 prevents the single DB role from doing so).

Every statement carries the tenant predicate; the tenant is always an explicit argument.
SQL text is constant, every value is a bound parameter.
"""

from __future__ import annotations

import hmac
from typing import Final

import psycopg
from psycopg.types.json import Jsonb

from hermes_service.db.errors import ConfigVersionConflict, StorageFailure, TenantConfigCorrupt
from hermes_service.db.pool import DatabasePool
from hermes_service.repositories import _inputs
from hermes_tenancy.config import TenantConfig

_ENSURE_REGISTRY_ROW: Final = "INSERT INTO tenants (tenant_id) VALUES (%s) ON CONFLICT (tenant_id) DO NOTHING"
_SELECT_ACTIVE: Final = (
    "SELECT c.version, c.config, c.config_hash "
    "FROM tenants t JOIN tenant_configs c "
    "ON c.tenant_id = t.tenant_id AND c.version = t.active_config_version "
    "WHERE t.tenant_id = %s"
)
_SELECT_VERSION: Final = (
    "SELECT version, config, config_hash FROM tenant_configs WHERE tenant_id = %s AND version = %s"
)
_INSERT_CONFIG: Final = (
    "INSERT INTO tenant_configs (tenant_id, version, config, config_hash) VALUES (%s, %s, %s, %s) "
    "ON CONFLICT (tenant_id, version) DO NOTHING RETURNING config"
)
_ACTIVATE: Final = (
    "UPDATE tenants SET active_config_version = %s "
    "WHERE tenant_id = %s AND (active_config_version IS NULL OR active_config_version <= %s)"
)


def decode_config(tenant_id: str, row: dict[str, object]) -> TenantConfig:
    """Strictly decode one stored row; ``TenantConfigCorrupt`` on any inconsistency."""
    ok = False
    config: TenantConfig | None = None
    try:
        config = TenantConfig.from_dict(row["config"])
        stored_hash = row["config_hash"]
        ok = (
            config.tenant_id == tenant_id
            and config.version == row["version"]
            and isinstance(stored_hash, str)
            and hmac.compare_digest(config.config_hash.encode(), stored_hash.encode())
        )
    except Exception:  # noqa: BLE001 - any decoding failure is "corrupt", never a detail
        ok = False
    if not ok or config is None:  # raised outside the handler: no chained exception text
        raise TenantConfigCorrupt()
    return config


def read_active_config(conn: psycopg.Connection, tenant_id: str) -> TenantConfig | None:
    """The tenant's active configuration on an open connection (shared with the ticket path so
    the profile check and the insert can happen in ONE transaction). ``None``: none active."""
    row = conn.execute(_SELECT_ACTIVE, (tenant_id,)).fetchone()
    return None if row is None else decode_config(tenant_id, row)


class PgTenantConfigRepository:
    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool

    def get_active(self, tenant_id: str) -> TenantConfig | None:
        tenant = _inputs.validate_tenant_id(tenant_id)
        failed = False
        config = None
        try:
            with self._pool.connection() as conn:
                config = read_active_config(conn, tenant)
        except psycopg.Error:
            failed = True
        if failed:
            raise StorageFailure()
        return config

    def get_version(self, tenant_id: str, version: int) -> TenantConfig | None:
        tenant = _inputs.validate_tenant_id(tenant_id)
        if type(version) is not int or not 1 <= version <= 2**31 - 1:
            return None  # cannot exist
        failed = False
        row = None
        try:
            with self._pool.connection() as conn:
                row = conn.execute(_SELECT_VERSION, (tenant, version)).fetchone()
        except psycopg.Error:
            failed = True
        if failed:
            raise StorageFailure()
        return None if row is None else decode_config(tenant, row)

    def publish(self, config: TenantConfig, *, activate: bool = True) -> None:
        """Insert an immutable version; optionally activate it (never backwards).

        Re-publishing identical content is a no-op; different content for an existing version, or
        an activation behind the current active version, raises ``ConfigVersionConflict`` and
        changes nothing (one transaction). Seeding/tests only: provisioning API is Phase 10."""
        if not isinstance(config, TenantConfig):
            raise _inputs.InvalidRepositoryInput("config")
        tenant, version = config.tenant_id, config.version
        failed = False
        try:
            with self._pool.connection() as conn:
                with conn.transaction():
                    conn.execute(_ENSURE_REGISTRY_ROW, (tenant,))
                    inserted = conn.execute(
                        _INSERT_CONFIG, (tenant, version, Jsonb(config.to_dict()), config.config_hash)
                    ).fetchone()
                    if inserted is not None:
                        # jsonb normalises numbers: refuse (loudly, now) a document that would not
                        # read back with the same hash, instead of failing at run time.
                        decode_config(
                            tenant,
                            {"config": inserted["config"], "version": version,
                             "config_hash": config.config_hash},
                        )
                    else:
                        existing = conn.execute(_SELECT_VERSION, (tenant, version)).fetchone()
                        if existing is None:
                            raise StorageFailure()
                        stored = decode_config(tenant, existing)
                        if stored.config_hash != config.config_hash:
                            raise ConfigVersionConflict()
                    if activate:
                        done = conn.execute(_ACTIVATE, (version, tenant, version))
                        if done.rowcount != 1:
                            raise ConfigVersionConflict()
        except psycopg.Error:
            failed = True
        if failed:
            raise StorageFailure()
