"""The executor against the real PgRunStore / PgTenantConfigRepository / PgTicketRepository
(HX-1 T9 PG, T3 PG variant; E2P03-06 independent part).

The composer is ``tests.c2_support.FakeComposer`` (the real ``TenantComposer`` arrives at G2) and the
"model" is a counter: nothing here calls an LLM or the network. What is proved is application and
schema behaviour of the service slice; it is NOT row-level isolation (no RLS, one DB role).
"""

from __future__ import annotations

import threading

import pytest
from test_tickets_post_pg import BODY, get, post
from tests.c2_support import make_config
from tests.c2_support.pg import new, svc  # noqa: F401 (fixture)

from hermes_service.execution.executor import MinimalRunExecutor

pytestmark = pytest.mark.postgres

SECRET = "DSN-SECRET postgresql://u:pw@h/db"


# ------------------------------------------------------------------------- execution end to end


def test_authenticated_ticket_is_executed_and_the_outcome_is_visible_with_the_pinned_version(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    svc.configs.publish(make_config("tenant-a", 2, profiles={"support": True, "x": True}))
    h, r = new(svc, "tenant-a")
    ticket_id = r.json()["ticket_id"]
    assert svc.executor.execute_next() is True and svc.executor.execute_next() is False
    got = get(svc.app, h, ticket_id).json()
    assert got["status"] == "completed" and got["answer"] == f"answer for tenant-a/{ticket_id}"
    assert "failure" not in got and svc.client.calls == 1
    row = svc.row(ticket_id)
    assert (row["config_version"], row["execution_profile"], row["attempt"]) == (2, "support", 1)
    assert row["lease_owner"] is None and row["finished_at"] is not None


def test_tenant_without_configuration_fails_closed_and_the_model_is_never_called(svc):  # T9 PG
    h, r = new(svc, "tenant-a")
    svc.executor.execute_next()
    got = get(svc.app, h, r.json()["ticket_id"]).json()
    assert got["status"] == "failed" and got["failure"] == {"code": "tenant_config_missing"}
    assert svc.client.calls == 0 and "answer" not in got
    assert svc.row(r.json()["ticket_id"])["config_version"] is None


@pytest.mark.parametrize("change, code", [
    (lambda s: s.configs.publish(make_config("tenant-a", 2, status="disabled")), "tenant_disabled"),
    (lambda s: s.configs.publish(make_config("tenant-a", 2, profiles={"support": False, "other": True}, default="other")),
     "profile_unavailable"),
])
def test_revocation_after_creation_takes_effect_at_execution(svc, change, code):  # L5
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")
    change(svc)
    svc.executor.execute_next()
    got = get(svc.app, h, r.json()["ticket_id"]).json()
    assert got["status"] == "failed" and got["failure"] == {"code": code} and svc.client.calls == 0


def test_corrupt_configuration_at_execution_is_a_closed_failure_not_a_run(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")
    with svc.pool.connection() as c:
        c.execute("ALTER TABLE tenant_configs DISABLE TRIGGER tenant_configs_no_update_delete")
        c.execute("UPDATE tenant_configs SET config = jsonb_set(config, '{status}', '\"godmode\"')")
        c.execute("ALTER TABLE tenant_configs ENABLE TRIGGER tenant_configs_no_update_delete")
    svc.executor.execute_next()
    got = get(svc.app, h, r.json()["ticket_id"]).json()
    assert got["failure"] == {"code": "composition_error"} and svc.client.calls == 0


def test_runtime_error_text_never_reaches_the_row_or_the_api(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")
    svc.composer.behaviour.raises = RuntimeError(SECRET)
    svc.executor.execute_next()
    resp = get(svc.app, h, r.json()["ticket_id"])
    assert resp.json()["failure"] == {"code": "agent_execution_error"} and SECRET not in resp.text
    assert svc.row(r.json()["ticket_id"])["answer"] is None


def test_degenerate_outcomes_are_never_completed(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    from hermes_core.trace import AgentRunStatus
    for i, (status, answer) in enumerate([(AgentRunStatus.FAILED, "text"), (AgentRunStatus.COMPLETED, "  ")]):
        h, r = new(svc, "tenant-a")
        svc.composer.behaviour.status, svc.composer.behaviour.answer = status, (lambda t, k, a=answer: a)
        svc.executor.execute_next()
        got = get(svc.app, h, r.json()["ticket_id"]).json()
        assert got["status"] == "failed" and got["failure"] == {"code": "run_not_completed"} and "answer" not in got


def test_fence_lost_during_the_run_leaves_the_new_owners_state_untouched(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")

    def takeover(composition, request):  # another owner takes the lease while the model "runs"
        with svc.pool.connection() as c:
            c.execute("UPDATE runs SET lease_owner='intruder' WHERE status='running'")

    svc.composer.behaviour.hook = takeover
    svc.executor.execute_next()
    row = svc.row(r.json()["ticket_id"])
    assert (row["status"], row["lease_owner"], row["answer"], row["failure_code"]) == ("running", "intruder", None, None)


def test_a_composition_for_the_wrong_tenant_is_refused_before_pin_and_model(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    svc.configs.publish(make_config("tenant-b", 1))
    h, r = new(svc, "tenant-a")
    original = svc.composer.compose
    svc.composer.compose = lambda tenant, profile: original("tenant-b", profile)  # a confused composer
    svc.executor.execute_next()
    got = get(svc.app, h, r.json()["ticket_id"]).json()
    assert got["failure"] == {"code": "tenant_mismatch"} and svc.client.calls == 0
    assert svc.row(r.json()["ticket_id"])["config_version"] is None


def test_cross_tenant_ticket_reads_stay_404_after_execution(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    svc.configs.publish(make_config("tenant-b", 1))
    ha, ra = new(svc, "tenant-a")
    hb = svc.headers("tenant-b")
    svc.executor.execute_next()
    assert get(svc.app, hb, ra.json()["ticket_id"]).status_code == 404
    assert get(svc.app, ha, ra.json()["ticket_id"]).status_code == 200


# --------------------------------------------------------------------------- concurrency (T3-PG)


@pytest.mark.parametrize("round_", range(3))
def test_sixty_runs_three_tenants_six_executors_each_run_executes_once_in_its_own_tenant(svc, round_):
    tenants = ["tenant-a", "tenant-b", "tenant-c"]
    versions = {}
    for n, t in enumerate(tenants, start=1):
        svc.configs.publish(make_config(t, n))  # distinct version per tenant: a crossed pin is visible
        versions[t] = n
    owner = {}
    headers = {t: svc.headers(t) for t in tenants}
    for i in range(60):
        t = tenants[i % 3]
        owner[post(svc.app, headers[t], {**BODY, "message": f"m{i}"}, key=f"c-{round_}-{i:04d}").json()["ticket_id"]] = t
    seen, errors, lock, barrier = [], [], threading.Lock(), threading.Barrier(6)

    def observe(composition, request):
        with lock:
            seen.append((composition.tenant_id, request.ticket.ticket_id, threading.get_ident()))

    svc.composer.behaviour.hook = observe

    def worker(n):
        ex = MinimalRunExecutor(svc.store, svc.composer, svc.client, lease_owner=f"w{n}")
        barrier.wait()
        try:
            while ex.execute_next():
                pass
        except Exception as exc:  # an executor that raises is a protocol failure, not "fewer workers"
            with lock:
                errors.append(type(exc).__name__)

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    [t.start() for t in ts]
    [t.join(90) for t in ts]
    assert not any(t.is_alive() for t in ts)
    assert errors == [], errors
    assert len(seen) == 60 and len({tk for _, tk, _ in seen}) == 60, "no run lost or executed twice"
    assert all(owner[tk] == tenant for tenant, tk, _ in seen), "composition tenant == ticket's tenant"
    assert svc.client.calls == 60
    with svc.pool.connection() as c:
        rows = c.execute("SELECT r.tenant_id, r.status, r.answer, r.config_version, r.attempt, t.ticket_id "
                         "FROM runs r JOIN tickets t ON t.ticket_id=r.ticket_id").fetchall()
    assert len(rows) == 60
    for r in rows:
        assert r["status"] == "completed" and r["attempt"] == 1
        assert r["tenant_id"] == owner[r["ticket_id"]] and r["config_version"] == versions[r["tenant_id"]]
        assert r["answer"] == f"answer for {r['tenant_id']}/{r['ticket_id']}"  # derived from its own tenant only
