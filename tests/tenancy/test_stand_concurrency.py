"""HX-1-MT T3 stand (fake-factory edition): >=50 concurrent runs, 3 tenants, mixed profiles, 20
repeats, barrier start. The stand is ready for Claude 3's real factories (G2); the final T3
verdict is E2P03-08 and stays an xfail in the skeleton until then."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from hermes_core.runtime import ConcurrentRunError
from tests.tenancy.stand import (
    MAINT_CALLS, SUPPORT_CALLS, TENANT_A, TENANT_B, TENANT_C, TICKET, build_stand, run_ticket,
)

# (tenant, profile, capability, calls, marker)
PLAN = [
    (TENANT_A, None, "fake_support", SUPPORT_CALLS, "order"),
    (TENANT_B, None, "fake_maintenance", MAINT_CALLS, "unit"),
    (TENANT_C, "support", "fake_support", SUPPORT_CALLS, "order"),
    (TENANT_C, "maintenance", "fake_maintenance", MAINT_CALLS, "unit"),
]
RUNS, REPEATS = 52, 20


def _one_round():
    stand = build_stand()
    jobs = [PLAN[i % len(PLAN)] for i in range(RUNS)]
    barrier = threading.Barrier(RUNS)

    def work(job):
        tenant, profile, cap, calls, _ = job
        barrier.wait()
        return job, run_ticket(stand, tenant, profile, TICKET, calls)[0]

    with ThreadPoolExecutor(RUNS) as pool:
        results = list(pool.map(work, jobs))  # any exception (incl. ConcurrentRunError) propagates

    assert len(results) == RUNS
    for (tenant, _p, _cap, _calls, _m), answer in results:
        assert f"-{tenant}" in answer                               # derived from own data
        assert not any(f"-{o}" in answer for o in (TENANT_A, TENANT_B, TENANT_C) if o != tenant)
    expected: dict[tuple[str, str], int] = {}
    for tenant, _p, cap, _c, _m in jobs:
        expected[(tenant, cap)] = expected.get((tenant, cap), 0) + 1
    for tenant in (TENANT_A, TENANT_B, TENANT_C):
        for cap in ("fake_support", "fake_maintenance"):
            store = stand.store(tenant, cap)
            n = expected.get((tenant, cap), 0)
            assert len(store.effects) == n                          # nothing lost, nothing doubled
            assert len(store.observations) == 2 * n                 # lookup + create per run
            assert all(t == s == tenant for t, s in store.observations)  # no cross-tenant observation


def test_T3_stand_50_plus_concurrent_runs_20_repeats_no_cross_tenant_observation():
    for _ in range(REPEATS):
        _one_round()


def test_one_runtime_instance_still_rejects_concurrent_runs():
    # ConcurrentRunError is the *same-instance* guard; distinct per-run instances never raise it.
    stand = build_stand()
    comp = stand.composer.compose(TENANT_A, None)
    request = stand.composer.prepare_run(comp, TICKET)
    gate, entered = threading.Event(), threading.Event()

    class Blocking:
        def __init__(self):
            from types import SimpleNamespace
            self.responses = SimpleNamespace(create=self.create)

        def create(self, **kw):
            from types import SimpleNamespace
            entered.set(); gate.wait(5)
            return SimpleNamespace(id="r", output=[], output_text="x",
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=1, total_tokens=2))

    runtime = stand.composer.new_runtime(comp, Blocking())
    t = threading.Thread(target=lambda: runtime.run(request)); t.start()
    assert entered.wait(5)
    with pytest.raises(ConcurrentRunError):
        runtime.run(request)
    gate.set(); t.join()
