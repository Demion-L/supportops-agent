"""``PgTenantConfigRepository`` on real PostgreSQL."""

from __future__ import annotations

import json
import threading

import pytest

from hermes_service.db.errors import ConfigVersionConflict, InvalidRepositoryInput, StorageFailure, TenantConfigCorrupt
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from tests.c2_support import make_config

pytestmark = pytest.mark.postgres


@pytest.fixture
def repo(migrated_pool):
    return PgTenantConfigRepository(migrated_pool)


def raw(pool, sql, params=()):
    with pool.connection() as c:
        return c.execute(sql, params).fetchall()


def test_unknown_tenant_and_version_are_none_not_errors(repo):
    assert repo.get_active("nobody") is None
    assert repo.get_version("nobody", 1) is None
    repo.publish(make_config("tenant-a", 1))
    assert repo.get_version("tenant-a", 2) is None
    assert repo.get_version("tenant-a", 0) is None and repo.get_version("tenant-a", True) is None  # type: ignore[arg-type]


def test_round_trip_is_exact_and_hash_stable(repo):
    cfg = make_config("tenant-a", 1, profiles={"support": True, "maint": False}, default="support",
                      settings={"supportops": {"refund_limit": 50, "region": "eu", "strict": True, "ratio": 0.25}})
    repo.publish(cfg)
    got = repo.get_active("tenant-a")
    assert got == cfg and got.config_hash == cfg.config_hash and got.to_dict() == cfg.to_dict()
    assert repo.get_version("tenant-a", 1) == cfg


def test_publish_without_activation_keeps_the_active_version(repo):
    repo.publish(make_config("tenant-a", 1))
    repo.publish(make_config("tenant-a", 2, profiles={"support": True, "x": True}), activate=False)
    assert repo.get_active("tenant-a").version == 1
    assert repo.get_version("tenant-a", 2).version == 2
    repo.publish(make_config("tenant-a", 2, profiles={"support": True, "x": True}))  # now activate
    assert repo.get_active("tenant-a").version == 2


def test_identical_republish_is_a_noop_but_different_content_for_a_version_is_refused(repo, migrated_pool):
    cfg = make_config("tenant-a", 1)
    repo.publish(cfg)
    repo.publish(cfg)
    assert raw(migrated_pool, "SELECT count(*) AS n FROM tenant_configs")[0]["n"] == 1
    with pytest.raises(ConfigVersionConflict):
        repo.publish(make_config("tenant-a", 1, profiles={"support": True, "evil": True}))
    assert repo.get_active("tenant-a") == cfg  # history untouched


def test_activation_never_goes_backwards_and_a_refused_publish_changes_nothing(repo, migrated_pool):
    repo.publish(make_config("tenant-a", 2))
    with pytest.raises(ConfigVersionConflict):
        repo.publish(make_config("tenant-a", 1, profiles={"support": True, "x": True}))
    assert raw(migrated_pool, "SELECT version FROM tenant_configs") == [{"version": 2}]  # all-or-nothing
    assert repo.get_active("tenant-a").version == 2


def test_disabling_a_tenant_is_a_new_active_version_and_takes_effect_on_the_next_read(repo):
    repo.publish(make_config("tenant-a", 1))
    repo.publish(make_config("tenant-a", 2, status="disabled"))
    assert repo.get_active("tenant-a").status.value == "disabled"
    assert repo.get_version("tenant-a", 1).status.value == "active"  # history is kept


def test_tenants_never_see_each_others_configuration(repo):
    a, b = make_config("tenant-a", 1, profiles={"only_a": True}), make_config("tenant-b", 1, profiles={"only_b": True})
    repo.publish(a)
    repo.publish(b)
    assert repo.get_active("tenant-a") == a and repo.get_active("tenant-b") == b
    assert "only_b" not in repo.get_version("tenant-a", 1).profiles
    assert repo.get_version("tenant-b", 1).tenant_id == "tenant-b"


