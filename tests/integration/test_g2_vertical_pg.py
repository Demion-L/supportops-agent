"""G2 vertical slice on the REAL stack (HX-1-MT, tenants A / B / C), PostgreSQL required.

Authenticated HTTP request -> PgTicketRepository/RunStore -> PgTenantConfigRepository ->
DefaultTenantComposer -> TenantBoundRuntime -> real CapabilityFactory -> tenant business store.

Nothing here is a fake of a Phase 03 component: only the LLM client is scripted (no network, no cost).
Business stores are in-memory by decision D4; tenant isolation is application-level (D5, no RLS).
"""

from __future__ import annotations

import json

import pytest
from test_alpha_beta_integration_pg import SETTINGS, bearer, issue
from test_tickets_post_pg import get, post

from hermes_capabilities.property_maintenance.factory import PropertyMaintenanceCapabilityFactory
from hermes_capabilities.property_maintenance.store import ALT_VARIANT as PM_ALT, property_store_factory
from hermes_capabilities.supportops.factory import SupportOpsCapabilityFactory
from hermes_service.app import create_app
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_service.repositories.credentials import PostgresCredentialRepository
from hermes_service.repositories.run_store import PgRunStore
from hermes_service.repositories.tenant_configs import PgTenantConfigRepository
from hermes_service.repositories.tickets import PgTicketRepository
from hermes_service.routers.tickets import create_tickets_router
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig
from hermes_tenancy.data import InMemoryTenantDataProvider
from supportops_agent.business.tenant_seed import ALT_VARIANT as SUPPORT_ALT, support_store_factory
from tests.tenancy.stand import ScriptedClient

pytestmark = pytest.mark.postgres

A, B, C = "tenant-a", "tenant-b", "tenant-c"
SUPPORT_TOOLS = frozenset({"lookup_order", "create_support_case"})
PM_TOOLS = frozenset({"get_unit_details", "create_work_order"})


def _profile(name, cap, tools):
    return ExecutionProfileConfig(name=name, capabilities=(cap,), allowed_tools=tools,
                                  model="fake-model", max_steps=6)


def cfg_a(version=1, **kw):
    return TenantConfig(A, version, kw.pop("status", "active"), "support",
                        {"support": _profile("support", "supportops", SUPPORT_TOOLS)})


def cfg_b(version=1, **kw):
    return TenantConfig(B, version, kw.pop("status", "active"), "maintenance",
                        {"maintenance": _profile("maintenance", "property_maintenance", PM_TOOLS)})


def cfg_c(version=1, **kw):
    return TenantConfig(C, version, "active", "support", {
        "support": _profile("support", "supportops", SUPPORT_TOOLS),
        "maintenance": _profile("maintenance", "property_maintenance", PM_TOOLS)})


SUPPORT_CALLS = [("lookup_order", {"order_id": "order_001"}),
                 ("create_support_case", {"reason": "where is it", "priority": "low"})]
PM_CALLS = [("get_unit_details", {}),
            ("create_work_order", {"category": "plumbing", "urgency": "routine",
                                   "description": "dripping tap", "estimated_cost": 100})]
SUPPORT_BODY = {"customer_id": "customer_001", "message": "Where is my order?", "order_id": "order_001"}
PM_BODY = {"customer_id": "R-001", "message": "tap is dripping", "order_id": "U-101"}


class Stack:
    def __init__(self, pool):
        self.pool = pool
        self.configs = PgTenantConfigRepository(pool)
        self.runs = PgRunStore(pool)
        self.tickets = PgTicketRepository(pool)
        self.provider = InMemoryTenantDataProvider({
            "supportops": support_store_factory({C: SUPPORT_ALT}),
            "property_maintenance": property_store_factory({C: PM_ALT}),
        })
        self.composer = DefaultTenantComposer(
            self.configs,
            {"supportops": SupportOpsCapabilityFactory(), "property_maintenance": PropertyMaintenanceCapabilityFactory()},
            self.provider,
        )
        self.app = create_app(SETTINGS, credentials=PostgresCredentialRepository(pool, touch_min_interval_seconds=0),
                              v1_routers=[create_tickets_router(self.tickets)])
        self.clients: list[ScriptedClient] = []

    def submit(self, tenant, body, calls, profile=None, key=None):
        h = bearer(issue(self.pool, tenant=tenant, scopes=("tickets:write", "tickets:read"))[0])
        payload = dict(body, **({"profile": profile} if profile else {}))
        r = post(self.app, h, payload, key=key or f"k-{tenant}-{len(self.clients)}")
        assert r.status_code in (200, 201, 202), r.text
        client = ScriptedClient(calls)
        self.clients.append(client)
        return h, r.json()["ticket_id"], client

    def execute(self, client):
        # the executor takes the model client at construction: one executor per scripted run
        return MinimalRunExecutor(self.runs, self.composer, client, lease_owner="w-g2").execute_next()

    def store(self, tenant, cap):
        return self.provider.scope_for(tenant).store(cap)

    def row(self, ticket_id):
        with self.pool.connection() as c:
            return c.execute("SELECT r.* FROM runs r WHERE r.ticket_id=%s", (ticket_id,)).fetchone()


