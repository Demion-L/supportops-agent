from pydantic import SecretStr

from hermes_service.db.pool import DatabaseSettings


def make_settings(dsn: str, **overrides) -> DatabaseSettings:
    return DatabaseSettings(dsn=SecretStr(dsn), **overrides)


def ensure_tenant(conn, tenant_id: str) -> None:
    """Register a tenant row (migration 0002 FK target) for tests that INSERT directly."""
    conn.execute("INSERT INTO tenants (tenant_id) VALUES (%s) ON CONFLICT (tenant_id) DO NOTHING", (tenant_id,))
