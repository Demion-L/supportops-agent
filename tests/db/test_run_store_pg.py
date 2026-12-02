"""``PgRunStore`` on real PostgreSQL: claim, fencing, closed failure codes, concurrency."""

from __future__ import annotations

import dataclasses
import threading
import uuid
from collections import Counter

import pytest

from hermes_service.db.errors import InvalidRepositoryInput, StorageFailure
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_service.repositories.tickets import PgTicketRepository
from hermes_tenancy.errors import EXECUTION_FAILURE_CODES
from tests.c2_support import make_config

pytestmark = pytest.mark.postgres


@pytest.fixture
def stack(migrated_pool):
    class S:
        pool = migrated_pool
        tickets = PgTicketRepository(migrated_pool)
        store = PgRunStore(migrated_pool)
        configs = PgTenantConfigRepository(migrated_pool)

        @staticmethod
        def create(tenant="tenant-a", n=None, **kw):
            n = uuid.uuid4().hex if n is None else n
            return S.tickets.create_ticket(
                tenant_id=tenant, idempotency_key="key-" + n, customer_id="cust-" + n[:6],
                message="msg " + n, order_id=None, **kw)

        @staticmethod
        def row(run_id):
            with S.pool.connection() as c:
                return c.execute("SELECT * FROM runs WHERE run_id=%s", (run_id,)).fetchone()

        @staticmethod
        def claim(owner="w1"):
            return S.store.claim_next(lease_owner=owner, lease_seconds=60)

    return S


def test_empty_queue_returns_none(stack):
    assert stack.claim() is None


def test_claim_moves_accepted_to_running_with_the_fence_and_the_ticket(stack):
    created = stack.create("tenant-a", "aaaa0001")
    claim = stack.claim("worker-1")
    assert (claim.run_id, claim.tenant_id, claim.attempt, claim.lease_owner) == (created.run_id, "tenant-a", 1, "worker-1")
    assert claim.ticket.ticket_id == created.ticket_id and claim.ticket.message == "msg aaaa0001"
    assert claim.execution_profile is None  # tenant without configuration: legacy/none
    row = stack.row(created.run_id)
    assert (row["status"], row["attempt"], row["lease_owner"]) == ("running", 1, "worker-1")
    assert row["lease_until"] is not None and row["started_at"] is not None
    assert stack.claim() is None  # nothing else to claim


def test_oldest_accepted_run_is_claimed_first(stack):
    ids = [stack.create("tenant-a", f"order{i:04d}").run_id for i in range(4)]
    assert [stack.claim().run_id for _ in range(4)] == ids


def test_a_running_run_is_never_reclaimed_even_after_its_lease_expired(stack):
    created = stack.create()
    first = stack.claim("w1")
    with stack.pool.connection() as c:
        c.execute("UPDATE runs SET lease_until = now() - interval '1 hour' WHERE run_id=%s", (created.run_id,))
    assert stack.claim("w2") is None  # D6: no reclaim
    row = stack.row(created.run_id)
    assert (row["status"], row["attempt"], row["lease_owner"]) == ("running", 1, "w1")
    assert stack.store.complete(first, "still fenced to w1")  # the original owner can still finish


def test_claim_carries_the_frozen_profile_from_the_row(stack):
    stack.configs.publish(make_config("tenant-a", 1, profiles={"support": True, "maint": True}))
    created = stack.create("tenant-a", profile="maint")
    claim = stack.claim()
    assert claim.run_id == created.run_id and claim.execution_profile == "maint"


@pytest.mark.parametrize("owner", ["", "a b", "x" * 129, None, "w;DROP"])
def test_claim_arguments_are_validated(stack, owner):
    with pytest.raises(InvalidRepositoryInput):
        stack.store.claim_next(lease_owner=owner, lease_seconds=60)


@pytest.mark.parametrize("secs", [0, -1, 3601, 1.5, True, None])
def test_lease_seconds_are_validated(stack, secs):
    with pytest.raises(InvalidRepositoryInput):
        stack.store.claim_next(lease_owner="w", lease_seconds=secs)


# ------------------------------------------------------------------------- fencing


def claimed(stack, tenant="tenant-a"):
    stack.create(tenant)
    return stack.claim("w1")


def test_complete_writes_answer_clears_the_lease_and_cannot_be_repeated(stack):
    c = claimed(stack)
    assert stack.store.complete(c, "the answer") is True
    row = stack.row(c.run_id)
    assert (row["status"], row["answer"], row["lease_owner"], row["lease_until"]) == ("completed", "the answer", None, None)
    assert row["finished_at"] is not None
    assert stack.store.complete(c, "second") is False and stack.store.fail(c, "composition_error") is False
    assert stack.row(c.run_id)["answer"] == "the answer"


@pytest.mark.parametrize("field,value", [
    ("tenant_id", "tenant-b"), ("run_id", "run_" + "9" * 32), ("attempt", 2), ("lease_owner", "w2")])
def test_a_stale_or_foreign_fence_writes_nothing(stack, field, value):
    c = claimed(stack)
    forged = dataclasses.replace(c, **{field: value})
    assert stack.store.complete(forged, "x") is False
    assert stack.store.fail(forged, "composition_error") is False
    assert stack.store.record_config_version(forged, 1) is False
    row = stack.row(c.run_id)
    assert (row["status"], row["answer"], row["failure_code"], row["config_version"]) == ("running", None, None, None)


def test_a_claim_for_another_tenant_cannot_touch_the_run_even_with_the_right_ids(stack):
    c = claimed(stack, "tenant-a")
    stack.create("tenant-b")
    other = stack.claim("w1")
    assert other.tenant_id == "tenant-b"
    swapped = dataclasses.replace(other, run_id=c.run_id)  # tenant-b token, tenant-a's run id
    assert stack.store.complete(swapped, "stolen") is False
    assert stack.row(c.run_id)["status"] == "running"


