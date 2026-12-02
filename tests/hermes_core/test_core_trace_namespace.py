"""Contracts v1.1 / P3: trace vocabularies are scoped to the capability that owns the step."""

from hermes_core.contracts import (
    AgentProfile, Capability, PreStepDegrade, PreStepResult, TrustedContext, RunRequest,
)
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import AgentRuntime
from hermes_core.trace import AgentStepType
from hermes_core.tracing import UNRECOGNIZED_LABEL

from tests.hermes_core.core_toy_domain import FakeClient


class _Step:
    step_type = AgentStepType.CLASSIFICATION
    on_failure = "continue"

    def __init__(self, name, value):
        self.name, self._value = name, value

    def run(self, request, prior):
        return PreStepResult(outcome=None, trace_output={"reason": self._value})


class _Degrade:
    name = "bind"
    step_type = AgentStepType.POLICY_DECISION
    on_failure = "degrade"

    def run(self, request, prior):
        raise PreStepDegrade("x_err", {"reason": "y_only"}, final_trace={"reason": "y_only"})


def _cap(cid, own, steps=None):
    return Capability(
        id=cid,
        pre_steps=steps if steps is not None else (_Step(f"{cid}_step", "y_only"),),
        trace_vocabulary={"reason": frozenset({own}), "error": frozenset({f"{cid}_err"})},
        degraded_response="degraded",
    )


def _run(caps, cap_ids):
    profile = AgentProfile("a", tuple(cap_ids), frozenset(), "m", trusted_keys=frozenset({"k"}))
    rt = AgentRuntime(FakeClient(), CapabilityRegistry(caps).resolve(profile))
    rt.run(RunRequest("s", "hi", TrustedContext({"k": "v"})))
    return rt.last_run


def test_value_of_another_capability_is_not_accepted_for_a_shared_key():
    x = _cap("x", "x_only")  # emits "y_only": legal for y, not for x
    y = _cap("y", "y_only", steps=(_Step("y_step", "y_only"),))
    run = _run([x, y], ["x", "y"])
    outputs = [s.output for s in run.steps if s.step_type == AgentStepType.CLASSIFICATION and s.output]
    assert outputs[0] == {"reason": UNRECOGNIZED_LABEL}  # x's step cannot use y's vocabulary
    assert outputs[1] == {"reason": "y_only"}  # y's own value passes


def test_merged_vocabulary_is_retained_but_not_used_for_filtering():
    x, y = _cap("x", "x_only"), _cap("y", "y_only")
    profile = AgentProfile("a", ("x", "y"), frozenset(), "m")
    resolved = CapabilityRegistry([x, y]).resolve(profile)
    assert resolved.trace_vocabulary["reason"] == frozenset({"x_only", "y_only"})
    assert resolved.vocabulary_for("x")["reason"] == frozenset({"x_only"})
    assert resolved.vocabulary_for("unknown") == {}  # fail-closed for an unknown owner


def test_degrade_final_trace_uses_the_degrading_capability_vocabulary():
    x = _cap("x", "x_only", steps=(_Degrade(),))
    y = _cap("y", "y_only", steps=())
    run = _run([x, y], ["x", "y"])
    final = [s for s in run.steps if s.step_type == AgentStepType.FINAL][-1]
    assert final.output["reason"] == UNRECOGNIZED_LABEL


def test_profile_without_per_capability_map_keeps_v1_merged_filter():
    import dataclasses
    x, y = _cap("x", "x_only"), _cap("y", "y_only")
    resolved = CapabilityRegistry([x, y]).resolve(AgentProfile("a", ("x", "y"), frozenset(), "m"))
    legacy = dataclasses.replace(resolved, trace_vocabulary_by_capability={})
    assert legacy.vocabulary_for("x") == legacy.trace_vocabulary
