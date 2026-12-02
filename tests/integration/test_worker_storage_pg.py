"""Worker behaviour when PostgreSQL goes away, in process (so the failure can be injected precisely)."""

from __future__ import annotations

import pytest
from test_tickets_post_pg import BODY, get, post
from tests.c2_support import make_config
from tests.c2_support.pg import new, svc  # noqa: F401 (fixture)

from hermes_service.db.errors import StorageUnavailable
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.execution.worker import IDLE, STOPPED, STORAGE_ERROR, RunWorker
from hermes_service.repositories.run_store import PgRunStore

pytestmark = pytest.mark.postgres


def observer_pool(make_pool, database):
    return make_pool(database)  # an independent pool: still works when the service pool is closed


def test_database_lost_mid_run_leaves_the_run_running_never_completed_and_the_worker_stops_cleanly(svc, make_pool, database):
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")
    svc.composer.behaviour.hook = lambda composition, request: svc.pool.close()  # the database "disappears"
    result = RunWorker(svc.executor).drain()
    assert (result.executed, result.reason) == (1, STORAGE_ERROR)  # next claim fails: drain reports it
    with observer_pool(make_pool, database).connection() as c:
        row = c.execute("SELECT status, answer, failure_code, attempt, lease_owner FROM runs").fetchone()
    assert (row["status"], row["answer"], row["failure_code"], row["attempt"]) == ("running", None, None, 1)


def test_claim_outage_is_retried_by_serve_and_loses_no_run(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")

    class Flaky:
        def __init__(self, real):
            self.real, self.fail = real, 3

        def claim_next(self, **kw):
            if self.fail:
                self.fail -= 1
                raise StorageUnavailable()
            return self.real.claim_next(**kw)

        def __getattr__(self, name):
            return getattr(self.real, name)

    ex = MinimalRunExecutor(Flaky(PgRunStore(svc.pool)), svc.composer, svc.client, lease_owner="w-flaky")
    sleeps = []
    w = RunWorker(ex, poll_interval=0.01, max_backoff=0.05)
    w._sleep = lambda s: sleeps.append(s) or (len(sleeps) > 6 and (w.stop.set() or True))
    result = w.serve()
    assert result.storage_errors == 3 and result.executed == 1 and result.reason == STOPPED
    assert get(svc.app, h, r.json()["ticket_id"]).json()["status"] == "completed"


def test_drain_with_the_database_down_at_claim_time_reports_storage_error(svc):
    svc.pool.close()
    result = RunWorker(svc.executor).drain()
    assert (result.executed, result.reason) == (0, STORAGE_ERROR)


def test_two_executors_on_one_database_never_run_the_same_ticket_twice(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    h, r = new(svc, "tenant-a")
    a = MinimalRunExecutor(svc.store, svc.composer, svc.client, lease_owner="w-a")
    b = MinimalRunExecutor(svc.store, svc.composer, svc.client, lease_owner="w-b")
    assert [a.execute_next(), b.execute_next()] == [True, False]
    assert svc.client.calls == 1  # the model ran once
    assert RunWorker(a).drain().reason == IDLE
