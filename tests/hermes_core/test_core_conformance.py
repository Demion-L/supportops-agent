"""E2P02-02: domain-independent security guarantees G1-G8, exercised through the core only.

The toy capability stands in for any domain. Other capabilities (SupportOps, the second domain)
are meant to be added to ``CAPABILITY_CASES`` so the same guarantees run against them.
"""

import json
import threading

import pytest
from core_toy_domain import (
    SECRET,
    Calls,
    FakeClient,
    build,
    call_item,
    make_capability,
    make_profile,
    request,
)

from hermes_core.contracts import Capability, PreStep, PreStepResult, RunRequest, ToolSpec, TrustedContext
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import AgentRuntime, ConcurrentRunError
from hermes_core.trace import AgentRunStatus, AgentStepType


def _read(item="a", name="read_item", call_id="c1"):
    return call_item(name, json.dumps({"item": item}), call_id)


def _dump(runtime) -> str:
    return json.dumps([s.model_dump(mode="json") for s in runtime.last_run.steps], default=str)


# --- the toy capability is the first row; add real capabilities here -----------------------
CAPABILITY_CASES = ["toy"]


@pytest.fixture(params=CAPABILITY_CASES)
def case(request):
    return request.param


# G1: a handler runs only after an explicit ALLOW
def test_g1_tool_outside_profile_allowlist_is_denied_and_handler_not_called(case):
    calls = Calls()
    rt = build(calls, client=FakeClient([_read()]), allowed_tools=frozenset())
    rt.run(request())
    assert calls.handled == []
    step = [s for s in rt.last_run.steps if s.step_type == AgentStepType.TOOL_EXECUTION][0]
    assert "authorization denied" in step.error


def test_g1_missing_or_broken_authority_denies(case):
    for patch in ({"context": None}, {"policy": None}):
        calls = Calls()
        rt = build(calls, client=FakeClient([_read()]))
        import dataclasses
        rt.reconfigure(dataclasses.replace(rt.profile, **patch))
        rt.run(request())
        assert calls.handled == []


def test_g1_approval_required_tool_never_executes(case):
    calls = Calls()
    rt = build(calls, client=FakeClient([call_item("write_item", '{"item": "a"}')]))
    rt.run(request())
    assert calls.handled == []
    step = [s for s in rt.last_run.steps if s.step_type == AgentStepType.TOOL_EXECUTION][0]
    assert "requires approval" in step.error


# G2: identity comes only from the TrustedContext
def test_g2_identity_is_injected_from_trusted_context(case):
    calls = Calls()
    rt = build(calls, client=FakeClient([_read()]))
    rt.run(request(owner="alice"))
    assert calls.handled == [("read", "a", "alice")]


def test_g2_model_cannot_supply_or_override_trusted_params(case):
    calls = Calls()
    forged = call_item("read_item", json.dumps({"item": "a", "owner_id": "mallory"}))
    rt = build(calls, client=FakeClient([forged]))
    rt.run(request(owner="alice"))
    assert calls.handled == []  # extra argument rejected by the schema: handler never reached


def test_g2_undeclared_trusted_key_rejects_the_run_before_any_state_change(case):
    rt = build()
    with pytest.raises(ValueError):
        rt.run(request(tenant_id="evil"))
    assert rt.last_run is None


def test_g2_identity_not_available_outside_a_run(case):
    calls = Calls()
    rt = build(calls, client=FakeClient([_read()]))
    rt.run(request(owner="alice"))
    calls.handled.clear()
    rt.execute_function_call(_read())  # stale state must grant nothing
    assert calls.handled == [("read", "a", None)]


# G3: exception text never leaves the handler boundary
def test_g3_handler_exception_text_is_not_exposed(case):
    rt = build(client=FakeClient([call_item("boom", '{"item": "a"}')]))
    rt.run(request())
    assert SECRET not in _dump(rt)
    assert SECRET not in json.dumps(rt.client.requests, default=str)


# G4: trace is metadata only; capability strings pass a closed vocabulary
def test_g4_capability_trace_strings_are_filtered_by_declared_vocabulary(case):
    rt = build(mode="leak")
    rt.run(request())
    dump = _dump(rt)
    assert SECRET not in dump
    step = rt.last_run.steps[0]
    assert step.output["level"] == "urgent" and step.output["note"] == "unrecognized_value"
    assert step.error == "unrecognized_value"


def test_g4_tool_arguments_and_results_are_not_traced(case):
    rt = build(client=FakeClient([_read(item="SYNTH_ARG_VALUE")]))
    rt.run(request())
    assert "SYNTH_ARG_VALUE" not in _dump(rt)


