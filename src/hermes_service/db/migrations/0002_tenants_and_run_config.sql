-- 0002_tenants_and_run_config: tenant registry, versioned tenant configuration, run pinning.
-- Source of truth: docs/hermes/phase03/ADR-001-tenancy-contracts.md (D3, D9) and
-- docs/hermes/phase03/WP-CLAUDE-2-service.md. Migration 0001 is historical and unchanged.
-- Runs inside one transaction (see migrate.py): no CREATE INDEX CONCURRENTLY.
--
-- Guarantees enforced HERE, by the database, whatever application code does (as long as the
-- connecting role does not own the tables or disable triggers; Phase 03 uses ONE role, RLS is out
-- of scope, D5):
--   * every tenant_id in api_credentials / tickets / runs / tenant_configs names a registered tenant;
--   * no implicit cascade anywhere (ON DELETE/UPDATE RESTRICT);
--   * tenant_configs rows are immutable and undeletable; a stored document belongs to its key
--     (tenant_id and version inside the document equal the row's);
--   * a tenant's active configuration pointer can only name that tenant's own version and never
--     moves backwards or back to NULL;
--   * a run can be pinned only to a configuration version of ITS OWN tenant (composite FK),
--     the pin is write-once and the effective execution profile is immutable.
-- NOT guaranteed here: config_hash correctness (verified by the repository on read), row-level
-- isolation between tenants (no RLS), TRUNCATE / superuser / table-owner bypass.

CREATE TABLE tenants (
    tenant_id             text PRIMARY KEY CHECK (tenant_id ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    active_config_version int  CHECK (active_config_version >= 1),
    created_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tenant_configs (
    tenant_id   text  NOT NULL REFERENCES tenants (tenant_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    version     int   NOT NULL CHECK (version >= 1),
    config      jsonb NOT NULL,
    config_hash text  NOT NULL CHECK (config_hash ~ '^[0-9a-f]{64}$'),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, version),
    CHECK (jsonb_typeof(config) = 'object'),
    CHECK (config ->> 'tenant_id' = tenant_id),
    CHECK (config ->> 'version' = version::text)
);

ALTER TABLE tenants
    ADD CONSTRAINT tenants_active_config_fk
    FOREIGN KEY (tenant_id, active_config_version)
    REFERENCES tenant_configs (tenant_id, version) ON DELETE RESTRICT ON UPDATE RESTRICT;

-- Backfill: every tenant already present in 0001 data becomes a registered tenant (no
-- configuration: such a tenant fails closed with tenant_config_missing until one is published).
INSERT INTO tenants (tenant_id)
SELECT tenant_id FROM api_credentials
UNION SELECT tenant_id FROM tickets
UNION SELECT tenant_id FROM runs
ON CONFLICT (tenant_id) DO NOTHING;

ALTER TABLE api_credentials
    ADD CONSTRAINT api_credentials_tenant_fk
    FOREIGN KEY (tenant_id) REFERENCES tenants (tenant_id) ON DELETE RESTRICT ON UPDATE RESTRICT;
ALTER TABLE tickets
    ADD CONSTRAINT tickets_tenant_fk
    FOREIGN KEY (tenant_id) REFERENCES tenants (tenant_id) ON DELETE RESTRICT ON UPDATE RESTRICT;
ALTER TABLE runs
    ADD CONSTRAINT runs_tenant_fk
    FOREIGN KEY (tenant_id) REFERENCES tenants (tenant_id) ON DELETE RESTRICT ON UPDATE RESTRICT;

-- Run pinning. NULL execution_profile = run created before profiles existed (legacy) or for a
-- tenant without configuration; NULL config_version = configuration not yet recorded.
ALTER TABLE runs
    ADD COLUMN execution_profile text CHECK (execution_profile ~ '^[a-z][a-z0-9_]{0,31}$'),
    ADD COLUMN config_version    int  CHECK (config_version >= 1),
    ADD CONSTRAINT runs_config_version_fk
        FOREIGN KEY (tenant_id, config_version)
        REFERENCES tenant_configs (tenant_id, version) ON DELETE RESTRICT ON UPDATE RESTRICT,
    ADD CONSTRAINT runs_pin_only_after_claim
        CHECK (config_version IS NULL OR status IN ('running', 'completed', 'failed'));

-- Fixed messages only; no row values are echoed.
CREATE FUNCTION tenant_configs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'tenant_configs rows are immutable' USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE TRIGGER tenant_configs_no_update_delete
    BEFORE UPDATE OR DELETE ON tenant_configs
    FOR EACH ROW EXECUTE FUNCTION tenant_configs_immutable();

CREATE FUNCTION tenants_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'tenants are not deletable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'tenant identity is immutable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.active_config_version IS NOT NULL
       AND (NEW.active_config_version IS NULL OR NEW.active_config_version < OLD.active_config_version) THEN
        RAISE EXCEPTION 'active configuration must not move backwards' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER tenants_guard
    BEFORE UPDATE OR DELETE ON tenants
    FOR EACH ROW EXECUTE FUNCTION tenants_guard();

-- Replaces the 0001 function (same trigger): keeps every 0001 rule and adds the pinning rules.
CREATE OR REPLACE FUNCTION runs_guard_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.run_id IS DISTINCT FROM OLD.run_id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.ticket_id IS DISTINCT FROM OLD.ticket_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'run binding is immutable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.status IN ('completed', 'failed') THEN
        RAISE EXCEPTION 'terminal run is immutable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.attempt < OLD.attempt THEN
        RAISE EXCEPTION 'attempt must not decrease' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.execution_profile IS DISTINCT FROM OLD.execution_profile THEN
        RAISE EXCEPTION 'execution profile is immutable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.config_version IS NOT NULL AND NEW.config_version IS DISTINCT FROM OLD.config_version THEN
        RAISE EXCEPTION 'config version is write-once' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.status = 'running' AND NEW.status = 'accepted' THEN
        RAISE EXCEPTION 'running run must not be released' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;