@pytest.mark.parametrize("bad", ["", "Tenant", "a'; DROP TABLE tenants;--", None, 5, "a" * 64])
def test_malformed_tenant_ids_are_rejected_before_any_sql(repo, bad):
    for call in (lambda: repo.get_active(bad), lambda: repo.get_version(bad, 1)):
        with pytest.raises(InvalidRepositoryInput):
            call()


def test_publish_rejects_non_config_objects(repo):
    with pytest.raises(InvalidRepositoryInput):
        repo.publish({"tenant_id": "tenant-a"})  # type: ignore[arg-type]


# --------------------------------------------------------------- corruption is fail-closed


def tamper(pool, sql, params=()):
    """Rewrite a stored row the way a privileged writer could (immutability trigger dropped first)."""
    with pool.connection() as c:
        c.execute("ALTER TABLE tenant_configs DISABLE TRIGGER tenant_configs_no_update_delete")
        try:
            c.execute(sql, params)
        finally:
            c.execute("ALTER TABLE tenant_configs ENABLE TRIGGER tenant_configs_no_update_delete")


@pytest.mark.parametrize("how", ["extra_key", "missing_key", "hash", "bad_status", "bad_setting_type", "profile_name"])
def test_corrupt_rows_raise_and_are_never_used(repo, migrated_pool, how):
    cfg = make_config("tenant-a", 1)
    repo.publish(cfg)
    doc = cfg.to_dict()
    if how == "extra_key":
        doc["admin"] = True
    elif how == "missing_key":
        del doc["credential_refs"]
    elif how == "bad_status":
        doc["status"] = "godmode"
    elif how == "bad_setting_type":
        doc["capability_settings"] = {"supportops": {"x": {"nested": 1}}}
    elif how == "profile_name":
        doc["profiles"]["support"]["name"] = "other"
    if how == "hash":
        tamper(migrated_pool, "UPDATE tenant_configs SET config_hash=%s", ("f" * 64,))
    else:
        tamper(migrated_pool, "UPDATE tenant_configs SET config=%s::jsonb", (json.dumps(doc),))
    for call in (lambda: repo.get_active("tenant-a"), lambda: repo.get_version("tenant-a", 1)):
        with pytest.raises(TenantConfigCorrupt) as exc:
            call()
        assert str(exc.value) == "Stored tenant configuration is invalid."
        assert exc.value.__context__ is None and isinstance(exc.value, StorageFailure)


def test_content_changed_without_updating_the_hash_is_detected(repo, migrated_pool):
    cfg = make_config("tenant-a", 1)
    repo.publish(cfg)
    doc = cfg.to_dict()
    doc["profiles"]["support"]["allowed_tools"] = ["get_order_status", "issue_refund"]  # privilege escalation
    tamper(migrated_pool, "UPDATE tenant_configs SET config=%s::jsonb", (json.dumps(doc),))
    with pytest.raises(TenantConfigCorrupt):
        repo.get_active("tenant-a")


def test_a_document_that_would_not_read_back_identically_is_refused_at_publish_time(repo, migrated_pool):
    big = make_config("tenant-a", 1, settings={"supportops": {"limit": 1e22}})  # jsonb stores 1e22 as an integer
    with pytest.raises((TenantConfigCorrupt, ConfigVersionConflict)):
        repo.publish(big)
    assert raw(migrated_pool, "SELECT count(*) AS n FROM tenant_configs")[0]["n"] == 0  # rolled back


def test_concurrent_publishers_of_the_same_version_have_one_winner(repo, migrated_pool):
    cfgs = [make_config("tenant-a", 1, profiles={"support": True, f"p{i}": True}) for i in range(6)]
    results, barrier = [], threading.Barrier(len(cfgs))

    def go(cfg):
        barrier.wait()
        try:
            repo.publish(cfg)
            results.append("ok")
        except ConfigVersionConflict:
            results.append("conflict")

    threads = [threading.Thread(target=go, args=(c,)) for c in cfgs]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert results.count("ok") == 1 and results.count("conflict") == 5
    assert raw(migrated_pool, "SELECT count(*) AS n FROM tenant_configs")[0]["n"] == 1
    assert repo.get_active("tenant-a") in cfgs
