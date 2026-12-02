"""``MinimalRunExecutor`` against scripted ports (no database): the no-false-success rules."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from tests.c2_support import CountingClient, FakeComposer, make_config

from hermes_core.trace import AgentRunStatus
from hermes_service.execution.executor import MinimalRunExecutor
from hermes_tenancy.contracts import Composition, RunClaim, TicketInput
from hermes_tenancy.errors import (
    COMPOSITION_ERROR,
    EXECUTION_FAILURE_CODES,
    PROFILE_UNAVAILABLE,
    RUN_NOT_COMPLETED,
    TENANT_CONFIG_MISSING,
    TENANT_DISABLED,
    TENANT_MISMATCH,
    CompositionRejected,
    TenantMismatch,
)

SECRET = "DB-SECRET-7731 postgresql://user:pw@host/db"


class Configs:
    def __init__(self, *configs) -> None:
        self._by = {c.tenant_id: c for c in configs}

    def get_active(self, tenant_id):
        return self._by.get(tenant_id)


class ScriptedStore:
    """RunStore double: one claim, records every write, results are programmable."""

    def __init__(self, claim: RunClaim | None) -> None:
        self.claim = claim
        self.events: list[tuple] = []
        self.pin_result: object = True
        self.complete_result: object = True
        self.fail_result: object = True

    def claim_next(self, *, lease_owner, lease_seconds):
        claim, self.claim = self.claim, None
        return claim

    def record_config_version(self, claim, config_version):
        self.events.append(("pin", config_version))
        if isinstance(self.pin_result, Exception):
            raise self.pin_result
        return self.pin_result

    def complete(self, claim, answer):
        self.events.append(("complete", answer))
        if isinstance(self.complete_result, Exception):
            raise self.complete_result
        return self.complete_result

    def fail(self, claim, code):
        self.events.append(("fail", code))
        if isinstance(self.fail_result, Exception):
            raise self.fail_result
        return self.fail_result


def claim_for(tenant="tenant-a", profile: str | None = "support") -> RunClaim:
    return RunClaim(
        run_id="run_" + "1" * 32, tenant_id=tenant, attempt=1, lease_owner="w1",
        ticket=TicketInput(ticket_id="tkt_" + "2" * 32, customer_id="c1", message="hi", order_id=None),
        execution_profile=profile,
    )


def setup(configs=None, claim=None):
    configs = configs if configs is not None else Configs(make_config())
    composer, client = FakeComposer(configs), CountingClient()
    store = ScriptedStore(claim or claim_for())
    return store, composer, client, MinimalRunExecutor(store, composer, client, lease_owner="w1")


def outcome(store):
    return [e for e in store.events if e[0] in ("complete", "fail")]


def test_nothing_to_do_returns_false_and_writes_nothing():
    store, _, client, ex = setup()
    store.claim = None
    assert ex.execute_next() is False and store.events == [] and client.calls == 0


def test_happy_path_pins_version_before_the_model_and_completes_once():
    order = []
    store, composer, client, ex = setup()
    composer.behaviour.hook = lambda c, r: order.append(("model", list(store.events)))
    assert ex.execute_next() is True
    assert store.events == [("pin", 1), ("complete", "answer for tenant-a/" + "tkt_" + "2" * 32)]
    assert order == [("model", [("pin", 1)])]  # the pin was already recorded when the model ran
    assert client.calls == 1


@pytest.mark.parametrize(
    "configs, expected",
    [
        (Configs(), TENANT_CONFIG_MISSING),
        (Configs(make_config(status="disabled")), TENANT_DISABLED),
        (Configs(make_config(profiles={"support": False, "other": True}, default="other")), PROFILE_UNAVAILABLE),
    ],
)
def test_refused_composition_fails_closed_and_the_model_is_never_called(configs, expected):  # T9
    store, _, client, ex = setup(configs)
    assert ex.execute_next() is True
    assert store.events == [("fail", expected)] and client.calls == 0


def test_composer_crash_is_a_closed_code_without_text(caplog):
    store, composer, client, ex = setup()
    composer.compose = lambda *a: (_ for _ in ()).throw(RuntimeError(SECRET))
    with caplog.at_level(logging.DEBUG):
        ex.execute_next()
    assert store.events == [("fail", COMPOSITION_ERROR)] and client.calls == 0
    assert SECRET not in caplog.text and "RuntimeError" in caplog.text


def test_composition_for_another_tenant_is_refused_before_pin_and_model():
    store, composer, client, ex = setup()
    composer.override = lambda c: Composition(**{**c.__dict__, "tenant_id": "tenant-b"})
    ex.execute_next()
    assert store.events == [("fail", TENANT_MISMATCH)] and client.calls == 0


def test_composition_for_another_profile_than_the_frozen_one_is_refused():
    store, composer, client, ex = setup(Configs(make_config(profiles={"support": True, "maint": True})),
                                        claim_for(profile="support"))
    composer.override = lambda c: Composition(**{**c.__dict__, "profile_name": "maint"})
    ex.execute_next()
    assert store.events == [("fail", PROFILE_UNAVAILABLE)] and client.calls == 0


def test_lost_fence_on_pin_writes_nothing_more_and_the_model_is_not_called():
    store, _, client, ex = setup()
    store.pin_result = False
    assert ex.execute_next() is True
    assert store.events == [("pin", 1)] and client.calls == 0


def test_failing_pin_is_a_closed_failure():
    store, _, client, ex = setup()
    store.pin_result = RuntimeError(SECRET)
    ex.execute_next()
    assert store.events == [("pin", 1), ("fail", COMPOSITION_ERROR)] and client.calls == 0


def test_runtime_exception_never_completes_and_leaks_no_text(caplog):
    store, composer, _, ex = setup()
    composer.behaviour.raises = ValueError(SECRET)
    with caplog.at_level(logging.DEBUG):
        ex.execute_next()
    assert outcome(store) == [("fail", "agent_execution_error")]
    assert SECRET not in caplog.text and SECRET not in repr(store.events)


def test_runtime_tenant_mismatch_maps_to_its_code():
    store, composer, _, ex = setup()
    composer.behaviour.raises = TenantMismatch()
    ex.execute_next()
    assert outcome(store) == [("fail", TENANT_MISMATCH)]


@pytest.mark.parametrize("status", [AgentRunStatus.FAILED, AgentRunStatus.RUNNING, None])
def test_a_trace_that_is_not_completed_is_never_a_success(status):
    store, composer, _, ex = setup()
    composer.behaviour.status = status
    ex.execute_next()
    assert outcome(store) == [("fail", RUN_NOT_COMPLETED)]


@pytest.mark.parametrize("answer", ["", "   \n", None, 42, b"bytes"])
def test_empty_or_non_string_answer_is_never_a_success(answer):
    store, composer, _, ex = setup()
    composer.behaviour.answer = lambda tenant, ticket: answer
    ex.execute_next()
    assert outcome(store) == [("fail", RUN_NOT_COMPLETED)]


def test_missing_last_run_is_never_a_success():
    store, composer, _, ex = setup()
    runtime = SimpleNamespace(run=lambda r: "answer", last_run=None)
    composer.new_runtime = lambda c, client: runtime
    ex.execute_next()
    assert outcome(store) == [("fail", RUN_NOT_COMPLETED)]


def test_lost_fence_on_complete_writes_no_fail_afterwards():
    store, _, _, ex = setup()
    store.complete_result = False
    ex.execute_next()
    assert [e[0] for e in store.events] == ["pin", "complete"]


def test_complete_write_error_becomes_a_closed_failure():
    store, _, _, ex = setup()
    store.complete_result = RuntimeError(SECRET)
    ex.execute_next()
    assert outcome(store)[-1] == ("fail", "agent_execution_error")


def test_failure_write_error_is_swallowed_and_never_raised(caplog):
    store, composer, _, ex = setup()
    composer.behaviour.raises = ValueError("x")
    store.fail_result = RuntimeError(SECRET)
    with caplog.at_level(logging.DEBUG):
        assert ex.execute_next() is True  # the run stays 'running' (documented), nothing escapes
    assert SECRET not in caplog.text


def test_every_written_failure_code_is_in_the_closed_set():
    store, composer, _, ex = setup()
    composer.behaviour.raises = KeyError("k")
    ex.execute_next()
    assert {e[1] for e in store.events if e[0] == "fail"} <= EXECUTION_FAILURE_CODES


def test_compose_receives_the_tenant_and_profile_of_the_claim_only():
    store, composer, _, ex = setup(Configs(make_config("tenant-z")), claim_for("tenant-z", "support"))
    ex.execute_next()
    assert composer.compose_calls == [("tenant-z", "support")]
