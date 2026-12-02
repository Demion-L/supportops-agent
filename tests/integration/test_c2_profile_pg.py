"""Profile selection over HTTP on real PostgreSQL (E2P03-03/06 API part; ADR-001 §5, HX-1 T8 HTTP).

The composer/model are not involved here. Not row-level isolation: application + schema behaviour.
"""

from __future__ import annotations

import hashlib
import json

import pytest
from test_tickets_post_pg import BODY, post
from tests.c2_support import make_config
from tests.c2_support.pg import new, svc  # noqa: F401 (fixture)

pytestmark = pytest.mark.postgres

LEGACY_HASH = hashlib.sha256(
    json.dumps({"customer_id": "shared-cust", "message": "Where is my order?", "order_id": "ord-9"},
               sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
).digest()


# ----------------------------------------------------------------------- profile selection (HTTP)


def test_profile_flow_stores_the_effective_profile_and_keeps_old_behaviour_without_config(svc):
    h, r = new(svc, "tenant-a")  # no configuration, no profile: accepted as before
    assert r.status_code == 202 and svc.row(r.json()["ticket_id"])["execution_profile"] is None

    svc.configs.publish(make_config("tenant-b", 1, profiles={"support": True, "maint": True}, default="support"))
    hb = svc.headers("tenant-b")
    omitted = post(svc.app, hb, BODY, key="omitted-0001")
    explicit = post(svc.app, hb, {**BODY, "profile": "maint"}, key="explicit-0001")
    assert (omitted.status_code, explicit.status_code) == (202, 202)
    assert svc.row(omitted.json()["ticket_id"])["execution_profile"] == "support"  # default frozen at creation
    assert svc.row(explicit.json()["ticket_id"])["execution_profile"] == "maint"


def test_unavailable_profiles_are_one_422_and_nothing_is_stored(svc):
    svc.configs.publish(make_config("tenant-a", 1, profiles={"support": True, "off": False}))
    h = svc.headers("tenant-a")
    bodies = [{**BODY, "profile": p} for p in ("ghost", "off", "Bad Name", "x" * 40)]
    outcomes = [post(svc.app, h, b, key=f"refuse-{i:04d}") for i, b in enumerate(bodies)]
    assert {r.status_code for r in outcomes} == {422}
    assert {json.dumps(r.json()["error"]["fields"]) for r in outcomes} == {
        json.dumps([{"path": ["body", "profile"], "type": "value_error"}])}
    assert not any(p in r.text for r, p in zip(outcomes, ("ghost", "off", "Bad Name", "x" * 40), strict=True))
    with svc.pool.connection() as c:
        assert c.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"] == 0


def test_profile_of_another_tenant_cannot_be_selected(svc):
    svc.configs.publish(make_config("tenant-a", 1, profiles={"only_a": True}))
    svc.configs.publish(make_config("tenant-b", 1, profiles={"only_b": True}))
    assert post(svc.app, svc.headers("tenant-b"), {**BODY, "profile": "only_a"}, key="cross-0001").status_code == 422
    assert post(svc.app, svc.headers("tenant-a"), {**BODY, "profile": "only_b"}, key="cross-0002").status_code == 422


def test_idempotency_with_profiles_on_postgres(svc):
    svc.configs.publish(make_config("tenant-a", 1, profiles={"support": True, "maint": True}))
    h = svc.headers("tenant-a")
    a = post(svc.app, h, {**BODY, "profile": "maint"}, key="idem-profile-1")
    assert a.status_code == 202
    again = post(svc.app, h, {**BODY, "profile": "maint"}, key="idem-profile-1")
    assert again.status_code == 200 and again.json() == a.json() and again.headers["idempotent-replayed"] == "true"
    assert post(svc.app, h, {**BODY, "profile": "support"}, key="idem-profile-1").status_code == 409
    assert post(svc.app, h, BODY, key="idem-profile-1").status_code == 409
    with svc.pool.connection() as c:
        assert c.execute("SELECT count(*) AS n FROM runs").fetchone()["n"] == 1


def test_a_row_written_before_profiles_existed_still_replays_and_conflicts_correctly(svc):
    h = svc.headers("tenant-a")
    ticket, run = "tkt_" + "e" * 32, "run_" + "e" * 32
    with svc.pool.connection() as c:  # a pre-0002 shaped row: hash by the OLD formula, no profile column value
        c.execute("INSERT INTO tickets (ticket_id, tenant_id, customer_id, message, order_id, idempotency_key, request_hash) "
                  "VALUES (%s,'tenant-a','shared-cust','Where is my order?','ord-9','legacy-key-01',%s)", (ticket, LEGACY_HASH))
        c.execute("INSERT INTO runs (run_id, tenant_id, ticket_id) VALUES (%s,'tenant-a',%s)", (run, ticket))
    replay = post(svc.app, h, BODY, key="legacy-key-01")
    assert replay.status_code == 200 and replay.json()["ticket_id"] == ticket
    assert post(svc.app, h, {**BODY, "message": "different"}, key="legacy-key-01").status_code == 409


def test_replay_with_a_profile_that_became_unavailable_is_refused(svc):
    svc.configs.publish(make_config("tenant-a", 1, profiles={"support": True, "maint": True}))
    h = svc.headers("tenant-a")
    assert post(svc.app, h, {**BODY, "profile": "maint"}, key="k-replay-0001").status_code == 202
    svc.configs.publish(make_config("tenant-a", 2, profiles={"support": True, "maint": False}))
    assert post(svc.app, h, {**BODY, "profile": "maint"}, key="k-replay-0001").status_code == 422


def test_corrupt_stored_configuration_makes_creation_fail_closed_without_leaks(svc):
    svc.configs.publish(make_config("tenant-a", 1))
    with svc.pool.connection() as c:
        c.execute("ALTER TABLE tenant_configs DISABLE TRIGGER tenant_configs_no_update_delete")
        c.execute("UPDATE tenant_configs SET config_hash=%s", ("0" * 64,))
        c.execute("ALTER TABLE tenant_configs ENABLE TRIGGER tenant_configs_no_update_delete")
    r = post(svc.app, svc.headers("tenant-a"), BODY, key="corrupt-0001")
    assert r.status_code == 500 and "tenant-a" not in r.text and "0" * 64 not in r.text
    with svc.pool.connection() as c:
        assert c.execute("SELECT count(*) AS n FROM tickets").fetchone()["n"] == 0


