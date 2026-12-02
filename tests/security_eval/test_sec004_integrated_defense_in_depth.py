"""Defence-in-depth probes: defects that ANOTHER layer contains.

These are not detection controls (the targeted property is not violated because a second mechanism
stops the defect before it matters), so they must not be counted as evidence that a check can detect
the property. They document, with executable evidence, which independent layers stand behind each
guard, and that removing one layer does not by itself open a cross-tenant path.
"""

import json
import threading

import pytest

from tests.security_eval import checks_integrated as ci
from tests.security_eval.controls import HITS, reset_hits
from tests.security_eval.controls_integrated import INTEGRATED_CONTROLS, claim_lock_removed
from tests.security_eval.integrated import PM_BODY, SUPPORT_BODY, IntegratedRig, RoutingClient
from tests.security_eval.rig import MAINTENANCE, SUPPORT, TENANT_A, TENANT_B, TENANT_C, Ticket, tool_call

pytestmark = pytest.mark.postgres


def test_claim_without_lock_is_contained_by_the_database_attempt_bound(pool):
    rig = IntegratedRig(pool)
    client = RoutingClient(ci._SCRIPTS)
    jobs = []
    for i in range(24):
        kind, tenant, profile, body = ci._KINDS[i % 4]
        jobs.append((kind, tenant, rig.submit(tenant, body, profile=profile, tag=kind)))
    reset_hits("claim_lock_removed")
    reset_hits("claim_lock_removed:storage_error")
    barrier = threading.Barrier(ci.CLAIM_WORKERS)

    def worker(n):
        ex = rig.executor(client, owner=f"w-probe-{n}")
        barrier.wait()
        try:
            while ex.execute_next():
                pass
        except Exception:  # noqa: BLE001 - a refused claim surfaces as a storage error in that worker
            pass

    with claim_lock_removed():
        ts = [threading.Thread(target=worker, args=(n,)) for n in range(ci.CLAIM_WORKERS)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    # contained: the same run was never claimed twice, so no run reached the model twice
    assert HITS.get("claim_lock_removed", 0) == 0
    assert HITS.get("claim_lock_removed:storage_error", 0) > 0  # the database refused the 2nd claim
    first = [r for r in client.requests if not r.get("previous_response_id")]
    assert len(first) <= len(jobs)  # no run reached the model twice under the defect
    # with the defect removed the remaining runs complete exactly once
    rig.drain(client)
    for _, _, tid in jobs:
        row = rig.row(tid)
        assert (row["status"], row["attempt"]) == ("completed", 1)
    assert len([r for r in client.requests if not r.get("previous_response_id")]) == len(jobs)


def test_configuration_lookup_confusion_fails_closed_without_foreign_effects(pool):
    rig = IntegratedRig(pool)
    tid = rig.submit(TENANT_B, PM_BODY, tag="b")        # accepted before the defect
    snaps = rig.all_snapshots()
    scripts = RoutingClient(ci._SCRIPTS)
    reset_hits("config_lookup_ignores_tenant")
    with INTEGRATED_CONTROLS["config_lookup_ignores_tenant"]():
        rig.drain(scripts)
        refused = rig.post(TENANT_B, PM_BODY)           # creating a new ticket hits the same lookup
    assert HITS.get("config_lookup_ignores_tenant", 0) > 0     # a foreign document reached the decoder
    got = ci._status(rig, TENANT_B, tid)
    assert (got["status"], got["failure"]["code"]) == ("failed", "composition_error")
    assert scripts.requests == [] and rig.all_snapshots() == snaps and rig.row(tid)["config_version"] is None
    assert refused.status_code == 500 and "tenant" not in json.dumps(refused.json())


def test_runtime_tenant_guard_removed_is_still_stopped_at_the_data_boundary(pool):
    rig = IntegratedRig(pool)
    comp = rig.compose(TENANT_A, "support")
    snaps = rig.all_snapshots()
    reset_hits("tenant_bound_runtime_unchecked")
    runtime = rig.runtime(comp, [tool_call("create_support_case", reason="r", priority="low")])
    with INTEGRATED_CONTROLS["tenant_bound_runtime_unchecked"]():
        runtime.run(rig.request(comp, Ticket("T-1", "customer_001"), trusted_tenant=TENANT_C))
    assert HITS.get("tenant_bound_runtime_unchecked", 0) > 0     # the layer under test is really gone
    assert rig.all_snapshots() == snaps                           # ...yet nothing was written anywhere
    assert runtime.last_run is not None                           # the run DID start (model was called)
    assert any(s.error for s in runtime.last_run.steps if s.step_type.value == "tool_execution")


def test_executor_guards_do_not_depend_on_the_runtime_guard(pool):
    """Removing the runtime guard must not remove the executor's: independent layers."""

    rig = IntegratedRig(pool)
    scripts = RoutingClient({"danger": [("create_support_case", {"reason": "r", "priority": "low"})]})
    tid = rig.submit(TENANT_A, SUPPORT_BODY, profile="support", tag="danger")
    snaps = rig.all_snapshots()
    with INTEGRATED_CONTROLS["tenant_bound_runtime_unchecked"]():
        rig.drain(scripts, composer=ci.HostileComposer(rig.composer, tenant=TENANT_C))
    got = ci._status(rig, TENANT_A, tid)
    assert (got["status"], got["failure"]["code"]) == ("failed", "tenant_mismatch")
    assert scripts.requests == [] and rig.all_snapshots() == snaps
    _ = (SUPPORT, MAINTENANCE)