def test_fail_stores_only_codes_from_the_closed_set(stack):
    c = claimed(stack)
    for bad in ("", "oops", "composition_error; DROP", None, "TENANT_MISMATCH"):
        with pytest.raises(InvalidRepositoryInput):
            stack.store.fail(c, bad)
    assert stack.row(c.run_id)["status"] == "running"
    code = sorted(EXECUTION_FAILURE_CODES)[0]
    assert stack.store.fail(c, code) is True
    row = stack.row(c.run_id)
    assert (row["status"], row["failure_code"], row["lease_owner"], row["answer"]) == ("failed", code, None, None)


@pytest.mark.parametrize("answer", ["", "   ", "\n\t", None, 5, b"x", "has\x00nul", "lone\ud800surrogate"])
def test_complete_refuses_an_empty_or_unstorable_answer_and_the_run_stays_running(stack, answer):
    c = claimed(stack)
    with pytest.raises(InvalidRepositoryInput):
        stack.store.complete(c, answer)
    assert stack.row(c.run_id)["status"] == "running"


def test_unicode_answer_round_trips(stack):
    c = claimed(stack)
    text = "Ответ ✓ — 注文 \U0001f600 'quoted'; DROP TABLE runs;--"
    assert stack.store.complete(c, text)
    assert stack.row(c.run_id)["answer"] == text


def test_config_version_pin_is_recorded_once_idempotently_and_only_for_own_tenant(stack):
    stack.configs.publish(make_config("tenant-a", 1))
    stack.configs.publish(make_config("tenant-a", 2, profiles={"support": True, "x": True}))
    stack.configs.publish(make_config("tenant-b", 1))
    c = claimed(stack, "tenant-a")
    assert stack.store.record_config_version(c, 1) is True
    assert stack.store.record_config_version(c, 1) is True   # same value: idempotent
    assert stack.store.record_config_version(c, 2) is False  # write-once: nothing changes
    assert stack.row(c.run_id)["config_version"] == 1
    ghost = claimed(stack, "tenant-c")  # tenant-c has no configuration: the FK refuses any pin
    with pytest.raises(StorageFailure):
        stack.store.record_config_version(ghost, 1)
    assert stack.row(ghost.run_id)["config_version"] is None


@pytest.mark.parametrize("version", [0, -1, 2**31, True, None, "1"])
def test_pin_version_is_validated(stack, version):
    c = claimed(stack)
    with pytest.raises(InvalidRepositoryInput):
        stack.store.record_config_version(c, version)


def test_malformed_claims_are_rejected(stack):
    c = claimed(stack)
    for bad in (None, "claim", dataclasses.replace(c, run_id="run_x"), dataclasses.replace(c, attempt=0),
                dataclasses.replace(c, tenant_id="Bad Tenant"), dataclasses.replace(c, lease_owner="a b")):
        with pytest.raises(InvalidRepositoryInput):
            stack.store.complete(bad, "x")


# ----------------------------------------------------------------------- concurrency (T3, PG part)


def test_concurrent_claims_never_give_the_same_run_twice_and_lose_none(stack):
    tenants = ["tenant-a", "tenant-b", "tenant-c"]
    created = {}
    for i in range(60):
        r = stack.create(tenants[i % 3], f"c{i:04d}")
        created[r.run_id] = tenants[i % 3]
    claimed_by: list = []
    errors: list = []
    lock, barrier = threading.Lock(), threading.Barrier(12)

    def worker(n):
        barrier.wait()
        try:
            while True:
                c = stack.store.claim_next(lease_owner=f"worker-{n}", lease_seconds=60)
                if c is None:
                    return
                with lock:
                    claimed_by.append((c, n))
        except Exception as exc:  # a worker error is a failed claim protocol, never "fewer workers"
            with lock:
                errors.append(type(exc).__name__)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(12)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert not any(t.is_alive() for t in threads)
    assert errors == [], errors
    ids = [c.run_id for c, _ in claimed_by]
    assert len(ids) == 60 and set(ids) == set(created), "every run claimed exactly once"
    for c, n in claimed_by:
        assert c.attempt == 1 and c.lease_owner == f"worker-{n}"
        assert c.tenant_id == created[c.run_id], "claim tenant == the tenant that created the run"
        assert c.ticket.message.startswith("msg c")
    with stack.pool.connection() as conn:
        rows = conn.execute("SELECT status, attempt, count(*) AS n FROM runs GROUP BY 1,2").fetchall()
    assert rows == [{"status": "running", "attempt": 1, "n": 60}]


def test_two_racing_finishers_with_the_same_token_produce_exactly_one_outcome(stack):
    for round_ in range(20):
        c = claimed(stack)
        results, barrier = [], threading.Barrier(2)

        def a():
            barrier.wait()
            results.append(("complete", stack.store.complete(c, f"answer {round_}")))

        def b():
            barrier.wait()
            results.append(("fail", stack.store.fail(c, "composition_error")))

        ts = [threading.Thread(target=a), threading.Thread(target=b)]
        [t.start() for t in ts]
        [t.join(10) for t in ts]
        assert len(results) == 2, "a finisher raised instead of returning False"
        assert Counter(ok for _, ok in results) == Counter({True: 1, False: 1})
        winner = next(kind for kind, ok in results if ok)
        row = stack.row(c.run_id)
        assert row["status"] == ("completed" if winner == "complete" else "failed")
        assert (row["answer"] is None) == (winner == "fail") and (row["failure_code"] is None) == (winner == "complete")
