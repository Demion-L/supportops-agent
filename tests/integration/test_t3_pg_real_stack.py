"""HX-1-MT T3, PG-claim variant on the REAL stack (E2P03-08, independent part).

60 runs of 3 tenants (4 kinds incl. both profiles of C) are created through ``PgTicketRepository`` and
drained by 6 concurrent executors (``FOR UPDATE SKIP LOCKED`` claim) over the real
``PgTenantConfigRepository`` -> ``DefaultTenantComposer`` -> real factories -> tenant business stores.
20 repeats. Every run must end ``completed`` exactly once (attempt 1), with its own tenant's data, a
pinned configuration version, and effects only in its owner's store. Scripted model; no network.
"""

from __future__ import annotations

import threading

import pytest

from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_service.repositories.tickets import PgTicketRepository
from tests.tenancy.real_stand import (
    FACTS, MAINT, SCRIPTS, SUPPORT, RoutingClient, build_real_stand,
)

pytestmark = pytest.mark.postgres

RUNS, REPEATS, WORKERS = 60, 20, 6
KINDS = [  # (tenant slot, profile, kind, customer, order)
    ("a", None, "support", "customer_001", "order_001"),
    ("b", None, "maint", "R-001", "U-101"),
    ("c", "support", "support", "customer_001", "order_001"),
    ("c", "maintenance", "maint", "R-900", "U-101"),
]
FOREIGN = {("support", "a"): "'amount_cents': 2500", ("support", "c"): "'amount_cents': 12999", ("maint", "b"): "Harbor Point", ("maint", "c"): "Maple Court"}


def _round(pool, rep: int) -> None:
    tenants = {s: f"t3{s}{rep}" for s in "abc"}
    configs, runs, tickets = PgTenantConfigRepository(pool), PgRunStore(pool), PgTicketRepository(pool)
    stand = build_real_stand((tenants["a"], tenants["b"], tenants["c"]), repository=configs)
    client = RoutingClient(SCRIPTS)
    ids = []
    for i in range(RUNS):
        slot, prof, kind, cust, order = KINDS[i % len(KINDS)]
        res = tickets.create_ticket(tenant_id=tenants[slot], idempotency_key=f"r{rep}-{i}-000000", customer_id=cust,
                                    message=f"help <<{kind}>>", order_id=order, profile=prof)
        ids.append((res.ticket_id, slot, prof, kind))
    barrier = threading.Barrier(WORKERS, timeout=30)
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        ex = MinimalRunExecutor(runs, stand.composer, client, lease_owner=f"w{rep}-{n}")
        try:
            barrier.wait()
            while ex.execute_next():
                pass
        except BaseException as exc:  # noqa: BLE001 - surfaced below, never swallowed
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(WORKERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not any(t.is_alive() for t in threads), "deadlock / hang"
    assert errors == []
    with pool.connection() as c:
        rows = {r["ticket_id"]: r for r in c.execute(
            "SELECT t.ticket_id, r.status, r.attempt, r.config_version, r.answer, r.failure_code, r.tenant_id "
            "FROM tickets t JOIN runs r ON r.ticket_id = t.ticket_id WHERE t.tenant_id = ANY(%s)",
            (list(tenants.values()),)).fetchall()}
    assert len(rows) == RUNS                                               # nothing lost, nothing duplicated
    for ticket_id, slot, prof, kind in ids:
        row = rows[ticket_id]
        assert (row["status"], row["attempt"], row["config_version"], row["failure_code"]) == ("completed", 1, 1, None)
        assert row["tenant_id"] == tenants[slot]
        key = slot.upper()
        assert FACTS[(key, SUPPORT if kind == "support" else MAINT)] in row["answer"]
        assert FOREIGN[(kind, slot)] not in row["answer"]
    for slot, tenant in tenants.items():
        n_sup = sum(1 for _, s, _, k in ids if s == slot and k == "support")
        n_pm = sum(1 for _, s, _, k in ids if s == slot and k == "maint")
        assert len(stand.store(tenant, SUPPORT).cases_snapshot()) == n_sup
        assert len(stand.store(tenant, MAINT).snapshot()["work_orders"]) == n_pm


def test_T3_pg_claim_real_stack_60_runs_6_workers_20_repeats(pool):
    for rep in range(REPEATS):
        _round(pool, rep)