# G5: one active run per instance; nobody else reads its identity
def test_g5_concurrent_run_is_rejected(case):
    gate, inside = threading.Event(), threading.Event()

    class Blocking(FakeClient):
        def _create(self, **kw):
            inside.set()
            gate.wait(5)
            return super()._create(**kw)

    rt = build(client=Blocking())
    t = threading.Thread(target=lambda: rt.run(request()))
    t.start()
    assert inside.wait(5)
    try:
        with pytest.raises(ConcurrentRunError):
            rt.run(request())
        assert rt._trusted_state() is None  # foreign thread: no identity
    finally:
        gate.set()
        t.join()
    assert rt.last_run.status == AgentRunStatus.COMPLETED


# G6: the trace never stays RUNNING
def test_g6_failure_seals_the_trace_and_propagates(case):
    class Exploding(FakeClient):
        def _create(self, **kw):
            raise RuntimeError(SECRET)

    rt = build(client=Exploding())
    with pytest.raises(RuntimeError):
        rt.run(request())
    assert rt.last_run.status == AgentRunStatus.FAILED
    assert SECRET not in _dump(rt)


def test_g6_step_limit_fails_the_run(case):
    loop = FakeClient([_read()])
    loop._create = lambda **kw: __import__("types").SimpleNamespace(
        id="r", output=[_read()], output_text="", usage=None
    )
    loop.responses.create = loop._create
    rt = build(client=loop, max_steps=2)
    with pytest.raises(RuntimeError):
        rt.run(request())
    assert rt.last_run.status == AgentRunStatus.FAILED


# G7: a degrade pre-step ends the run with the fixed answer, no model, no tools
def test_g7_degrade_ends_run_without_model_or_tools(case):
    calls, client = Calls(), FakeClient([_read()])
    rt = build(calls, mode="degrade", client=client)
    assert rt.run(request()) == "Cannot process right now."
    assert client.requests == [] and calls.handled == []
    last = rt.last_run
    assert last.status == AgentRunStatus.COMPLETED
    assert last.summary()["degraded"] is True


def test_g7_unexpected_pre_step_exception_fails_run_without_leaking(case):
    class Bad:
        name, step_type, on_failure = "bad", AgentStepType.POLICY_DECISION, "continue"

        def run(self, req, prior):
            raise ValueError(SECRET)

    cap = Capability(id="bad", pre_steps=(Bad(),))
    from hermes_core.contracts import AgentProfile

    rt = AgentRuntime(FakeClient(), CapabilityRegistry([cap]).resolve(AgentProfile("a", ("bad",), frozenset(), "m")))
    with pytest.raises(ValueError):
        rt.run(RunRequest("s", "hi", TrustedContext({})))
    assert rt.last_run.status == AgentRunStatus.FAILED
    assert SECRET not in _dump(rt)


# G8: a capability cannot widen authority
def test_g8_declaring_a_tool_grants_nothing(case):
    calls = Calls()
    rt = build(calls, client=FakeClient([_read()]), allowed_tools=frozenset({"boom"}))
    rt.run(request())
    assert calls.handled == []


def test_g8_registry_result_cannot_be_mutated_after_assembly(case):
    rt = build()
    with pytest.raises(TypeError):
        rt.profile.tools["evil"] = object()
    with pytest.raises(AttributeError):
        rt.profile.context.allowed_tools.add("evil")  # frozenset


def test_g8_capability_never_receives_authority_objects(case):
    seen = {}

    class Spy:
        name, step_type, on_failure = "spy", AgentStepType.POLICY_DECISION, "continue"

        def run(self, req, prior):
            seen["req"], seen["prior"] = req, prior
            return PreStepResult(record=False)

    cap = Capability(id="spy", pre_steps=(Spy(),))
    from hermes_core.contracts import AgentProfile

    rt = AgentRuntime(FakeClient(), CapabilityRegistry([cap]).resolve(AgentProfile("a", ("spy",), frozenset(), "m")))
    rt.run(RunRequest("s", "hi", TrustedContext({})))
    assert not any(hasattr(seen["req"], a) for a in ("context", "policy", "allowed_tools"))


def test_trusted_context_is_immutable_and_validated():
    t = TrustedContext({"owner_id": "alice"})
    with pytest.raises(AttributeError):
        t.x = 1
    with pytest.raises(TypeError):
        t._values["owner_id"] = "bob"
    for bad in ({"Owner": "x"}, {"owner_id": ""}, {"owner_id": 5}, {1: "x"}):
        with pytest.raises(ValueError):
            TrustedContext(bad)
