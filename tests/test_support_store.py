"""SupportStore (E2P03-05): tenant-scoped, thread-safe, copy-on-read, atomic case creation, not persistent."""

import threading

import pytest

from supportops_agent.business import support_tools as biz
from supportops_agent.business.store import StoreTenantMismatch, SupportStore
from supportops_agent.business.tenant_seed import ALT_VARIANT, support_store_for
from supportops_agent.models import CasePriority

CASE_KW = dict(trusted_customer_id="customer_001")


def test_two_stores_do_not_share_state():
    a, b = SupportStore(), SupportStore()
    biz.create_support_case(a, "r", CasePriority.HIGH, trusted_ticket_id="T-1", **CASE_KW)
    assert len(a.cases_snapshot()) == 1 and b.cases_snapshot() == {}


def test_reads_return_copies_so_callers_cannot_corrupt_the_store():
    s = SupportStore()
    order = s.get_order("order_001")
    order.amount_cents = 1  # pydantic model copy: must not leak back
    customer = s.get_customer("customer_001")
    customer["email"] = "evil@example.com"
    tracking = s.get_tracking("order_001")
    tracking["carrier"] = "EVIL"
    assert s.get_order("order_001").amount_cents == 12999
    assert s.get_customer("customer_001")["email"] == "john@example.com"
    assert s.get_tracking("order_001")["carrier"] == "DHL"


def test_constructor_does_not_alias_caller_containers():
    from supportops_agent.business import mock_data

    orders, customers = mock_data.seed_orders(), mock_data.seed_customers()
    s = SupportStore(orders=orders, customers=customers)
    orders.clear(); customers["customer_001"]["name"] = "changed"
    assert s.get_order("order_001") is not None and s.get_customer("customer_001")["name"] == "John"


def test_case_id_is_unsalted_without_tenant_and_tenant_salted_with_tenant():
    plain = SupportStore().case_id("T-1", "damaged item")
    a = SupportStore(tenant_id="tenant-a").case_id("T-1", "damaged item")
    b = SupportStore(tenant_id="tenant-b").case_id("T-1", "damaged item")
    assert plain.startswith("case_") and len({plain, a, b}) == 3
    assert SupportStore(tenant_id="tenant-a").case_id("T-1", "  DAMAGED   item ") == a  # normalisation kept


def test_require_tenant_refuses_foreign_and_missing_tenant_before_any_effect():
    s = SupportStore(tenant_id="tenant-a")
    s.require_tenant("tenant-a")
    for bad in ("tenant-b", None, "", 1):
        with pytest.raises(StoreTenantMismatch) as e:
            s.require_tenant(bad)
        assert "tenant-" not in str(e.value)  # fixed text, no identifiers
    # tools refuse BEFORE touching data
    before = s.snapshot()
    with pytest.raises(StoreTenantMismatch):
        biz.create_support_case(s, "r", CasePriority.LOW, trusted_ticket_id="T-1",
                                trusted_tenant_id="tenant-b", **CASE_KW)
    assert s.snapshot() == before


def test_tenantless_store_keeps_single_tenant_behaviour():
    SupportStore().require_tenant(None)
    SupportStore().require_tenant("anything")


def test_case_creation_is_atomic_under_contention_same_request():
    s = SupportStore(tenant_id="tenant-a")
    barrier, outcomes = threading.Barrier(64), []

    def worker():
        barrier.wait()
        outcomes.append(biz.create_support_case(
            s, "same reason", CasePriority.HIGH, trusted_ticket_id="T-1",
            trusted_tenant_id="tenant-a", **CASE_KW)["outcome"])

    threads = [threading.Thread(target=worker) for _ in range(64)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert outcomes.count("created") == 1 and outcomes.count("already_exists") == 63
    assert len(s.cases_snapshot()) == 1


def test_distinct_requests_under_contention_lose_nothing():
    s = SupportStore(tenant_id="tenant-a")
    barrier = threading.Barrier(64)

    def worker(i):
        barrier.wait()
        biz.create_support_case(s, f"reason {i}", CasePriority.LOW, trusted_ticket_id=f"T-{i}",
                                trusted_tenant_id="tenant-a", **CASE_KW)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(64)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(s.cases_snapshot()) == 64


def test_snapshot_is_deterministic_and_covers_all_state():
    s = support_store_for("tenant-c", ALT_VARIANT)
    snap = s.snapshot()
    assert snap == support_store_for("tenant-c", ALT_VARIANT).snapshot()
    assert set(snap) == {"tenant", "business_date", "customers", "orders", "tracking", "cases"}
    biz.create_support_case(s, "r", CasePriority.LOW, trusted_ticket_id="T-1",
                            trusted_tenant_id="tenant-c", **CASE_KW)
    assert s.snapshot() != snap


def test_unknown_seed_variant_is_rejected():
    with pytest.raises(ValueError):
        support_store_for("tenant-a", "nope")


def test_seed_variants_share_identifiers_but_not_data():
    default, alt = SupportStore(), support_store_for("tenant-c", ALT_VARIANT)
    for oid in ("order_001", "order_002"):
        assert default.get_order(oid) is not None and alt.get_order(oid) is not None
        assert default.get_order(oid) != alt.get_order(oid)
    assert default.get_customer("customer_001") != alt.get_customer("customer_001")
