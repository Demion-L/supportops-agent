"""``profile`` in ``POST /v1/tickets`` (ADR-001 §5) on in-memory repositories: HTTP contract only."""

from __future__ import annotations

import hashlib
import json

import pytest
from test_tickets_post_http import BODY, KEY, PostEnv, writer
from tests.c2_support import make_config
from tests.leakcheck import strip_generated_ids

from hermes_service.repositories import _inputs

# Outcome of the formula that existed before profiles (customer_id, message, order_id), computed
# here independently of the production helper: the hash of a request WITHOUT profile must not move.
LEGACY_CANON = json.dumps({"customer_id": "cust-1", "message": "Where is my order?", "order_id": "ord-1"},
                          sort_keys=True, separators=(",", ":"), ensure_ascii=False)
LEGACY_HASH = hashlib.sha256(LEGACY_CANON.encode()).digest()


@pytest.fixture
def env() -> PostEnv:
    return PostEnv()


def seed(env, **kw):
    env.tickets._set_active_config(make_config(**kw))


def test_request_hash_without_profile_is_bit_identical_to_the_pre_profile_formula():
    assert _inputs.compute_request_hash("cust-1", "Where is my order?", "ord-1") == LEGACY_HASH
    assert _inputs.compute_request_hash("cust-1", "Where is my order?", "ord-1", None) == LEGACY_HASH
    with_profile = _inputs.compute_request_hash("cust-1", "Where is my order?", "ord-1", "support")
    assert with_profile != LEGACY_HASH
    assert with_profile != _inputs.compute_request_hash("cust-1", "Where is my order?", "ord-1", "other")


def test_profile_omitted_or_null_behaves_exactly_as_before(env):
    h = writer(env)
    a = env.post(h, BODY)
    assert a.status_code == 202
    b = env.post(h, {**BODY, "profile": None})  # null == omitted: same hash, so a replay
    assert b.status_code == 200 and b.json() == a.json()


def test_known_profile_is_accepted_and_replays_with_the_same_profile(env):
    seed(env, profiles={"support": True, "maint": True})
    h = writer(env)
    a = env.post(h, {**BODY, "profile": "maint"})
    assert a.status_code == 202 and set(a.json()) == {"ticket_id", "run_id", "status", "created_at"}
    again = env.post(h, {**BODY, "profile": "maint"})
    assert again.status_code == 200 and again.json() == a.json()


def test_same_key_with_another_or_with_unspecified_profile_is_a_409(env):
    seed(env, profiles={"support": True, "maint": True})
    h = writer(env)
    assert env.post(h, {**BODY, "profile": "support"}).status_code == 202
    assert env.post(h, {**BODY, "profile": "maint"}).status_code == 409
    assert env.post(h, BODY).status_code == 409  # unspecified != specified
    other = PostEnv()
    seed(other, profiles={"support": True, "maint": True})
    h2 = writer(other)
    assert other.post(h2, BODY).status_code == 202
    assert other.post(h2, {**BODY, "profile": "support"}).status_code == 409


def refusal(env, h, profile, key=KEY):
    r = env.post(h, {**BODY, "profile": profile}, idem=key)
    return r.status_code, r.json()["error"]["code"], r.json()["error"]["fields"], r.text


@pytest.mark.parametrize("name", ["ghost", "disabled", "Support", "1bad", "a-b", "x" * 33, "", " ", "sup port", "su\npport"])
def test_unknown_disabled_and_malformed_profiles_are_one_indistinguishable_422(env, name):
    seed(env, profiles={"support": True, "disabled": False})
    h = writer(env)
    status, code, fields, text = refusal(env, h, name)
    ref = refusal(env, h, "ghost", key="another-key-0002")
    assert status == 422
    assert (status, code, fields) == ref[:3]  # same code and field list as any other refusal
    assert fields == [{"path": ["body", "profile"], "type": "value_error"}]
    # the value is never echoed (random uuid request ids may contain e.g. "a-b" by chance: stripped first)
    assert name.strip() == "" or name not in strip_generated_ids(text)
    assert env.tickets._counts() == (0, 0)  # nothing stored


def test_disabled_tenant_and_missing_configuration_refuse_the_same_way(env):
    h = writer(env)
    expected = [{"path": ["body", "profile"], "type": "value_error"}]
    no_config = refusal(env, h, "support")  # explicit profile, tenant without any configuration
    assert (no_config[0], no_config[2]) == (422, expected)
    seed(env, status="disabled")
    for request_profile in ("support", "ghost"):
        got = refusal(env, h, request_profile, key="k-" + request_profile + "-0001")
        assert (got[0], got[1], got[2]) == (no_config[0], no_config[1], expected)
    omitted = env.post(h, BODY, idem="omitted-0000001")  # disabled tenant, no profile either
    assert omitted.status_code == 422 and omitted.json()["error"]["fields"] == expected
    assert env.tickets._counts() == (0, 0)


def test_surrounding_whitespace_is_normalised_like_every_other_field(env):
    seed(env)
    h = writer(env)
    a = env.post(h, {**BODY, "profile": "support"})
    b = env.post(h, {**BODY, "profile": " support\n"})  # stripped BEFORE hashing -> the same request
    assert a.status_code == 202 and b.status_code == 200 and b.json() == a.json()


def test_profiles_of_another_tenant_are_not_selectable(env):
    env.tickets._set_active_config(make_config("tenant-a", profiles={"support": True}))
    env.tickets._set_active_config(make_config("tenant-b", profiles={"only_b": True}))
    ha, hb = writer(env, "tenant-a"), writer(env, "tenant-b")
    assert refusal(env, ha, "only_b")[0] == 422
    assert refusal(env, hb, "support", key="key-other-0002")[0] == 422
    assert env.post(hb, {**BODY, "profile": "only_b"}, idem="key-ok-0000003").status_code == 202


def test_tenant_in_the_body_is_still_a_422_and_profile_is_not_a_way_around_it(env):
    seed(env)
    r = env.post(writer(env), {**BODY, "profile": "support", "tenant_id": "tenant-b"})
    assert r.status_code == 422 and env.tickets._counts() == (0, 0)


@pytest.mark.parametrize("value", [5, True, ["support"], {"name": "support"}])
def test_non_string_profile_is_a_422(env, value):
    seed(env)
    r = env.post(writer(env), {**BODY, "profile": value})
    assert r.status_code == 422 and env.tickets._counts() == (0, 0)


def test_replay_whose_profile_became_unavailable_is_refused_not_served(env):
    seed(env, profiles={"support": True, "maint": True})
    h = writer(env)
    assert env.post(h, {**BODY, "profile": "maint"}).status_code == 202
    seed(env, version=2, profiles={"support": True, "maint": False})
    assert env.post(h, {**BODY, "profile": "maint"}).status_code == 422  # fail-closed (ADR §5)
    assert env.tickets._counts() == (1, 1)


def test_get_never_exposes_the_profile_or_tenant(env):
    seed(env)
    h = writer(env)
    created = env.post(h, {**BODY, "profile": "support"}).json()
    import asyncio
    import httpx

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://t") as c:
            return await c.get(f"/v1/tickets/{created['ticket_id']}", headers=h)

    r = asyncio.run(go())
    assert r.status_code == 200 and set(r.json()) == {"ticket_id", "run_id", "status", "created_at"}
    assert "support" not in r.text and "tenant" not in r.text
