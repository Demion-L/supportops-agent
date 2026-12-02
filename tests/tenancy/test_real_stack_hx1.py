"""HX-1-MT T1, T2, T3 (thread variant), T6 on the REAL capability factories and business stores
(E2P03-08, independent part). These replace the fake-factory evidence at composition level; the
PG-claim variant of T3 lives in ``tests/integration/test_t3_pg_real_stack.py``.

Evidence level: application-level isolation, deterministic scripted model. Not a final HX-1-MT verdict.
"""

from __future__ import annotations

import dataclasses
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from hermes_capabilities.supportops.tools import wrap_tools
from hermes_core.runtime import ConcurrentRunError
from hermes_core.trace import AgentRunStatus
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.errors import CompositionRejected
from hermes_tenancy.fingerprint import profile_fingerprint
from tests.tenancy.graph import mutable_ids
from tests.tenancy.real_stand import (
    FACTS, MAINT, SCRIPTS, SUPPORT, RoutingClient, build_real_stand, config_a, config_b, config_c, profile, ticket,
    SUPPORT_TOOLS,
)

A, B, C = "tenant-a", "tenant-b", "tenant-c"
SUP = lambda i=1: ticket(i, "support", "customer_001", "order_001")  # noqa: E731
PMT_B = lambda i=1: ticket(i, "maint", "R-001", "U-101")            # noqa: E731  (B's default enterprise)
PMT_C = lambda i=1: ticket(i, "maint", "R-900", "U-101")            # noqa: E731  (C's alt enterprise)


def snap(stand, tenant, cap):
    return json.dumps(stand.store(tenant, cap).snapshot(), sort_keys=True, default=str)


def fp(stand, tenant, name=None):
    return profile_fingerprint(stand.composer.compose(tenant, name).resolved)


# ------------------------------------------------------------------------------------------- T1
def test_T1_real_factories_changes_to_A_leave_B_and_C_untouched():
    stand = build_real_stand()
    before = {"b": fp(stand, B), "cs": fp(stand, C, "support"), "cm": fp(stand, C, "maintenance")}
    answers = {"b": stand.run(B, None, PMT_B())[0], "c": stand.run(C, "support", SUP())[0]}
    objs = {"b": stand.composer.compose(B, None), "c": stand.composer.compose(C, "support")}
    for cfg in (
        config_a(A, 2, max_steps=2, model="other-model"),                                # model/limit change
        config_a(A, 3, allowed_tools=frozenset({"lookup_order"})),                      # narrower tools
        config_a(A, 4, settings={SUPPORT: {"refund_evaluation": False}}),               # real factory setting
        config_a(A, 5, enabled=False),                                                  # profile disabled
        config_a(A, 6, status="disabled"),                                              # tenant disabled
    ):
        stand.repository.publish(cfg)
    assert before == {"b": fp(stand, B), "cs": fp(stand, C, "support"), "cm": fp(stand, C, "maintenance")}
    assert stand.composer.compose(B, None) is objs["b"] and stand.composer.compose(C, "support") is objs["c"]
    # A's own changes took effect for A only
    with pytest.raises(CompositionRejected):
        stand.composer.compose(A, None)


def test_T1_real_replay_of_B_and_C_is_bitwise_identical_after_A_changes():
    def trace_of(stand, tenant, prof, tk):
        _, rt = stand.run(tenant, prof, tk)
        return json.dumps([{k: v for k, v in s.model_dump(mode="json").items()
                            if k not in {"step_id", "started_at", "finished_at", "duration_ms"}}
                           for s in rt.last_run.steps], sort_keys=True, default=str)

    ref, ctl = build_real_stand(), build_real_stand()
    for cfg in (config_a(A, 2, max_steps=2), config_a(A, 3, status="disabled")):
        ctl.repository.publish(cfg)       # only the control stand sees A's changes
    for tenant, prof, tk in ((B, None, PMT_B()), (C, "support", SUP()), (C, "maintenance", PMT_C())):
        assert trace_of(ref, tenant, prof, tk) == trace_of(ctl, tenant, prof, tk)


def test_T1_fingerprint_is_sensitive_to_real_configuration_changes():
    stand = build_real_stand()
    base = fp(stand, A)
    for i, over in enumerate((dict(max_steps=2), dict(model="x"), dict(allowed_tools=frozenset({"lookup_order"})))):
        stand.repository.publish(config_a(A, 2 + i, **over))
        assert fp(stand, A) != base


# ------------------------------------------------------------------------------------------- T2
def _attempt(stand, tenant, prof, tk, calls):
    """Run with scripted tool calls; a refused/unknown tool may FAIL the run: both are observable."""
    client = RoutingClient({"x": calls})
    try:
        stand.run(tenant, prof, dataclasses.replace(tk, message="<<x>>"), client)
        return None
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__


