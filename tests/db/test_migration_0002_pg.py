"""Migration 0002 on real PostgreSQL: upgrade integrity and database-enforced guarantees.

What these tests prove is limited to what the DATABASE refuses (constraints, FKs, triggers), for a
role that can still ALTER the tables (the single Phase 03 role is also the owner). They are not row
level security and do not claim tenant isolation between queries.
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import pytest
from pg_test_helpers import ensure_tenant
from psycopg import errors as pgerr

from hermes_service.db.migrate import DEFAULT_MIGRATIONS_DIR, current_version, migrate
from tests.c2_support import make_config

pytestmark = pytest.mark.postgres

H = b"\x01" * 32


def tid() -> str:
    return "tkt_" + uuid.uuid4().hex


def rid() -> str:
    return "run_" + uuid.uuid4().hex


def publish_row(c, cfg, *, activate=False):
    ensure_tenant(c, cfg.tenant_id)
    c.execute(
        "INSERT INTO tenant_configs (tenant_id, version, config, config_hash) VALUES (%s,%s,%s::jsonb,%s)",
        (cfg.tenant_id, cfg.version, json.dumps(cfg.to_dict()), cfg.config_hash),
    )
    if activate:
        c.execute("UPDATE tenants SET active_config_version=%s WHERE tenant_id=%s", (cfg.version, cfg.tenant_id))


def add_run(c, tenant, status="accepted", **cols):
    t, r = tid(), rid()
    ensure_tenant(c, tenant)
    c.execute(
        "INSERT INTO tickets (ticket_id, tenant_id, customer_id, message, idempotency_key, request_hash) "
        "VALUES (%s,%s,'c','m',%s,%s)", (t, tenant, uuid.uuid4().hex, H))
    names = ["run_id", "tenant_id", "ticket_id", *cols]
    c.execute(f"INSERT INTO runs ({', '.join(names)}) VALUES ({', '.join(['%s'] * len(names))})",
              (r, tenant, t, *cols.values()))
    return r


# ----------------------------------------------------------------- upgrade integrity


def test_upgrade_from_populated_0001_backfills_tenants_and_keeps_every_row(pool, tmp_path):
    only_0001 = tmp_path / "m1"
    only_0001.mkdir()
    shutil.copy(DEFAULT_MIGRATIONS_DIR / "0001_initial.sql", only_0001)
    assert migrate(pool, only_0001) == [1]
    ticket_ids = {}
    with pool.connection() as c:
        for n, tenant in enumerate(("tenant-a", "tenant-b", "only-creds", "only-tickets")):
            if tenant != "only-tickets":
                c.execute(
                    "INSERT INTO api_credentials (credential_id, tenant_id, key_prefix, key_hash, pepper_id, scopes) "
                    "VALUES (%s,%s,%s,%s,'p1',%s)",
                    (uuid.uuid4(), tenant, "abcdefgh" + "abcd"[n] * 4, H, ["tickets:read"]))
        for tenant in ("tenant-a", "tenant-b", "only-tickets"):
            t, r = tid(), rid()
            ticket_ids[tenant] = (t, r)
            c.execute("INSERT INTO tickets (ticket_id, tenant_id, customer_id, message, idempotency_key, request_hash) "
                      "VALUES (%s,%s,'c','m','k-0000001',%s)", (t, tenant, H))
            c.execute("INSERT INTO runs (run_id, tenant_id, ticket_id) VALUES (%s,%s,%s)", (r, tenant, t))
        before = c.execute("SELECT run_id, tenant_id, ticket_id, status, attempt, created_at FROM runs ORDER BY run_id").fetchall()
        before_t = c.execute("SELECT ticket_id, tenant_id, created_at FROM tickets ORDER BY ticket_id").fetchall()

    assert migrate(pool) == [2]
    assert current_version(pool) == 2
    with pool.connection() as c:
        tenants = {r["tenant_id"]: r for r in c.execute("SELECT * FROM tenants")}
        assert set(tenants) == {"tenant-a", "tenant-b", "only-creds", "only-tickets"}
        assert all(r["active_config_version"] is None for r in tenants.values())  # no invented config
        after = c.execute("SELECT run_id, tenant_id, ticket_id, status, attempt, created_at FROM runs ORDER BY run_id").fetchall()
        assert after == before
        assert c.execute("SELECT ticket_id, tenant_id, created_at FROM tickets ORDER BY ticket_id").fetchall() == before_t
        legacy = c.execute("SELECT execution_profile, config_version FROM runs").fetchall()
        assert all(r["execution_profile"] is None and r["config_version"] is None for r in legacy)
    assert migrate(pool) == []  # rerun is a no-op
    with pool.connection() as c:
        assert c.execute("SELECT count(*) AS n FROM tenants").fetchone()["n"] == 4


def test_0001_file_is_untouched_and_0002_is_listed_after_it():
    names = sorted(p.name for p in DEFAULT_MIGRATIONS_DIR.glob("*.sql"))
    assert names[:2] == ["0001_initial.sql", "0002_tenants_and_run_config.sql"]
    import hashlib

    # 0001 is historical: pinned to the bytes of the G0 baseline (354d095).
    assert hashlib.sha256((DEFAULT_MIGRATIONS_DIR / "0001_initial.sql").read_bytes()).hexdigest() == (
        "f685dc8155aa586f34aab31cd291c77e15711a8908180120de9bcd914ece2f36"
    )


def test_no_foreign_key_cascades(migrated_pool):
    with migrated_pool.connection() as c:
        rows = c.execute(
            "SELECT conrelid::regclass::text AS t, conname, confdeltype, confupdtype FROM pg_constraint "
            "WHERE contype = 'f' AND connamespace = 'public'::regnamespace").fetchall()
    assert rows and all(r["confdeltype"] in ("a", "r") and r["confupdtype"] in ("a", "r") for r in rows), rows
    names = {r["conname"] for r in rows}
    assert {"tickets_tenant_fk", "runs_tenant_fk", "api_credentials_tenant_fk",
            "runs_config_version_fk", "tenants_active_config_fk"} <= names


# ----------------------------------------------------------------- tenant identity (FK)


@pytest.mark.parametrize("table", ["tickets", "runs", "api_credentials"])
def test_rows_for_an_unregistered_tenant_are_refused(schema_pool, table):
    with schema_pool.connection() as c:
        if table == "api_credentials":
            with pytest.raises(pgerr.ForeignKeyViolation):
                c.execute("INSERT INTO api_credentials (credential_id, tenant_id, key_prefix, key_hash, pepper_id, scopes) "
                          "VALUES (%s,'ghost','abcdefghijkl',%s,'p1',%s)", (uuid.uuid4(), H, []))
        elif table == "tickets":
            with pytest.raises(pgerr.ForeignKeyViolation):
                c.execute("INSERT INTO tickets (ticket_id, tenant_id, customer_id, message, idempotency_key, request_hash) "
                          "VALUES (%s,'ghost','c','m','k-0000001',%s)", (tid(), H))
        else:
            ensure_tenant(c, "real")
            t = tid()
            c.execute("INSERT INTO tickets (ticket_id, tenant_id, customer_id, message, idempotency_key, request_hash) "
                      "VALUES (%s,'real','c','m','k-0000001',%s)", (t, H))
            with pytest.raises(pgerr.ForeignKeyViolation):  # composite FK to tickets also holds
                c.execute("INSERT INTO runs (run_id, tenant_id, ticket_id) VALUES (%s,'ghost',%s)", (rid(), t))


def test_a_tenant_with_data_cannot_be_deleted_and_nothing_cascades(schema_pool):
    with schema_pool.connection() as c:
        add_run(c, "tenant-a")
        with pytest.raises((pgerr.IntegrityConstraintViolation, pgerr.ForeignKeyViolation)):
            c.execute("DELETE FROM tenants WHERE tenant_id='tenant-a'")
        assert c.execute("SELECT count(*) AS n FROM runs").fetchone()["n"] == 1


def test_tenants_identity_is_immutable_and_tenant_id_is_a_slug(schema_pool):
    with schema_pool.connection() as c:
        ensure_tenant(c, "tenant-a")
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE tenants SET tenant_id='tenant-z' WHERE tenant_id='tenant-a'")
        with pytest.raises(pgerr.CheckViolation):
            c.execute("INSERT INTO tenants (tenant_id) VALUES ('Bad Tenant')")
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("DELETE FROM tenants WHERE tenant_id='tenant-a'")


# ----------------------------------------------------------------- configuration integrity


def test_configuration_versions_are_immutable_and_undeletable(schema_pool):
    with schema_pool.connection() as c:
        publish_row(c, make_config())
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE tenant_configs SET config_hash=%s WHERE tenant_id='tenant-a'", ("0" * 64,))
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("DELETE FROM tenant_configs WHERE tenant_id='tenant-a'")
        assert c.execute("SELECT count(*) AS n FROM tenant_configs").fetchone()["n"] == 1


@pytest.mark.parametrize("mutate", ["tenant", "version", "not_object", "bad_hash"])
def test_a_stored_document_must_belong_to_its_key(schema_pool, mutate):
    cfg = make_config("tenant-a", 3)
    doc, key_tenant, key_version, h = cfg.to_dict(), "tenant-a", 3, cfg.config_hash
    if mutate == "tenant":
        doc["tenant_id"] = "tenant-b"
    elif mutate == "version":
        doc["version"] = 4
    elif mutate == "bad_hash":
        h = "XYZ"
    with schema_pool.connection() as c:
        ensure_tenant(c, key_tenant)
        payload = json.dumps(["x"] if mutate == "not_object" else doc)
        with pytest.raises(pgerr.CheckViolation):
            c.execute("INSERT INTO tenant_configs (tenant_id, version, config, config_hash) VALUES (%s,%s,%s::jsonb,%s)",
                      (key_tenant, key_version, payload, h))


def test_active_pointer_can_only_name_the_tenants_own_version(schema_pool):
    with schema_pool.connection() as c:
        publish_row(c, make_config("tenant-a", 1))
        ensure_tenant(c, "tenant-b")
        with pytest.raises(pgerr.ForeignKeyViolation):  # tenant-a's version 1 is not tenant-b's
            c.execute("UPDATE tenants SET active_config_version=1 WHERE tenant_id='tenant-b'")
        with pytest.raises(pgerr.ForeignKeyViolation):
            c.execute("UPDATE tenants SET active_config_version=9 WHERE tenant_id='tenant-a'")


def test_active_pointer_never_moves_backwards_or_to_null(schema_pool):
    with schema_pool.connection() as c:
        publish_row(c, make_config("tenant-a", 1))
        publish_row(c, make_config("tenant-a", 2, profiles={"support": True, "x": True}))
        c.execute("UPDATE tenants SET active_config_version=1 WHERE tenant_id='tenant-a'")
        c.execute("UPDATE tenants SET active_config_version=2 WHERE tenant_id='tenant-a'")
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE tenants SET active_config_version=1 WHERE tenant_id='tenant-a'")
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE tenants SET active_config_version=NULL WHERE tenant_id='tenant-a'")


# ----------------------------------------------------------------- run pinning


def test_a_run_can_only_be_pinned_to_its_own_tenants_version(schema_pool):
    with schema_pool.connection() as c:
        publish_row(c, make_config("tenant-a", 1))
        publish_row(c, make_config("tenant-b", 1))
        run_a = add_run(c, "tenant-a")
        c.execute("UPDATE runs SET status='running', attempt=1, lease_owner='w', lease_until=now()+interval '1 min' "
                  "WHERE run_id=%s", (run_a,))
        c.execute("UPDATE runs SET config_version=1 WHERE run_id=%s", (run_a,))  # own version: fine
        ghost = add_run(c, "tenant-c")  # tenant-c has no configuration at all
        c.execute("UPDATE runs SET status='running', attempt=1, lease_owner='w', lease_until=now()+interval '1 min' "
                  "WHERE run_id=%s", (ghost,))
        with pytest.raises(pgerr.ForeignKeyViolation):
            c.execute("UPDATE runs SET config_version=1 WHERE run_id=%s", (ghost,))


def test_pin_is_write_once_requires_a_claimed_run_and_profile_is_immutable(schema_pool):
    with schema_pool.connection() as c:
        publish_row(c, make_config("tenant-a", 1))
        publish_row(c, make_config("tenant-a", 2, profiles={"support": True, "x": True}))
        run = add_run(c, "tenant-a", execution_profile="support")
        with pytest.raises(pgerr.CheckViolation):  # accepted run: nothing to pin yet
            c.execute("UPDATE runs SET config_version=1 WHERE run_id=%s", (run,))
        c.execute("UPDATE runs SET status='running', attempt=1, lease_owner='w', lease_until=now()+interval '1 min', "
                  "config_version=1 WHERE run_id=%s", (run,))
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE runs SET config_version=2 WHERE run_id=%s", (run,))
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE runs SET config_version=NULL WHERE run_id=%s", (run,))
        with pytest.raises(pgerr.IntegrityConstraintViolation):
            c.execute("UPDATE runs SET execution_profile='x' WHERE run_id=%s", (run,))
        with pytest.raises(pgerr.IntegrityConstraintViolation):  # a claimed run is never released
            c.execute("UPDATE runs SET status='accepted', lease_owner=NULL, lease_until=NULL WHERE run_id=%s", (run,))


@pytest.mark.parametrize("bad", ["Support", "1x", "a" * 33, "a-b", ""])
def test_profile_name_shape_is_enforced_by_the_database(schema_pool, bad):
    with schema_pool.connection() as c, pytest.raises(pgerr.CheckViolation):
        add_run(c, "tenant-a", execution_profile=bad)
