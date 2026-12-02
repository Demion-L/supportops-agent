"""PropertyStore (E2P03-05): tenant guard, atomic id allocation, deterministic snapshot, seed variants."""

import threading

import pytest

from hermes_capabilities.property_maintenance import tools
from hermes_capabilities.property_maintenance.models import IssueCategory, Urgency
from hermes_capabilities.property_maintenance.store import (
    ALT_VARIANT,
    PropertyStore,
    StoreTenantMismatch,
    property_store_factory,
)

OWN = dict(trusted_resident_id="R-001", trusted_unit_id="U-101")


def test_tenant_guard_refuses_foreign_and_missing_tenant_before_any_effect():
    s = PropertyStore(tenant_id="tenant-b")
    before = s.snapshot()
    for bad in ("tenant-c", None, ""):
        with pytest.raises(StoreTenantMismatch) as e:
            tools.create_work_order(s, category=IssueCategory.PLUMBING, urgency=Urgency.ROUTINE,
                                    description="x", estimated_cost=10, trusted_tenant_id=bad, **OWN)
        assert "tenant-" not in str(e.value)
    for fn in (tools.get_unit_details, tools.list_open_work_orders):
        with pytest.raises(StoreTenantMismatch):
            fn(s, trusted_tenant_id="tenant-c", **OWN)
    with pytest.raises(StoreTenantMismatch):
        tools.escalate_to_human(s, reason="r", trusted_request_id="REQ", trusted_resident_id="R-001",
                                trusted_tenant_id="tenant-c")
    with pytest.raises(StoreTenantMismatch):
        tools.create_emergency_work_order(s, category=IssueCategory.GAS, description="x",
                                          estimated_cost=10, trusted_tenant_id="tenant-c", **OWN)
    assert s.snapshot() == before


def test_concurrent_work_orders_get_unique_ids_and_none_is_lost():
    s = PropertyStore(tenant_id="tenant-b")
    barrier, ids = threading.Barrier(64), []

    def worker():
        barrier.wait()
        out = tools.create_work_order(s, category=IssueCategory.PLUMBING, urgency=Urgency.ROUTINE,
                                      description="x", estimated_cost=10, trusted_tenant_id="tenant-b", **OWN)
        ids.append(out["work_order_id"])

    threads = [threading.Thread(target=worker) for _ in range(64)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(set(ids)) == 64 and len(s.work_orders) == 64


def test_concurrent_escalations_are_all_recorded():
    s = PropertyStore(tenant_id="tenant-b")
    barrier = threading.Barrier(32)

    def worker(i):
        barrier.wait()
        tools.escalate_to_human(s, reason=f"r{i}", trusted_request_id=f"REQ-{i}",
                                trusted_resident_id="R-001", trusted_tenant_id="tenant-b")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(32)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(s.escalations) == 32


def test_listing_during_concurrent_creation_never_fails():
    s = PropertyStore(tenant_id="tenant-b")
    errors = []

    def writer():
        for _ in range(400):  # bounded: the reader is O(n) per call
            tools.create_work_order(s, category=IssueCategory.PLUMBING, urgency=Urgency.ROUTINE,
                                    description="x", estimated_cost=1, trusted_tenant_id="tenant-b", **OWN)

    def reader():
        try:
            for _ in range(150):
                tools.list_open_work_orders(s, trusted_tenant_id="tenant-b", **OWN)
        except Exception as exc:  # noqa: BLE001 - e.g. "dictionary changed size during iteration"
            errors.append(exc)

    w = threading.Thread(target=writer); r = threading.Thread(target=reader)
    w.start(); r.start(); r.join(); w.join()
    assert errors == []


def test_variants_share_the_unit_identifier_but_not_the_data_or_the_state():
    default = PropertyStore(tenant_id="tenant-b")
    alt = property_store_factory({"tenant-c": ALT_VARIANT})("tenant-c")
    assert default.units["U-101"] != alt.units["U-101"]
    assert default.units["U-101"].resident_id != alt.units["U-101"].resident_id
    tools.create_work_order(default, category=IssueCategory.PLUMBING, urgency=Urgency.ROUTINE,
                            description="x", estimated_cost=1, trusted_tenant_id="tenant-b", **OWN)
    assert alt.work_orders == {} and alt.snapshot()["work_orders"] == {}


def test_unknown_variant_rejected_and_snapshot_deterministic():
    with pytest.raises(ValueError):
        PropertyStore(variant="nope")
    assert PropertyStore("t").snapshot() == PropertyStore("t").snapshot()