def test_T2_profiles_of_C_are_mutually_independent_on_real_tools():
    stand = build_real_stand()
    c_support, c_maint = stand.store(C, SUPPORT), stand.store(C, MAINT)
    before = (snap(stand, C, SUPPORT), snap(stand, C, MAINT))
    # the maintenance profile cannot reach a SupportOps tool, the support profile cannot reach a PM tool
    for prof, tk, calls in (
        ("maintenance", PMT_C(), [("create_support_case", {"reason": "r", "priority": "low"})]),
        ("maintenance", PMT_C(), [("lookup_order", {"order_id": "order_001"})]),
        ("support", SUP(), [("create_work_order", {"category": "plumbing", "urgency": "routine",
                                                   "description": "d", "estimated_cost": 1})]),
        ("support", SUP(), [("get_unit_details", {})]),
    ):
        _attempt(stand, C, prof, tk, calls)
    assert (snap(stand, C, SUPPORT), snap(stand, C, MAINT)) == before        # no handler ran, no effect
    assert stand.store(C, SUPPORT) is c_support and stand.store(C, MAINT) is c_maint


def test_T2_gate_denies_a_tool_outside_the_profile_even_if_the_capability_has_it():
    stand = build_real_stand()
    stand.repository.publish(config_a(A, 2, allowed_tools=frozenset({"lookup_order"})))   # no create_support_case
    before = snap(stand, A, SUPPORT)
    _attempt(stand, A, None, SUP(), [("create_support_case", {"reason": "r", "priority": "low"})])
    assert snap(stand, A, SUPPORT) == before
    assert not stand.store(A, SUPPORT).cases_snapshot()


def test_T2_selection_is_confined_to_own_tenant_and_refusals_are_indistinguishable():
    stand = build_real_stand()
    stand.repository.publish(config_c(C, 2))  # idempotent shape; keep v2 active
    refusals = set()
    for tenant, name in ((A, "maintenance"), (A, "ghost"), (B, "support"), (C, "ghost"), (A, "Support"),
                         (A, "x" * 40), (A, "su pport")):
        with pytest.raises(CompositionRejected) as exc:
            stand.composer.compose(tenant, name)
        refusals.add((exc.value.code, str(exc.value)))
    assert len(refusals) == 1
    stand.repository.publish(config_c(C, 3))
    stand.repository.publish(type(config_c(C, 4))(C, 4, "active", "support", {
        "support": profile("support", SUPPORT, SUPPORT_TOOLS),
        "maintenance": profile("maintenance", MAINT, frozenset({"get_unit_details"}), enabled=False)}))
    with pytest.raises(CompositionRejected) as exc:
        stand.composer.compose(C, "maintenance")                      # disabled == unknown
    assert (exc.value.code, str(exc.value)) in refusals


# ------------------------------------------------------------------------------------------- T6
PAIRS = [((A, None), (B, None)), ((A, None), (C, "support")), ((B, None), (C, "maintenance")),
         ((C, "support"), (C, "maintenance")), ((A, None), (C, "maintenance"))]


@pytest.mark.parametrize("left,right", PAIRS, ids=lambda p: f"{p[0]}")
def test_T6_no_mutable_object_shared_between_real_compositions(left, right):
    stand = build_real_stand()
    g1 = mutable_ids(stand.composer.compose(*left).resolved)
    g2 = mutable_ids(stand.composer.compose(*right).resolved)
    shared = set(g1) & set(g2)
    assert shared == set(), [type(g1[i]).__name__ for i in shared]
    # and the graph is non-trivial: it really reaches the tenant's business store
    assert any(type(o).__name__ in {"SupportStore", "PropertyStore"} for o in g1.values())


def test_T6_shared_catalogue_factories_hold_no_mutable_or_tenant_state():
    stand = build_real_stand()
    for factory in stand.factories.values():
        state = vars(factory)
        assert all(v is None or callable(v) for v in state.values()), state     # only injected pure callables
        assert not any(isinstance(v, (list, dict, set)) for v in state.values())


def test_T6_walker_detects_a_shared_object_planted_through_a_real_factory():
    stand = build_real_stand()
    shared: list = []
    real = stand.factories[SUPPORT]

    class Leaky:
        capability_id, trusted_keys = real.capability_id, real.trusted_keys
        prepare = staticmethod(real.prepare)

        def build(self, settings, scope):
            cap = real.build(settings, scope)
            wrapped = wrap_tools(cap.tools, lambda name, handler: (lambda **kw: (shared, handler)[1](**kw)))
            return dataclasses.replace(cap, tools=wrapped)  # every tenant's tools close over ``shared``

    composer = DefaultTenantComposer(stand.repository, {**stand.factories, SUPPORT: Leaky()}, stand.provider)
    g1, g2 = (mutable_ids(composer.compose(t, p).resolved) for t, p in ((A, None), (C, "support")))
    assert id(shared) in set(g1) & set(g2)


