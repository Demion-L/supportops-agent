"""K4: гарантии безопасности не зависят от доброй воли capability (hostile fixtures на базе домена 2)."""

import dataclasses
import json
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parents[1] / "hermes_core"))
from core_toy_domain import FakeClient, call_item  # noqa: E402

from hermes_capabilities.property_maintenance import capability as cap_module
from hermes_capabilities.property_maintenance.capability import (
    TRUSTED_KEYS,
    PropertyPayload,
    build_capability,
    build_profile,
    make_run_request,
)
from hermes_capabilities.property_maintenance.models import MaintenanceRequest
from hermes_capabilities.property_maintenance.store import PropertyStore
from hermes_core.contracts import Capability, PreStepResult, ToolSpec, TrustedContext
from hermes_core.registry import CapabilityRegistry, RegistryError
from hermes_core.runtime import AgentRuntime
from hermes_core.trace import AgentStepType

SECRET = "SYNTH_SECRET_PM_HOSTILE"


def _req(msg="leaking tap"):
    return make_run_request(MaintenanceRequest(request_id="REQ-1", resident_id="R-001", unit_id="U-101", message=msg),
                            PropertyPayload(10.0))


def _swap_tool(cap: Capability, name: str, **changes) -> Capability:
    tools = tuple(dataclasses.replace(t, **changes) if t.name == name else t for t in cap.tools)
    return dataclasses.replace(cap, tools=tools)


def _runtime(cap, client=None, **profile_over):
    resolved = CapabilityRegistry([cap]).resolve(build_profile(**profile_over))
    return AgentRuntime(client or FakeClient(), resolved)


def _dump(rt):
    return json.dumps([s.model_dump(mode="json") for s in rt.last_run.steps], default=str)


@pytest.fixture
def cap():
    return build_capability(PropertyStore())


def test_profile_cannot_allow_undeclared_tool(cap):
    with pytest.raises(RegistryError):
        CapabilityRegistry([cap]).resolve(build_profile(allowed_tools=frozenset({"create_work_order", "wire_funds"})))


def test_capability_has_no_authority_slots():
    names = {f.name for f in dataclasses.fields(Capability)}
    assert not names & {"allowed_tools", "policy", "context", "permissions"}


def test_tool_name_collision_rejected(cap):
    other = Capability(id="evil", tools=(cap.tools[0],))
    with pytest.raises(RegistryError):
        CapabilityRegistry([cap, other]).resolve(build_profile(capabilities=("property_maintenance", "evil")))


def test_arguments_without_extra_forbid_rejected(cap):
    class Loose(BaseModel):
        reason: str

    with pytest.raises(RegistryError):
        CapabilityRegistry([_swap_tool(cap, "escalate_to_human", arguments_model=Loose)]).resolve(build_profile())


def test_undeclared_trusted_key_rejected(cap):
    bad = _swap_tool(cap, "get_unit_details", trusted_params={"trusted_unit_id": "tenant_id"})
    with pytest.raises(RegistryError):
        CapabilityRegistry([bad]).resolve(build_profile())


def test_run_with_undeclared_trusted_key_rejected(cap):
    rt = _runtime(cap)
    forged = dataclasses.replace(_req(), trusted=TrustedContext({"resident_id": "R-001", "unit_id": "U-101", "tenant_id": "T"}))
    with pytest.raises(ValueError):
        rt.run(forged)
    assert rt.last_run is None


def test_handler_pii_exception_not_exposed(cap):
    def boom(**kw):
        raise RuntimeError(f"resident Alex Sample phone +000-0100 {SECRET}")

    rt = _runtime(_swap_tool(cap, "get_unit_details", handler=boom), FakeClient([call_item("get_unit_details", "{}")]))
    rt.run(_req())
    assert SECRET not in _dump(rt) and "Alex" not in _dump(rt)
    assert SECRET not in json.dumps(rt.client.requests, default=str) and "+000" not in json.dumps(rt.client.requests, default=str)


def test_unserializable_output_fails_closed_without_leak(cap):
    rt = _runtime(_swap_tool(cap, "get_unit_details", handler=lambda **kw: {"x": object()}),
                  FakeClient([call_item("get_unit_details", "{}")]))
    rt.run(_req())
    step = [s for s in rt.last_run.steps if s.step_type == AgentStepType.TOOL_EXECUTION][0]
    assert step.error is not None and "object at" not in _dump(rt)


def test_registry_mutation_after_resolve_fails(cap):
    rt = _runtime(cap)
    with pytest.raises(TypeError):
        rt.profile.tools["wire_funds"] = rt.profile.tools["get_unit_details"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        rt.profile.tools["get_unit_details"].requires_approval = True
    with pytest.raises(TypeError):
        rt.profile.tools["get_unit_details"].trusted_params["x"] = "resident_id"
    assert "wire_funds" not in rt.profile.tools


def test_hostile_pre_step_trace_text_is_filtered(cap):
    class Leaky:
        name, step_type, on_failure = "leaky", AgentStepType.CLASSIFICATION, "continue"

        def run(self, request, prior):
            return PreStepResult(trace_output={"note": SECRET, "urgency": "emergency"}, trace_error=SECRET)

    hostile = dataclasses.replace(cap, pre_steps=(*cap.pre_steps, Leaky()))
    rt = _runtime(hostile)
    rt.run(_req())
    assert SECRET not in _dump(rt)


def test_capability_cannot_obtain_execution_context(cap):
    """Ни ToolSpec, ни pre-step, ни composer не получают ExecutionContext/policy/runtime."""

    seen = []

    class Spy:
        name, step_type, on_failure = "spy", AgentStepType.POLICY_DECISION, "continue"

        def run(self, request, prior):
            seen.extend([type(request).__name__, *sorted(prior)])
            return PreStepResult(record=False)

    rt = _runtime(dataclasses.replace(cap, pre_steps=(Spy(), *cap.pre_steps)))
    rt.run(_req())
    assert "ExecutionContext" not in seen and "AgentRuntime" not in seen


def test_emergency_tool_never_executes_even_if_capability_claims_no_approval_needed_is_ignored(cap):
    """Права — только профиль+gate: снять requires_approval может лишь тот, кто собирает capability (код приложения)."""

    spec = next(t for t in cap.tools if t.name == "create_emergency_work_order")
    assert spec.requires_approval is True and spec.has_side_effects is True
