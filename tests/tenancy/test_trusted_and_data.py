import threading

import pytest

from hermes_tenancy.data import InMemoryTenantDataProvider
from hermes_tenancy.errors import TenantDataUnavailable
from hermes_tenancy.trusted import TENANT_KEY, build_trusted_context, tenant_of


def test_tenant_key_is_set_only_by_the_builder_and_not_by_domain_ids():
    t = build_trusted_context("tenant-a", {"customer_id": "c1"})
    assert tenant_of(t) == "tenant-a" and t.get("customer_id") == "c1"
    with pytest.raises(ValueError):
        build_trusted_context("tenant-a", {TENANT_KEY: "tenant-b"})
    for bad in ("", "A", "x" * 64, None):
        with pytest.raises(ValueError):
            build_trusted_context(bad, {})


class Store:
    def __init__(self, tenant_id):
        self.tenant_id = tenant_id
        self.data = {}


def test_each_tenant_gets_its_own_store_exactly_once_under_concurrency():
    created = []
    def factory(tid):
        created.append(tid)
        return Store(tid)
    provider = InMemoryTenantDataProvider({"cap": factory})
    results = {"a": [], "b": []}
    barrier = threading.Barrier(16)

    def worker(i):
        barrier.wait()
        tid = "tenant-a" if i % 2 else "tenant-b"
        results["a" if i % 2 else "b"].append(provider.scope_for(tid).store("cap"))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert sorted(created) == ["tenant-a", "tenant-b"]
    assert len({id(s) for s in results["a"]}) == 1 and len({id(s) for s in results["b"]}) == 1
    assert results["a"][0] is not results["b"][0]
    assert results["a"][0].tenant_id == "tenant-a"


def test_unknown_capability_unknown_tenant_and_foreign_store_fail_closed():
    provider = InMemoryTenantDataProvider({"cap": lambda tid: Store("tenant-other")}, known_tenants=frozenset({"tenant-a"}))
    with pytest.raises(TenantDataUnavailable):
        provider.scope_for("tenant-z")
    scope = provider.scope_for("tenant-a")
    with pytest.raises(TenantDataUnavailable):
        scope.store("missing")
    with pytest.raises(TenantDataUnavailable):
        scope.store("cap")  # factory produced a store bound to another tenant