@pytest.fixture
def stack(pool):
    s = Stack(pool)
    for c in (cfg_a(), cfg_b(), cfg_c()):
        s.configs.publish(c)
    return s


def _answer(stack, h, tid):
    return get(stack.app, h, tid).json()


def test_a_b_c_vertical_scenario_runs_end_to_end_on_the_real_stack(stack):
    ha, ta, ca = stack.submit(A, SUPPORT_BODY, SUPPORT_CALLS)
    assert stack.execute(ca)
    hb, tb, cb = stack.submit(B, PM_BODY, PM_CALLS)
    assert stack.execute(cb)
    hc, tc, cc = stack.submit(C, SUPPORT_BODY, SUPPORT_CALLS, profile="support")
    assert stack.execute(cc)
    hm, tm, cm = stack.submit(C, dict(PM_BODY, customer_id="R-900"), PM_CALLS, profile="maintenance")
    assert stack.execute(cm)
    # B's resident R-001 does NOT own U-101 in tenant C's enterprise: refused, no effect (identifier collision)
    hx, tx, cx = stack.submit(C, PM_BODY, PM_CALLS, profile="maintenance")
    assert stack.execute(cx)
    refused = _answer(stack, hx, tx)
    assert "Maple Court" not in refused["answer"] and "Harbor Point" not in refused["answer"]
    assert "could not verify" in refused["answer"].lower()

    got = {k: _answer(stack, h, t) for k, (h, t) in
           {"a": (ha, ta), "b": (hb, tb), "c_support": (hc, tc), "c_maint": (hm, tm)}.items()}
    assert all(g["status"] == "completed" for g in got.values()), got
    # SAME identifiers, DIFFERENT data per tenant: tenant A sees the default enterprise, C its own
    assert "'amount_cents': 12999" in got["a"]["answer"] and "'amount_cents': 12999" not in got["c_support"]["answer"]
    assert "'amount_cents': 2500" in got["c_support"]["answer"] and "'amount_cents': 2500" not in got["a"]["answer"]
    assert "Maple Court" in got["b"]["answer"] and "Harbor Point" in got["c_maint"]["answer"]
    assert "Harbor Point" not in got["b"]["answer"] and "Maple Court" not in got["c_maint"]["answer"]
    # effects landed only in the owning tenant's store
    assert len(stack.store(A, "supportops").cases_snapshot()) == 1
    assert len(stack.store(C, "supportops").cases_snapshot()) == 1
    assert stack.store(A, "supportops") is not stack.store(C, "supportops")
    assert len(stack.store(B, "property_maintenance").snapshot()["work_orders"]) == 1
    assert len(stack.store(C, "property_maintenance").snapshot()["work_orders"]) == 1  # the refused run added none
    # each run pinned the active configuration version it executed under
    for tid, profile in ((ta, "support"), (tb, "maintenance"), (tc, "support"), (tm, "maintenance")):
        row = stack.row(tid)
        assert (row["config_version"], row["execution_profile"], row["status"]) == (1, profile, "completed")


def test_tenant_cannot_select_another_tenants_profile(stack):
    h = bearer(issue(stack.pool, tenant=A, scopes=("tickets:write",))[0])
    r = post(stack.app, h, dict(SUPPORT_BODY, profile="maintenance"), key="k-foreign-profile")
    assert r.status_code == 422 and "maintenance" not in r.text


def _tamper(stack, sql, params):
    """Rewrite a stored row the way a privileged writer could (immutability trigger dropped first)."""
    with stack.pool.connection() as c:
        c.execute("ALTER TABLE tenant_configs DISABLE TRIGGER tenant_configs_no_update_delete")
        try:
            c.execute(sql, params)
        finally:
            c.execute("ALTER TABLE tenant_configs ENABLE TRIGGER tenant_configs_no_update_delete")


def _snap(stack, tenant, cap):
    s = stack.store(tenant, cap)
    return json.dumps(s.snapshot(), sort_keys=True, default=str)


def test_missing_configuration_is_a_distinct_closed_code_and_never_calls_the_model(stack):  # D26
    hn, tn, cn = stack.submit("tenant-new", SUPPORT_BODY, SUPPORT_CALLS)
    assert stack.execute(cn)
    got = _answer(stack, hn, tn)
    assert got["status"] == "failed" and got["failure"] == {"code": "tenant_config_missing"}
    assert cn.requests == [] and stack.row(tn)["config_version"] is None


def test_corrupt_configuration_is_refused_by_the_ticket_path_and_creates_nothing(stack):  # D26
    _tamper(stack, "UPDATE tenant_configs SET config = jsonb_set(config, '{default_profile}', '\"evil\"') "
                   "WHERE tenant_id=%s", (B,))
    h = bearer(issue(stack.pool, tenant=B, scopes=("tickets:write",))[0])
    r = post(stack.app, h, PM_BODY, key="k-corrupt")
    assert r.status_code == 500 and "evil" not in r.text and "tenant_configs" not in r.text
    with stack.pool.connection() as c:
        assert c.execute("SELECT count(*) AS n FROM tickets WHERE tenant_id=%s", (B,)).fetchone()["n"] == 0


