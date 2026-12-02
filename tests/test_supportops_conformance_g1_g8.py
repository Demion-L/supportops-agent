"""Conformance G1-G8 executed against the *real* SupportOps capability (not a stub).

Same guarantees as ``tests/hermes_core/test_core_conformance.py`` (toy domain) and
``tests/property_maintenance/test_conformance_g1_g8.py`` (second domain). Everything here runs
through ``SupportAgent`` -> ``AgentRuntime`` with the real SupportOps tools, pre-steps, composer
and trace vocabulary; only the LLM client and the classifier are scripted.
"""

import dataclasses
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "hermes_core"))
from core_toy_domain import FakeClient, call_item  # noqa: E402

from hermes_capabilities.supportops.agent import SupportAgent
from hermes_capabilities.supportops.authorization import support_agent_context
from hermes_capabilities.supportops.capability import support_capability
from hermes_capabilities.supportops.tools import support_tools, tools_by_name, with_tool, wrap_tools
from hermes_core.contracts import RunRequest, TrustedContext
from hermes_core.executor import execute_tool_call
from hermes_core.runtime import AgentRuntime, ConcurrentRunError
from hermes_core.trace import AgentRunStatus, AgentStepType
from supportops_agent.business.store import SupportStore
from supportops_agent.business.refund_evaluation import default_refund_evaluator
from supportops_agent.classification import ClassificationError, ClassificationResult, TicketClassification
from supportops_agent.models import SupportTicket

SECRET = "SYNTH_SECRET_G3_SUPPORT"
OWN, FOREIGN = "order_001", "order_002"  # order_002 belongs to customer_002
CASE = json.dumps({"reason": "damaged", "priority": "high"})


STORE = SupportStore()


@pytest.fixture(autouse=True)
def _fresh_store():
    global STORE
    STORE = SupportStore()  # each test: its own empty business state


class Classifier:
    def __init__(self, exc=None):
        self.exc = exc

    def classify(self, ticket):
        if self.exc:
            raise self.exc
        return ClassificationResult(TicketClassification.fallback(), model="gpt-4.1-mini")


def ticket(message="please help", customer="customer_001"):
    return SupportTicket(ticket_id="t1", customer_id=customer, message=message)


def agent(calls=(), *, context=None, classifier=None, evaluator=None, tools=None, client=None):
    context = context if context is not None else support_agent_context()
    client = client or FakeClient(list(calls))
    return SupportAgent(
        client, classifier, context=context, refund_evaluator=evaluator,
        tools=tools if tools is not None else support_tools(STORE), store=STORE,
    )


def dump(a) -> str:
    return json.dumps([s.model_dump(mode="json") for s in a.last_run.steps], default=str)


def tool_steps(a):
    return [s for s in a.last_run.steps if s.step_type == AgentStepType.TOOL_EXECUTION]


# ---- the suite really runs the SupportOps capability -------------------------------------
def test_suite_exercises_the_real_support_capability():
    a = agent(classifier=Classifier(), evaluator=default_refund_evaluator())
    assert set(a.profile.tools) == {t.name for t in support_tools(STORE)} and len(support_tools(STORE)) == 5
    assert [r.step.name for r in a.profile.pre_steps] == ["classification", "refund_evaluation"]
    assert a.profile.composer is not None
    cap = support_capability(Classifier(), default_refund_evaluator())
    assert cap.id == "supportops" and cap.degraded_response


# ---- G1 -----------------------------------------------------------------------------------
def test_g1_tool_outside_allowlist_is_denied_and_store_untouched():
    from hermes_core.authorization import ExecutionContext

    ctx = ExecutionContext(agent_id="a", allowed_tools=frozenset({"lookup_order"}))
    a = agent([call_item("create_support_case", CASE)], context=ctx)
    a.run(ticket())
    assert STORE.cases_snapshot() == {} and "authorization denied" in tool_steps(a)[0].error


@pytest.mark.parametrize("field,value", [("context", None), ("policy", None)])
def test_g1_missing_authority_denies(field, value):
    a = agent([call_item("create_support_case", CASE)])
    a.reconfigure(dataclasses.replace(a.profile, **{field: value}))
    a.run(ticket())
    assert STORE.cases_snapshot() == {}


def test_g1_approval_required_tool_never_executes():
    a = agent([call_item("create_support_case", CASE)], tools=with_tool(support_tools(STORE), "create_support_case", requires_approval=True))
    a.run(ticket())
    assert STORE.cases_snapshot() == {} and "requires approval" in tool_steps(a)[0].error


# ---- G2 -----------------------------------------------------------------------------------
def test_g2_identity_comes_from_trusted_context_not_from_the_model():
    a = agent([call_item("lookup_order", json.dumps({"order_id": FOREIGN}))])
    a.run(ticket(customer="customer_001"))
    seen = a.client.requests[1]["input"][0]["output"]
    assert "customer_002" not in seen and "UPS-0002" not in seen  # foreign object is not disclosed


def test_g2_forged_identity_argument_is_rejected_before_the_handler():
    seen = []
    tools = wrap_tools(support_tools(STORE), lambda n, h: (lambda **kw: (seen.append(kw), h(**kw))[1]))
    forged = json.dumps({"order_id": OWN, "trusted_customer_id": "customer_002"})
    a = agent([call_item("lookup_order", forged)], tools=tools)
    a.run(ticket())
    assert seen == [] and "Invalid arguments" in tool_steps(a)[0].error


