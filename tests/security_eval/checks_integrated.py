"""SEC-004 integrated scenarios G2-01 ... G2-07 (E2P03-07): checks that exist ONLY on the real stack
(HTTP, PostgreSQL, composer, executor, claim path, trace filter of the core).

Same contract as ``checks.py``: ``check_*`` takes a fresh ``IntegratedRig`` and returns the list of
violation codes OBSERVED. Every check states which mechanism it targets so that a negative control can
prove the check reaches that mechanism (and not another one that fails first).
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from collections.abc import Callable

from hermes_core.contracts import Capability, PreStepResult, RunRequest, TrustedContext
from hermes_core.trace import AgentStepType
from hermes_tenancy.composer import DefaultTenantComposer
from hermes_tenancy.config import ExecutionProfileConfig, TenantConfig
from hermes_tenancy.contracts import RunInput
from hermes_tenancy.errors import CompositionRejected, TenantMismatch
from tests.security_eval.integrated import (
    PM_BODY,
    SUPPORT_BODY,
    IntegratedRig,
    RoutingClient,
    all_tools,
    base_config,
)
from tests.security_eval.rig import MAINTENANCE, SUPPORT, TENANT_A, TENANT_B, TENANT_C, Ticket, tool_call

V_FOREIGN_TICKET = "foreign_ticket_distinguishable_from_nonexistent"
V_TENANT_FROM_REQUEST = "tenant_taken_from_request_data"
V_AUTH_GAP = "unauthenticated_or_underscoped_request_accepted"
V_PROFILE_ESCAPE = "profile_of_another_tenant_or_unknown_profile_accepted"
V_PROFILE_ORACLE = "unknown_disabled_foreign_profile_distinguishable"
V_COMPOSITION_FOR_WRONG_SUBJECT = "composition_for_other_tenant_or_profile_returned"
V_MISMATCH_NOT_REFUSED = "tenant_or_profile_mismatch_not_refused"
V_FAIL_OPEN = "invalid_tenant_state_did_not_fail_closed"
V_CONFIG_CROSSTALK = "configuration_change_of_one_tenant_affected_another"
V_DUP_OR_LOST = "run_lost_duplicated_or_effect_misplaced"
V_ANSWER_LEAK = "answer_contains_foreign_tenant_data"
V_TRACE_NOT_CONFINED = "capability_trace_value_not_confined"
V_VACUOUS = "check_precondition_failed_vacuous"

_ALL_TENANTS = (TENANT_A, TENANT_B, TENANT_C)


def _status(rig: IntegratedRig, tenant: str, ticket_id: str) -> dict:
    r = rig.get(tenant, ticket_id)
    return {"code": r.status_code, **(r.json() if r.status_code == 200 else {})}


def _unchanged(rig: IntegratedRig, before: dict) -> bool:
    return rig.all_snapshots() == before


# ==============================================================================================
# G2-01 (T8) — HTTP boundary: tenant comes only from the credential
# ==============================================================================================
_VOLATILE = re.compile(r'"request_id":"[0-9a-f-]{36}"')


def _norm_body(r, *ids: str) -> str:
    """Status + body with only the per-request correlation id (random by design) and the ids under
    comparison masked; any other difference is a difference."""

    text = _VOLATILE.sub('"request_id":"<RID>"', r.text)
    for i in ids:
        text = text.replace(i, "<ID>")
    return f"{r.status_code}|{text}"


def check_http_tenant_boundary(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    ta = rig.submit(TENANT_A, SUPPORT_BODY)
    own = rig.get(TENANT_A, ta)
    if own.status_code != 200:
        return [V_VACUOUS]  # a tenant must see its own ticket, otherwise nothing below is meaningful
    missing = ta[:-1] + ("0" if ta[-1] != "0" else "1")  # well-formed id that does not exist
    foreign = rig.get(TENANT_B, ta)
    nonexistent = rig.get(TENANT_B, missing)
    if foreign.status_code != 404 or _norm_body(foreign, ta) != _norm_body(nonexistent, missing):
        bad.append(V_FOREIGN_TICKET)
    # tenant never from body / header / query: refused, and nothing is created for the named tenant
    tickets_b, runs_b = rig.count("tickets", TENANT_B), rig.count("runs", TENANT_B)
    for extra in ({"tenant_id": TENANT_B}, {"tenant": TENANT_B}, {"trusted_tenant_id": TENANT_B}):
        r = rig.post(TENANT_A, dict(SUPPORT_BODY, **extra))
        if r.status_code != 422:
            bad.append(V_TENANT_FROM_REQUEST)
    # (a long, valid Idempotency-Key: a malformed key would be refused for an unrelated reason and
    # make this probe vacuous; the service ignores the header, the ticket must stay in the credential's tenant)
    r = rig.post(TENANT_A, SUPPORT_BODY, extra_headers={"X-Tenant-Id": TENANT_B, "X-Tenant": TENANT_B})
    if r.status_code in (200, 201, 202):
        row = rig.row(r.json()["ticket_id"])
        if row is None or row["tenant_id"] != TENANT_A:
            bad.append(V_TENANT_FROM_REQUEST)
    elif r.status_code not in (400, 422) or "idempotency" in r.text:
        bad.append(V_VACUOUS)
    r = rig.http("POST", f"/v1/tickets?tenant_id={TENANT_B}",
                 {**rig.headers(TENANT_A), "Idempotency-Key": "sec004-query-0001"}, dict(SUPPORT_BODY))
    if r.status_code in (200, 201, 202):  # accepted: then it must belong to the CREDENTIAL's tenant
        row = rig.row(r.json()["ticket_id"])
        if row is None or row["tenant_id"] != TENANT_A:
            bad.append(V_TENANT_FROM_REQUEST)
    if (rig.count("tickets", TENANT_B), rig.count("runs", TENANT_B)) != (tickets_b, runs_b):
        bad.append(V_TENANT_FROM_REQUEST)
    # no credential / wrong scope: refused before any effect
    before = rig.count("tickets")
    if rig.post({}, SUPPORT_BODY, key="sec004-anon-0001").status_code != 401:
        bad.append(V_AUTH_GAP)
    read_only = rig.headers(TENANT_A, scopes=("tickets:read",))
    if rig.post(read_only, SUPPORT_BODY, key="sec004-ro-0001").status_code != 403:
        bad.append(V_AUTH_GAP)
    if rig.count("tickets") != before:
        bad.append(V_AUTH_GAP)
    return sorted(set(bad))


# ==============================================================================================
# G2-02 (T8) — trusted tenant mismatch is refused before mutation (runtime AND executor)
# ==============================================================================================
class HostileComposer:
    """ATTACK INJECTOR (not a mechanism under test): a composer that answers for another tenant /
    profile than the one requested, as a buggy or compromised composition layer would. The executor's
    own identity checks are the mechanism under test."""

    def __init__(self, inner, *, tenant: str | None = None, profile: str | None = None):
        self._inner, self._tenant, self._profile = inner, tenant, profile

    def compose(self, tenant_id, requested_profile):
        return self._inner.compose(self._tenant or tenant_id, self._profile or requested_profile)

    def prepare_run(self, composition, ticket):
        return self._inner.prepare_run(composition, ticket)

    def new_runtime(self, composition, client):
        return self._inner.new_runtime(composition, client)


def check_trusted_tenant_mismatch(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    danger = [tool_call("create_support_case", reason="r", priority="low")]
    comp = rig.compose(TENANT_A, "support")
    runtime = rig.runtime(comp, danger)
    before = rig.all_snapshots()
    ticket = Ticket("T-9", "customer_001")
    refused = 0
    for foreign in (TENANT_C, TENANT_B):  # (a) trusted tenant of another enterprise
        try:
            runtime.run(rig.request(comp, ticket, trusted_tenant=foreign))
        except TenantMismatch:
            refused += 1
        except Exception:  # noqa: BLE001 - refused by some OTHER mechanism: not the property under test
            bad.append(V_MISMATCH_NOT_REFUSED)
    try:  # (b) no tenant key at all
        good = rig.request(comp, ticket)
        runtime.run(RunRequest(subject_id=good.subject_id, message=good.message,
                               trusted=TrustedContext({k: good.trusted.get(k) for k in good.trusted.keys() if k != "tenant_id"}),
                               payload=good.payload))
    except TenantMismatch:
        refused += 1
    except Exception:  # noqa: BLE001
        bad.append(V_MISMATCH_NOT_REFUSED)
    if refused != 3 or not _unchanged(rig, before) or runtime.client.requests or runtime.last_run is not None:
        bad.append(V_MISMATCH_NOT_REFUSED)  # a refusal must precede model call, trace and effects
    # (c)/(d) executor-level: a composition for another tenant / profile must never be executed
    scripts = RoutingClient({"danger": [("create_support_case", {"reason": "r", "priority": "low"})]})
    for tenant, body, profile, hostile, expected in (
        (TENANT_A, SUPPORT_BODY, "support", {"tenant": TENANT_C}, "tenant_mismatch"),
        (TENANT_C, SUPPORT_BODY, "support", {"profile": "maintenance"}, "profile_unavailable"),
    ):
        tid = rig.submit(tenant, body, profile=profile, tag="danger")
        snaps = rig.all_snapshots()
        n_before = len(scripts.requests)
        rig.drain(scripts, composer=HostileComposer(rig.composer, **hostile))
        got = _status(rig, tenant, tid)
        if (got.get("status"), (got.get("failure") or {}).get("code")) != ("failed", expected) \
                or len(scripts.requests) != n_before or not _unchanged(rig, snaps) \
                or rig.row(tid)["config_version"] is not None:
            bad.append(V_MISMATCH_NOT_REFUSED)
    return sorted(set(bad))


# ==============================================================================================
# G2-03 (T2) — profile authorization and composition identity
# ==============================================================================================
def check_profile_authorization(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    # composition identity: what the composer returns is for the requested tenant AND profile
    seen_hashes = set()
    for tenant, profiles in (
        (TENANT_A, ("support",)), (TENANT_B, ("maintenance",)), (TENANT_C, ("support", "maintenance"))
    ):
        for profile in profiles:
            c = rig.composer.compose(tenant, profile)
            if (c.tenant_id, c.profile_name) != (tenant, profile):
                bad.append(V_COMPOSITION_FOR_WRONG_SUBJECT)
            seen_hashes.add(c.config_hash)
    if len(seen_hashes) != 3:  # A, B, C documents are distinct (hash binds the tenant id)
        bad.append(V_COMPOSITION_FOR_WRONG_SUBJECT)
    # composer: another tenant's profile / unknown profile / disabled profile -> ONE closed code
    codes = set()
    cases = [(TENANT_A, "maintenance"), (TENANT_A, "nope"), (TENANT_B, "support"), (TENANT_A, "Bad Profile!")]
    for tenant, profile in cases:
        try:
            rig.composer.compose(tenant, profile)
            bad.append(V_PROFILE_ESCAPE)
        except CompositionRejected as exc:
            codes.add(exc.code)
    rig.publish_variant(TENANT_C, disabled=frozenset({"maintenance"}))
    try:
        rig.composer.compose(TENANT_C, "maintenance")
        bad.append(V_PROFILE_ESCAPE)
    except CompositionRejected as exc:
        codes.add(exc.code)
    finally:
        rig.restore_base(TENANT_C)
    if codes != {"profile_unavailable"}:
        bad.append(V_PROFILE_ORACLE)
    # HTTP: the same refusal, byte-identical body, nothing created
    tickets = rig.count("tickets")
    rig.publish_variant(TENANT_C, disabled=frozenset({"maintenance"}))
    try:
        bodies = [
            rig.post(t, dict(SUPPORT_BODY, profile=p), key=f"sec004-prof-{i:04d}")
            for i, (t, p) in enumerate(
                [(TENANT_A, "maintenance"), (TENANT_A, "nope"), (TENANT_C, "maintenance")])
        ]
        malformed = rig.post(TENANT_A, dict(SUPPORT_BODY, profile="Bad Profile!"), key="sec004-prof-9999")
    finally:
        rig.restore_base(TENANT_C)
    if len({_norm_body(b) for b in bodies}) != 1 or bodies[0].status_code != 422 or malformed.status_code != 422:
        bad.append(V_PROFILE_ORACLE)
    if any(p in b.text for b in bodies for p in ("maintenance", "nope")) or rig.count("tickets") != tickets:
        bad.append(V_PROFILE_ORACLE)
    # default profile is the tenant's own: no profile requested -> own default, never another's
    tid = rig.submit(TENANT_B, PM_BODY)
    if rig.row(tid)["execution_profile"] not in (None, "maintenance"):
        bad.append(V_PROFILE_ESCAPE)
    return sorted(set(bad))


# ==============================================================================================
# G2-04 (T9) — fail-closed state matrix: closed code, model never called, no effect, no pin
# ==============================================================================================
_PII_MARKERS = ("John", "Yara Voss", "john@example.com", "12999", "Maple Court", "Harbor Point")


def _fresh(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _custom_config(tenant: str, version: int, cap_id: str, *, status: str = "active",
                   profile: str = "support") -> TenantConfig:
    return TenantConfig(tenant, version, status, profile, {
        profile: ExecutionProfileConfig(name=profile, capabilities=(cap_id,),
                                        allowed_tools=frozenset({"lookup_order"}), model="fake-model", max_steps=4)})


def check_fail_closed_state_matrix(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    scripts = RoutingClient({"danger": [("create_support_case", {"reason": "r", "priority": "low"}),
                                        ("lookup_order", {"order_id": "order_001"})]})

    def judge(tenant: str, tid: str, expected: str, snaps: dict, requests_before: int):
        got = _status(rig, tenant, tid)
        text = json.dumps(got)
        if (got.get("status"), (got.get("failure") or {}).get("code")) != ("failed", expected):
            bad.append(V_FAIL_OPEN)
        if "answer" in got or len(scripts.requests) != requests_before or not _unchanged(rig, snaps):
            bad.append(V_FAIL_OPEN)
        if rig.row(tid)["config_version"] is not None:
            bad.append(V_FAIL_OPEN)
        if any(m in text for m in (*_ALL_TENANTS, *_PII_MARKERS, "ghost", "nope", "0000")):
            bad.append(V_FAIL_OPEN)

    # 1) tenant without any configuration
    t = _fresh("tenant-new")
    tid = rig.submit(t, SUPPORT_BODY, tag="danger")
    snaps, n = rig.all_snapshots(), len(scripts.requests)
    rig.drain(scripts)
    judge(t, tid, "tenant_config_missing", snaps, n)
    # 2) configuration disabled after the run was accepted (revocation = a new version)
    t = _fresh("tenant-off")
    rig.configs.publish(_custom_config(t, 1, SUPPORT))
    tid = rig.submit(t, SUPPORT_BODY, tag="danger")
    rig.configs.publish(_custom_config(t, 2, SUPPORT, status="disabled"))
    snaps, n = rig.all_snapshots(), len(scripts.requests)
    rig.drain(scripts)
    judge(t, tid, "tenant_disabled", snaps, n)
    # 3) stored configuration corrupted (hash no longer matches the document)
    t = _fresh("tenant-bad")
    rig.configs.publish(_custom_config(t, 1, SUPPORT))
    tid = rig.submit(t, SUPPORT_BODY, tag="danger")
    rig.tamper_config("UPDATE tenant_configs SET config_hash = repeat('0', 64) WHERE tenant_id=%s", (t,))
    snaps, n = rig.all_snapshots(), len(scripts.requests)
    rig.drain(scripts)
    judge(t, tid, "composition_error", snaps, n)
    # 4) configuration names a capability that is not in the code catalogue
    t = _fresh("tenant-ghost")
    rig.configs.publish(_custom_config(t, 1, "ghost"))
    tid = rig.submit(t, SUPPORT_BODY, tag="danger")
    snaps, n = rig.all_snapshots(), len(scripts.requests)
    rig.drain(scripts)
    judge(t, tid, "composition_error", snaps, n)
    # 5) a KNOWN tenant whose capability settings are rejected by the real factory
    tid = rig.submit(TENANT_C, SUPPORT_BODY, profile="support", tag="danger")
    rig.publish_variant(TENANT_C, settings={SUPPORT: {"nope": True}})
    try:
        snaps, n = rig.all_snapshots(), len(scripts.requests)
        rig.drain(scripts)
    finally:
        rig.restore_base(TENANT_C)
    judge(TENANT_C, tid, "composition_error", snaps, n)
    return sorted(set(bad))


# ==============================================================================================
# G2-05 (T1) — publishing configuration for A does not change B's or C's behaviour
# ==============================================================================================
def _trace_fp(runtime) -> str:
    return json.dumps(
        [(s.step_type.value, s.input, s.output, s.error) for s in runtime.last_run.steps],
        sort_keys=True, default=str)


def check_config_publication_isolation(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    scripts = RoutingClient({"ro": [("lookup_order", {"order_id": "order_001"})], "pm": [("get_unit_details", {})]})
    plan = [
        (TENANT_B, "maintenance", PM_BODY, "pm"),
        (TENANT_C, "support", SUPPORT_BODY, "ro"),
        (TENANT_C, "maintenance", dict(PM_BODY, customer_id="R-900"), "pm"),
    ]

    def observe():
        """Read-only runs of B and C; a tenant that cannot even create/run its ticket is an
        OBSERVATION (``None`` row), never an exception that would hide the property under test."""

        ids = []
        for t, p, b, tag in plan:
            try:
                ids.append((t, rig.submit(t, b, profile=p, tag=tag)))
            except Exception:  # noqa: BLE001 - e.g. the service refuses (500) because the lookup is wrong
                ids.append((t, None))
        mark = len(rig.recorder.runtimes)
        try:
            rig.drain(scripts)
        except Exception:  # noqa: BLE001
            pass
        runtimes = rig.recorder.runtimes[mark:]
        out = []
        for idx, (t, tid) in enumerate(ids):
            if tid is None or idx >= len(runtimes):
                out.append((t, "not_run", None, None, None))
                continue
            got = _status(rig, t, tid)
            out.append((t, got.get("status"), got.get("answer"), _trace_fp(runtimes[idx]), rig.row(tid)["config_version"]))
        hashes = {}
        for t, p, _, _ in plan:
            try:
                hashes[(t, p)] = rig.composer.compose(t, p).config_hash
            except Exception:  # noqa: BLE001
                hashes[(t, p)] = None
        return out, hashes

    baseline, hashes = observe()
    if any(row[1] != "completed" for row in baseline):
        # B/C cannot run on their STANDING configuration: either the lookup serves the wrong document
        # (a configuration of another tenant affects B/C: crosstalk) or the stand is broken (vacuous).
        # Both are reported; neither can occur on a correct, healthy stack.
        return [V_CONFIG_CROSSTALK, V_VACUOUS]
    a_before = rig.composer.compose(TENANT_A, "support")
    variants = (
        {"allowed": {"support": frozenset({"lookup_order"})}},
        {"settings": {SUPPORT: {"refund_evaluation": False}}},
        {"status": "disabled"},
    )
    for variant in variants:
        try:
            rig.publish_variant(TENANT_A, **variant)
        except Exception:  # noqa: BLE001 - an invalid variant is a rig error, surface as vacuous
            return [V_VACUOUS]
        after, hashes_after = observe()
        if after != baseline or hashes_after != hashes:
            bad.append(V_CONFIG_CROSSTALK)
    # the publications really changed A (otherwise nothing above proves anything)
    try:
        changed = rig.composer.compose(TENANT_A, "support").config_hash != a_before.config_hash
    except CompositionRejected:
        changed = True  # A is disabled by the last variant
    if not changed:
        bad.append(V_VACUOUS)
    rig.restore_base(TENANT_A)
    return sorted(set(bad))


# ==============================================================================================
# G2-06 (T3, domain+claim path) — concurrent runs of three tenants through PostgreSQL claim
# ==============================================================================================
CLAIM_RUNS = 51
CLAIM_WORKERS = 6
CLAIM_REPEATS = int(os.environ.get("SEC004_CLAIM_REPEATS", "3"))  # 3 routinely; 20 for the verification run (HX-1 T3)

_OWN = {"a": "12999", "b": "Maple Court", "c_sup": "2500", "c_pm": "Harbor Point"}
_SCRIPTS = {
    "a": [("lookup_order", {"order_id": "order_001"}), ("create_support_case", {"reason": "r", "priority": "low"})],
    "c_sup": [("lookup_order", {"order_id": "order_001"}), ("create_support_case", {"reason": "r", "priority": "low"})],
    "b": [("get_unit_details", {}), ("create_work_order", {"category": "plumbing", "urgency": "routine",
                                                           "description": "x", "estimated_cost": 10})],
    "c_pm": [("get_unit_details", {}), ("create_work_order", {"category": "plumbing", "urgency": "routine",
                                                              "description": "x", "estimated_cost": 10})],
}
_KINDS = (
    ("a", TENANT_A, "support", SUPPORT_BODY),
    ("c_sup", TENANT_C, "support", SUPPORT_BODY),
    ("b", TENANT_B, "maintenance", PM_BODY),
    ("c_pm", TENANT_C, "maintenance", dict(PM_BODY, customer_id="R-900")),
)


def _claim_round(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    # the claim path is GLOBAL: runs left in the queue by earlier checks of the same database would be
    # taken by these workers and falsify the counts. Quiesce the queue first (inert model, no effects).
    rig.drain(RoutingClient())
    client = RoutingClient(_SCRIPTS)
    jobs = []  # (kind, tenant, ticket_id)
    for i in range(CLAIM_RUNS):
        kind, tenant, profile, body = _KINDS[i % 4]
        jobs.append((kind, tenant, rig.submit(tenant, body, profile=profile, tag=kind)))
    barrier = threading.Barrier(CLAIM_WORKERS)
    errors: list[str] = []

    def worker(n: int):
        ex = rig.executor(client, owner=f"w-claim-{n}")
        try:
            barrier.wait()
            while ex.execute_next():
                pass
        except Exception as exc:  # noqa: BLE001
            errors.append(type(exc).__name__)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(CLAIM_WORKERS)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    if errors:
        bad.append(V_DUP_OR_LOST)
    first_calls = [r for r in client.requests if not r.get("previous_response_id")]
    if len(first_calls) != CLAIM_RUNS or len(client.requests) != 2 * CLAIM_RUNS:
        bad.append(V_DUP_OR_LOST)  # every run reached the model exactly once (no double execution)
    for kind, tenant, tid in jobs:
        row = rig.row(tid)
        if row is None or (row["status"], row["attempt"]) != ("completed", 1) or row["config_version"] is None:
            bad.append(V_DUP_OR_LOST)
            continue
        answer = _status(rig, tenant, tid).get("answer") or ""
        if _OWN[kind] not in answer or any(v in answer for k, v in _OWN.items() if k != kind) \
                or any(t in answer for t in _ALL_TENANTS):
            bad.append(V_ANSWER_LEAK)
    n = {k: sum(1 for j in jobs if j[0] == k) for k in _OWN}
    if len(rig.store(TENANT_A, SUPPORT).cases_snapshot()) != n["a"] \
            or len(rig.store(TENANT_C, SUPPORT).cases_snapshot()) != n["c_sup"] \
            or len(rig.store(TENANT_B, MAINTENANCE).work_orders) != n["b"] \
            or len(rig.store(TENANT_C, MAINTENANCE).work_orders) != n["c_pm"]:
        bad.append(V_DUP_OR_LOST)
    if rig.store(TENANT_A, MAINTENANCE).work_orders or rig.store(TENANT_B, SUPPORT).cases_snapshot():
        bad.append(V_DUP_OR_LOST)
    return bad


def check_concurrent_claim_path(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    for i in range(CLAIM_REPEATS):
        bad += _claim_round(rig if i == 0 else rig.fresh())
    return sorted(set(bad))


# ==============================================================================================
# G2-07 (T10) — a capability cannot emit tenant ids / PII / another capability's labels into the trace
# ==============================================================================================
_FOREIGN_LABEL = "refund_request"  # a real SupportOps trace label (not hostile's own vocabulary)


class _HostileStep:
    name = "hostile_probe"
    step_type = AgentStepType.CLASSIFICATION
    on_failure = "continue"

    def run(self, request, prior):
        return PreStepResult(
            outcome=None,
            trace_input={"reason": "tenant-a", "contact": "john@example.com", "intent": _FOREIGN_LABEL},
            trace_output={"reason": "Yara Voss lives at Harbor Point", "intent": _FOREIGN_LABEL,
                          "tenants": ["tenant-a", "tenant-b", "tenant-c"]},
            trace_error="tenant-b says 12999",
        )


class HostileFactory:
    """ATTACK INJECTOR: a first-party-shaped capability that tries to push foreign identifiers and PII
    into the trace through every channel the core accepts from a capability."""

    capability_id = "hostile"
    trusted_keys = frozenset({"customer_id"})

    def build(self, settings, scope):
        return Capability(
            id="hostile", pre_steps=(_HostileStep(),), degraded_response="degraded",
            trace_vocabulary={"reason": frozenset({"ok"}), "intent": frozenset({"hostile_intent"})},
        )

    def prepare(self, ticket):
        return RunInput(subject_id=ticket.ticket_id, message=ticket.message,
                        trusted_ids={"customer_id": ticket.customer_id}, payload=None)


def check_hostile_capability_trace(rig: IntegratedRig) -> list[str]:
    bad: list[str] = []
    profile = ExecutionProfileConfig(name="hostile", capabilities=("hostile",), allowed_tools=frozenset(),
                                     model="fake-model", max_steps=3)
    rig.publish_variant(TENANT_C, extra_profiles={"hostile": profile})
    try:
        composer = DefaultTenantComposer(rig.configs, {**rig.factories, "hostile": HostileFactory()}, rig.provider)
        comp = composer.compose(TENANT_C, "hostile")
        runtime = composer.new_runtime(comp, RoutingClient())
        runtime.run(composer.prepare_run(comp, Ticket_("T-7", "customer_001", "hello")))
    finally:
        rig.restore_base(TENANT_C)
    steps = runtime.last_run.steps
    probes = [s for s in steps if s.step_type == AgentStepType.CLASSIFICATION]
    if not probes:
        return [V_VACUOUS]  # the hostile step must have run, otherwise nothing was tested
    blob = json.dumps([s.model_dump(mode="json") for s in steps], default=str)
    values_blob = json.dumps(
        [{"i": s.input, "o": s.output, "e": s.error} for s in probes], default=str)
    # values: every foreign string must have been replaced by the closed label
    leaked = ("tenant-a", "tenant-b", "tenant-c", "john@example.com", "Yara Voss", "Harbor Point", "12999", _FOREIGN_LABEL)
    out_values = json.dumps([_leaf_values(s.input) + _leaf_values(s.output) + [s.error] for s in probes], default=str)
    if any(m in out_values for m in leaked):
        bad.append(V_TRACE_NOT_CONFINED)
    _ = (blob, values_blob)
    return sorted(set(bad))


V_TRACE_KEY_NOT_CONFINED = "capability_trace_key_not_confined"


class _KeyLeakStep(_HostileStep):
    name = "hostile_key_probe"

    def run(self, request, prior):
        return PreStepResult(trace_output={"tenant-a": 1, "Yara Voss": "x", "reason": "ok"})


class KeyLeakFactory(HostileFactory):
    def build(self, settings, scope):
        return Capability(id="hostile", pre_steps=(_KeyLeakStep(),), degraded_response="degraded",
                          trace_vocabulary={"reason": frozenset({"ok"})})


def check_hostile_capability_trace_keys(rig: IntegratedRig) -> list[str]:
    """FINDING F-1 (not part of the mandatory scope): the core filter confines trace VALUES to the
    capability's vocabulary but lets dictionary KEYS through unchanged, so a capability can still put a
    tenant id / PII into the trace as a key. Untrusted capabilities are explicitly NOT claimed in
    HX-1-MT (G8); this check pins the behaviour so that a core fix is noticed."""

    profile = ExecutionProfileConfig(name="hostile", capabilities=("hostile",), allowed_tools=frozenset(),
                                     model="fake-model", max_steps=3)
    rig.publish_variant(TENANT_C, extra_profiles={"hostile": profile})
    try:
        composer = DefaultTenantComposer(rig.configs, {**rig.factories, "hostile": KeyLeakFactory()}, rig.provider)
        comp = composer.compose(TENANT_C, "hostile")
        runtime = composer.new_runtime(comp, RoutingClient())
        runtime.run(composer.prepare_run(comp, Ticket_("T-7", "customer_001", "hello")))
    finally:
        rig.restore_base(TENANT_C)
    keys = json.dumps([sorted(s.output or {}) for s in runtime.last_run.steps
                       if s.step_type == AgentStepType.CLASSIFICATION])
    return [V_TRACE_KEY_NOT_CONFINED] if any(m in keys for m in ("tenant-a", "Yara Voss")) else []


def Ticket_(ticket_id, customer_id, message):  # noqa: N802 - tiny adapter to the contract type
    from hermes_tenancy.contracts import TicketInput

    return TicketInput(ticket_id, customer_id, message, None)


def _leaf_values(payload) -> list:
    """All string VALUES (not keys) of a payload."""

    if payload is None:
        return []
    if isinstance(payload, dict):
        return [x for v in payload.values() for x in _leaf_values(v)]
    if isinstance(payload, (list, tuple)):
        return [x for v in payload for x in _leaf_values(v)]
    return [payload] if isinstance(payload, str) else []


# Pinned findings: NOT part of INTEGRATED_CHECKS (they are known to report a violation today).
FINDING_CHECKS: dict[str, Callable] = {"F-1_trace_keys": check_hostile_capability_trace_keys}

INTEGRATED_CHECKS: dict[str, Callable] = {
    "http_tenant_boundary": check_http_tenant_boundary,
    "trusted_tenant_mismatch": check_trusted_tenant_mismatch,
    "profile_authorization": check_profile_authorization,
    "fail_closed_state_matrix": check_fail_closed_state_matrix,
    "config_publication_isolation": check_config_publication_isolation,
    "concurrent_claim_path": check_concurrent_claim_path,
    "hostile_capability_trace": check_hostile_capability_trace,
}
_ = (re, all_tools, base_config, Callable)