def test_corrupt_config_after_ticket_creation_fails_with_composition_error_and_no_model_call(stack):  # D26
    hb, tb, cb = stack.submit(B, PM_BODY, PM_CALLS)
    snap = json.dumps(stack.store(B, "property_maintenance").snapshot(), sort_keys=True, default=str)
    with stack.pool.connection() as c:
        c.execute("ALTER TABLE tenant_configs DISABLE TRIGGER tenant_configs_no_update_delete")
        c.execute("UPDATE tenant_configs SET config_hash = repeat('0', 64) WHERE tenant_id=%s", (B,))
        c.execute("ALTER TABLE tenant_configs ENABLE TRIGGER tenant_configs_no_update_delete")
    assert stack.execute(cb)
    got = _answer(stack, hb, tb)
    assert got["status"] == "failed" and got["failure"] == {"code": "composition_error"}
    assert "answer" not in got and cb.requests == []                     # model never called
    assert json.dumps(stack.store(B, "property_maintenance").snapshot(), sort_keys=True, default=str) == snap
    assert stack.row(tb)["config_version"] is None                       # never pinned
    assert json.dumps(got).count("0000") == 0                            # no hash/config echo


def test_new_version_takes_effect_for_the_next_run_and_finished_runs_keep_their_pin(stack):  # D27 / L5
    h1, t1, c1 = stack.submit(A, SUPPORT_BODY, SUPPORT_CALLS)
    stack.execute(c1)
    h2, t2, c2 = stack.submit(A, SUPPORT_BODY, SUPPORT_CALLS)          # created while v1 is active
    stack.configs.publish(cfg_a(2, status="disabled"))                  # revocation = a new version
    stack.execute(c2)
    got = _answer(stack, h2, t2)
    assert got["status"] == "failed" and got["failure"] == {"code": "tenant_disabled"}
    assert c2.requests == [] and stack.row(t2)["config_version"] is None
    assert _answer(stack, h1, t1)["status"] == "completed" and stack.row(t1)["config_version"] == 1
    # a disabled tenant cannot create new runs either (indistinguishable 422), and v1 is never "re-activated"
    r = post(stack.app, h1, SUPPORT_BODY, key="k-after-disable")
    assert r.status_code == 422
    from hermes_service.db.errors import ConfigVersionConflict
    with pytest.raises(ConfigVersionConflict):
        stack.configs.publish(cfg_a(1))


def _tenant_rows(stack):
    with stack.pool.connection() as c:
        return sorted(r["tenant_id"] for r in c.execute("SELECT tenant_id FROM tenants").fetchall())


def test_untrusted_requests_cannot_register_a_tenant_or_obtain_authority(stack):  # D25
    before = _tenant_rows(stack)
    good = bearer(issue(stack.pool, tenant=A, scopes=("tickets:write",))[0])
    bad = {"Authorization": "Bearer hk_not-a-real-key-000000000000000000000000"}
    # no / invalid credential: refused before any repository call
    assert post(stack.app, {}, SUPPORT_BODY, key="k-anon").status_code == 401
    assert post(stack.app, bad, SUPPORT_BODY, key="k-bad").status_code == 401
    # a valid credential cannot name another tenant in the body (422); headers are ignored (below)
    for extra in ({"tenant_id": "tenant-evil"}, {"tenant": "tenant-evil"}):
        r = post(stack.app, good, dict(SUPPORT_BODY, **extra), key="k-body-" + next(iter(extra)) + "-0001")
        assert r.status_code == 422, r.text
    # F-2 / D40: a VALID Idempotency-Key, so the request really reaches the authorization boundary. The header is
    # not an input of tenant identity: the request is accepted and the ticket belongs to the CREDENTIAL's tenant.
    r = post(stack.app, {**good, "X-Tenant-Id": "tenant-evil", "X-Tenant": "tenant-evil"}, SUPPORT_BODY,
             key="k-header-probe-0001")
    assert r.status_code == 202, r.text
    with stack.pool.connection() as c:
        assert c.execute("SELECT tenant_id FROM tickets WHERE ticket_id=%s", (r.json()["ticket_id"],)).fetchone()["tenant_id"] == A
    assert _tenant_rows(stack) == before and "tenant-evil" not in _tenant_rows(stack)
    with stack.pool.connection() as c:
        assert c.execute("SELECT count(*) AS n FROM tickets WHERE tenant_id='tenant-evil'").fetchone()["n"] == 0
    # a registered tenant without an active configuration holds NO authority: its run fails closed
    h, tid, client = stack.submit("tenant-unconfigured", SUPPORT_BODY, SUPPORT_CALLS)
    assert "tenant-unconfigured" in _tenant_rows(stack)           # row exists (FK target) ...
    while stack.execute(client):  # the queue is global: drain the header-probe run of tenant A as well
        pass
    assert _answer(stack, h, tid)["failure"] == {"code": "tenant_config_missing"}  # ... and grants nothing
    row = stack.row(tid)  # failed before the version pin == before any model call (executor sequence)
    assert (row["status"], row["config_version"], row["failure_code"]) == ("failed", None, "tenant_config_missing")