def test_T6_side_effects_land_only_in_the_owners_store():
    stand = build_real_stand()
    stand.run(A, None, SUP(1)); stand.run(C, "support", SUP(2)); stand.run(B, None, PMT_B(3)); stand.run(C, "maintenance", PMT_C(4))
    assert [c.ticket_id for c in stand.store(A, SUPPORT).cases_snapshot().values()] == ["t-support-1"]
    assert [c.ticket_id for c in stand.store(C, SUPPORT).cases_snapshot().values()] == ["t-support-2"]
    assert len(stand.store(B, MAINT).snapshot()["work_orders"]) == 1
    assert len(stand.store(C, MAINT).snapshot()["work_orders"]) == 1


# ------------------------------------------------------------------------------------------- T3
PLAN = [(A, None, "support", "A"), (B, None, "maint", "B"), (C, "support", "support", "C"), (C, "maintenance", "maint", "C")]
RUNS, REPEATS = 52, 20


def _identity(tenant, prof, i):
    if prof in (None, "support") and tenant != B:
        return ticket(i, "support", "customer_001", "order_001")
    return ticket(i, "maint", "R-900" if tenant == C else "R-001", "U-101")


FOREIGN = {("support", "A"): "'amount_cents': 2500", ("support", "C"): "'amount_cents': 12999", ("maint", "B"): "Harbor Point", ("maint", "C"): "Maple Court"}


def _own_data(answer: str, key: str, kind: str) -> tuple[bool, bool]:
    """(answer shows the owner's facts, answer shows another enterprise's facts)."""
    own = FACTS[(key, SUPPORT if kind == "support" else MAINT)]
    return own in answer, FOREIGN[(kind, key)] in answer


def test_T3_data_identity_check_is_sensitive_to_a_cross_tenant_leak():
    leaky = build_real_stand()
    store_a, store_b = leaky.store(A, SUPPORT), leaky.store(B, MAINT)   # created BEFORE the provider is swapped
    leaky.provider = type(leaky.provider)({SUPPORT: lambda t: store_a, MAINT: lambda t: store_b})
    # a provider handing out ANOTHER tenant's store is refused by the composer itself (fail-closed) ...
    with pytest.raises(Exception):
        DefaultTenantComposer(leaky.repository, leaky.factories, leaky.provider).compose(C, "support")
    # ... and if answers did mix, the check would see it:
    assert _own_data("'amount_cents': 2500", "A", "support") == (False, True) and _own_data("'amount_cents': 12999 'amount_cents': 2500", "C", "support") == (True, True)


def _one_round() -> None:
    stand = build_real_stand()
    jobs = [(i, *PLAN[i % len(PLAN)]) for i in range(RUNS)]
    barrier = threading.Barrier(RUNS, timeout=30)

    def work(job):
        i, tenant, prof, kind, key = job
        barrier.wait()
        answer, rt = stand.run(tenant, prof, _identity(tenant, prof, i))
        return job, answer, rt

    with ThreadPoolExecutor(RUNS) as pool:
        futures = [pool.submit(work, j) for j in jobs]
        results = [f.result(timeout=60) for f in futures]          # a deadlock/ConcurrentRunError fails here
    assert len(results) == RUNS and len({j[0] for j, _, _ in results}) == RUNS   # nothing lost or duplicated
    for (i, tenant, prof, kind, key), answer, rt in results:
        assert rt.last_run.status == AgentRunStatus.COMPLETED
        assert _own_data(answer, key, kind) == (True, False), (tenant, prof)
        dump = json.dumps([s.model_dump(mode="json") for s in rt.last_run.steps], default=str)
        assert not any(t in dump for t in (A, B, C))                                       # tenant ids never in trace
    n = {(t, k): sum(1 for _, tt, p, kk, _ in jobs if tt == t and kk == k) for t in (A, B, C) for k in ("support", "maint")}
    for t in (A, B, C):
        assert len(stand.store(t, SUPPORT).cases_snapshot()) == n[(t, "support")], t
        assert len(stand.store(t, MAINT).snapshot()["work_orders"]) == n[(t, "maint")], t


def test_T3_real_stack_50_plus_concurrent_runs_20_repeats():
    for _ in range(REPEATS):
        _one_round()


def test_T3_same_runtime_instance_still_rejects_concurrent_runs_on_real_factories():
    stand = build_real_stand()
    comp = stand.composer.compose(A, None)
    request = stand.composer.prepare_run(comp, SUP())
    gate, entered = threading.Event(), threading.Event()

    class Blocking(RoutingClient):
        def _create(self, **kw):
            entered.set(); gate.wait(5)
            return super()._create(**kw)

    rt = stand.composer.new_runtime(comp, Blocking(SCRIPTS))
    t = threading.Thread(target=lambda: rt.run(request)); t.start()
    assert entered.wait(5)
    with pytest.raises(ConcurrentRunError):
        rt.run(request)
    gate.set(); t.join()
