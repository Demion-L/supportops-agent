"""The worker as an operating-system process against real PostgreSQL, Demo Mode (fake model).

Real pieces: ``python -m hermes_demo.worker`` subprocesses, ``PgRunStore``, ``PgTenantConfigRepository``,
``DefaultTenantComposer``, the real SupportOps / Property Maintenance factories and tenant stores. Only the
model is fake (``DemoClient``: no network, no cost). The DSN reaches the child only through its environment.

Proved here: operation (start / drain / serve / stop), concurrent instances, behaviour with no work, an
outdated schema, an unavailable database and a crashed predecessor. Not proved and not claimed: exactly-once
external effects (there are none in Phase 03), recovery of a crashed run (no reclaim), fairness, isolation
below the application level (no RLS, one DB role).
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_tickets_post_pg import get, post
from tests.c2_support.pg import svc  # noqa: F401 (fixture)

from hermes_demo.assembly import DEMO_A, DEMO_B, DEMO_C, demo_configs
from hermes_service.repositories.run_store import PgRunStore

pytestmark = pytest.mark.postgres

ROOT = Path(__file__).resolve().parents[2]
SUPPORT = {"customer_id": "customer_001", "message": "Where is order_001? It arrived damaged", "order_id": "order_001"}
MAINT = {"customer_id": "R-001", "message": "The tap is dripping", "order_id": "U-101"}


def run_worker(dsn, *args, env_extra=None, timeout=60):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HERMES_DATABASE_URL": dsn}
    for k in ("HERMES_DEMO_MODE", "SUPPORTOPS_DEMO_MODE", "SUPPORTOPS_DATABASE_URL"):
        env.pop(k, None)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "hermes_demo.worker", *args], env=env, cwd=ROOT,
                          capture_output=True, text=True, timeout=timeout)


def executed_of(proc):
    m = re.search(r"executed=(\d+) reason=(\w+)", proc.stderr)
    assert m, proc.stderr
    return int(m.group(1)), m.group(2)


@pytest.fixture
def ops(svc, database):  # noqa: F811
    for c in demo_configs():
        svc.configs.publish(c)
    svc.dsn = database
    return svc


def submit(ops, tenant, body, key, profile=None):
    h = ops.headers(tenant)
    r = post(ops.app, h, dict(body, **({"profile": profile} if profile else {})), key=key)
    assert r.status_code == 202, r.text
    return h, r.json()["ticket_id"]


def rows(ops):
    with ops.pool.connection() as c:
        return c.execute("SELECT r.*, t.message FROM runs r JOIN tickets t USING (ticket_id) ORDER BY r.created_at").fetchall()


# ------------------------------------------------------------------------------ end to end


def test_drain_executes_accepted_tickets_of_independent_tenants_end_to_end(ops):
    ha, ta = submit(ops, DEMO_A, SUPPORT, "e2e-a-0001")
    hb, tb = submit(ops, DEMO_B, MAINT, "e2e-b-0001")
    hc, tc = submit(ops, DEMO_C, SUPPORT, "e2e-c-0001", profile="support")
    hm, tm = submit(ops, DEMO_C, dict(MAINT, customer_id="R-900"), "e2e-c-0002", profile="maintenance")
    proc = run_worker(ops.dsn, "--drain")
    assert proc.returncode == 0 and executed_of(proc) == (4, "idle"), proc.stderr
    assert ops.dsn not in proc.stderr + proc.stdout

    got = {k: get(ops.app, h, t).json() for k, (h, t) in
           {"a": (ha, ta), "b": (hb, tb), "c": (hc, tc), "m": (hm, tm)}.items()}
    assert all(g["status"] == "completed" and g["answer"] for g in got.values()), got
    # same message and same order id, different tenants -> each answer is derived from its OWN tenant's data
    assert "'status': 'delivered'" in got["a"]["answer"] and "'status': 'paid'" in got["c"]["answer"]
    assert "Maple Court" in got["b"]["answer"] and "Harbor Point" not in got["b"]["answer"]
    assert "Harbor Point" in got["m"]["answer"] and "Maple Court" not in got["m"]["answer"]  # demo-c: alternative seed
    for r in rows(ops):
        assert (r["status"], r["attempt"], r["config_version"]) == ("completed", 1, 1)
        assert r["lease_owner"] is None and r["lease_until"] is None and r["finished_at"] is not None
    assert {r["execution_profile"] for r in rows(ops)} == {"support", "maintenance"}


def test_no_accepted_tasks_is_a_clean_exit_and_writes_nothing(ops):
    proc = run_worker(ops.dsn, "--drain")
    assert proc.returncode == 0 and executed_of(proc) == (0, "idle")
    assert rows(ops) == []


def test_once_and_max_runs_bound_the_work(ops):
    for i in range(3):
        submit(ops, DEMO_A, SUPPORT, f"bounded-{i:04d}")
    assert executed_of(run_worker(ops.dsn, "--once")) == (1, "max_runs")
    assert executed_of(run_worker(ops.dsn, "--drain", "--max-runs", "1")) == (1, "max_runs")
    assert sorted(r["status"] for r in rows(ops)) == ["accepted", "completed", "completed"]
    assert executed_of(run_worker(ops.dsn, "--drain")) == (1, "idle")


def test_fail_closed_tenants_end_failed_with_a_closed_code_and_never_completed(ops):
    h1, t1 = submit(ops, "demo-nobody", SUPPORT, "fc-none-0001")   # registered on first write, no configuration
    h2, t2 = submit(ops, DEMO_A, SUPPORT, "fc-ok-000001")
    proc = run_worker(ops.dsn, "--drain")
    assert executed_of(proc) == (2, "idle")
    bad, good = get(ops.app, h1, t1).json(), get(ops.app, h2, t2).json()
    assert bad["status"] == "failed" and bad["failure"] == {"code": "tenant_config_missing"} and "answer" not in bad
    assert good["status"] == "completed"


# ------------------------------------------------------------------------------ concurrency


def test_three_concurrent_workers_execute_every_run_exactly_once_in_its_own_tenant(ops):
    tenants = [DEMO_A, DEMO_B, DEMO_C]
    bodies = {DEMO_A: SUPPORT, DEMO_B: MAINT, DEMO_C: SUPPORT}
    profiles = {DEMO_C: "support"}
    owner = {}
    for i in range(36):
        t = tenants[i % 3]
        owner[submit(ops, t, bodies[t], f"conc-{i:04d}", profiles.get(t))[1]] = t
    procs = [subprocess.Popen([sys.executable, "-m", "hermes_demo.worker", "--drain"], cwd=ROOT,
                              env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "HERMES_DATABASE_URL": ops.dsn},
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(3)]
    outs = [p.communicate(timeout=120) for p in procs]
    assert [p.returncode for p in procs] == [0, 0, 0], [o[1][-300:] for o in outs]
    counts = [executed_of(subprocess.CompletedProcess([], 0, o[0], o[1]))[0] for o in outs]
    assert sum(counts) == 36, counts  # every run executed by exactly one worker
    rs = rows(ops)
    assert len(rs) == 36
    for r in rs:
        assert (r["status"], r["attempt"], r["config_version"]) == ("completed", 1, 1)
        assert r["tenant_id"] == owner[r["ticket_id"]]
        assert r["answer"].startswith(("Demo answer:", "This is a routine repair")) and r["lease_owner"] is None


# ------------------------------------------------------------------------------ operation


def test_serve_picks_up_work_that_arrives_later_and_stops_gracefully_on_sigterm(ops):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HERMES_DATABASE_URL": ops.dsn}
    p = subprocess.Popen([sys.executable, "-m", "hermes_demo.worker", "--poll-interval", "0.2"], cwd=ROOT,
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        time.sleep(1.5)  # idle: nothing to do, still alive
        assert p.poll() is None
        h, t = submit(ops, DEMO_A, SUPPORT, "serve-late-01")
        deadline = time.time() + 20
        while time.time() < deadline and get(ops.app, h, t).json()["status"] != "completed":
            time.sleep(0.2)
        assert get(ops.app, h, t).json()["status"] == "completed"
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=20)
    finally:
        if p.poll() is None:
            p.kill()
    assert p.returncode == 0 and executed_of(subprocess.CompletedProcess([], 0, out, err)) == (1, "stopped")


def test_a_run_left_running_by_a_dead_worker_is_never_reclaimed_or_completed(ops):
    h, t = submit(ops, DEMO_A, SUPPORT, "crash-0000001")
    dead = PgRunStore(ops.pool).claim_next(lease_owner="dead-worker.1", lease_seconds=1)  # then "kill -9"
    assert dead is not None
    with ops.pool.connection() as c:
        c.execute("UPDATE runs SET lease_until = now() - interval '1 day'")  # lease long expired
    proc = run_worker(ops.dsn, "--drain")
    assert proc.returncode == 0 and executed_of(proc) == (0, "idle")
    r = rows(ops)[0]
    assert (r["status"], r["lease_owner"], r["attempt"], r["answer"]) == ("running", "dead-worker.1", 1, None)
    assert get(ops.app, h, t).json()["status"] == "running"  # visible to the client as not finished


# ------------------------------------------------------------------------------ refusals


def test_an_outdated_schema_is_refused_before_anything_is_claimed(database):
    from hermes_service.db.migrate import migrate
    from hermes_service.db.pool import DatabasePool, DatabaseSettings
    from pydantic import SecretStr
    import tempfile, shutil
    from hermes_service.db.migrate import DEFAULT_MIGRATIONS_DIR

    pool = DatabasePool(DatabaseSettings(dsn=SecretStr(database)))
    pool.open()
    try:
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(DEFAULT_MIGRATIONS_DIR / "0001_initial.sql", d)
            migrate(pool, Path(d))
    finally:
        pool.close()
    proc = run_worker(database, "--drain")
    assert proc.returncode == 2 and "behind" in proc.stderr and database not in proc.stderr


def test_an_empty_database_is_refused_as_outdated(database):
    assert run_worker(database, "--drain").returncode == 2


@pytest.mark.parametrize("env_extra", [{"HERMES_DEMO_MODE": "false"}, {"HERMES_DATABASE_URL": ""}])
def test_configuration_errors_exit_2_without_echoing_values(ops, env_extra):
    proc = run_worker(ops.dsn, "--drain", env_extra=env_extra)
    assert proc.returncode == 2 and ops.dsn not in proc.stderr + proc.stdout


def test_an_unavailable_database_at_start_exits_3_and_leaks_nothing():
    dsn = "host=/nonexistent-dir-for-hermes user=u password=SECRET-PW dbname=x connect_timeout=2"
    proc = run_worker(dsn, "--drain", timeout=60)
    assert proc.returncode == 3 and "SECRET-PW" not in proc.stderr + proc.stdout


def test_invalid_arguments_are_rejected(ops):
    assert run_worker(ops.dsn, "--max-runs", "0").returncode == 2
    assert run_worker(ops.dsn, "--drain", "--once").returncode == 2  # argparse: mutually exclusive