def test_g2_undeclared_trusted_key_rejects_the_run():
    a = agent()
    req = RunRequest("t1", "hi", TrustedContext({"customer_id": "customer_001", "tenant_id": "x"}))
    with pytest.raises(ValueError):
        AgentRuntime.run(a, req)
    assert a.last_run is None


def test_g2_identity_unavailable_outside_a_run():
    a = agent()
    out = a.execute_function_call(call_item("lookup_order", json.dumps({"order_id": OWN}))).output
    assert out == {"outcome": "identity_verification_required"}


# ---- G3 -----------------------------------------------------------------------------------
def test_g3_handler_exception_text_is_not_exposed():
    def boom(name, handler):
        def inner(**kw):
            raise RuntimeError(f"db password {SECRET}")

        return inner

    a = agent([call_item("lookup_order", json.dumps({"order_id": OWN}))], tools=wrap_tools(support_tools(STORE), boom))
    answer = a.run(ticket())
    assert SECRET not in dump(a) + json.dumps(a.client.requests, default=str) + answer


# ---- G4 -----------------------------------------------------------------------------------
def test_g4_trace_is_metadata_only_and_strings_come_from_the_vocabulary():
    pii = "my email is jane.doe@example.invalid card 4111111111111111"
    a = agent([call_item("lookup_order", json.dumps({"order_id": OWN}))], classifier=Classifier(), evaluator=default_refund_evaluator())
    a.run(ticket(pii))
    blob = dump(a)
    assert "jane.doe" not in blob and "4111111111111111" not in blob and "UPS-0001" not in blob
    vocab = a.profile.trace_vocabulary
    for step in a.last_run.steps:
        if step.step_type in (AgentStepType.CLASSIFICATION, AgentStepType.POLICY_DECISION):
            for key, value in (step.output or {}).items():
                for v in value if isinstance(value, list) else [value]:
                    if isinstance(v, str):
                        assert v in vocab.get(key, ()), (key, v)


# ---- G5 -----------------------------------------------------------------------------------
def test_g5_concurrent_run_is_rejected_and_reconfigure_is_refused_mid_run():
    gate, inside = threading.Event(), threading.Event()

    class Blocking(FakeClient):
        def _create(self, **kw):
            inside.set()
            gate.wait(5)
            return super()._create(**kw)

    a = agent(client=Blocking())
    t = threading.Thread(target=lambda: a.run(ticket()))
    t.start()
    assert inside.wait(5)
    try:
        with pytest.raises(ConcurrentRunError):
            a.run(ticket())
        with pytest.raises(ConcurrentRunError):
            a.context = None  # authority cannot be swapped during the run
        assert a._trusted_state() is None  # foreign thread sees no identity
    finally:
        gate.set()
        t.join()
    assert a.last_run.status == AgentRunStatus.COMPLETED and a.context is not None
    a.classifier = Classifier()  # a later rebuild must not pick up the refused change
    assert a.profile.context is a.context and a.context is not None


# ---- G6 -----------------------------------------------------------------------------------
def test_g6_failure_seals_the_trace_without_leaking():
    class Boom(FakeClient):
        def _create(self, **kw):
            raise RuntimeError(SECRET)

    a = agent(client=Boom())
    with pytest.raises(RuntimeError):
        a.run(ticket())
    assert a.last_run.status == AgentRunStatus.FAILED and SECRET not in dump(a)


# ---- G7 -----------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["api_error", "invalid_output"])
def test_g7_classification_failure_means_no_model_no_tools_no_cases(kind):
    client = FakeClient([call_item("create_support_case", CASE)])
    a = agent(client=client, classifier=Classifier(ClassificationError(kind, SECRET)))
    answer = a.run(ticket())
    assert client.requests == [] and STORE.cases_snapshot() == {}
    assert a.last_run.summary()["degraded"] is True and SECRET not in dump(a) + answer


# ---- G8 -----------------------------------------------------------------------------------
def test_g8_declaring_tools_grants_nothing_and_capability_holds_no_authority():
    from hermes_core.authorization import ExecutionContext

    ctx = ExecutionContext(agent_id="a", allowed_tools=frozenset({"lookup_customer"}))
    a = agent([call_item("create_support_case", CASE)], context=ctx)
    assert len(a.profile.tools) == 5  # all declared by the capability...
    a.run(ticket())
    assert STORE.cases_snapshot() == {}  # ...but only the application's allow-list grants anything
    names = {f.name for f in dataclasses.fields(support_capability(None, None))}
    assert not names & {"allowed_tools", "policy", "context"}


def test_g8_resolved_profile_cannot_be_mutated_through_supported_interfaces():
    p = agent().profile
    for action in (
        lambda: setattr(p, "model", "x"),
        lambda: p.tools.__setitem__("x", 1),
        lambda: setattr(p.tools["create_support_case"], "requires_approval", False),
        lambda: p.context.allowed_tools.add("x"),
    ):
        with pytest.raises((AttributeError, TypeError, ValueError)):
            action()


def test_g8_execute_through_core_with_foreign_trusted_identity_only_sees_own_data():
    from hermes_core.executor import build_tool_call
    from hermes_capabilities.supportops.tools import tools_by_name

    call = build_tool_call(tools_by_name(support_tools(STORE)), call_id="c", name="lookup_order", arguments={"order_id": FOREIGN})
    res = execute_tool_call(call, tools_by_name(support_tools(STORE)), support_agent_context(), trusted={"customer_id": "customer_001"})
    assert res.output is None or "customer_002" not in json.dumps(res.output)
