"""Conformance G1–G8 (PHASE-02-PLAN §3) для capability второго домена.

Те же гарантии, что `tests/hermes_core/test_core_conformance.py` проверяет на toy-домене, но через
Property Maintenance. Файл общий для K4; `tests/hermes_core/**` не изменяется (K3).
"""

import dataclasses
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "hermes_core"))
from core_toy_domain import FakeClient, call_item  # noqa: E402

from hermes_capabilities.property_maintenance.capability import (
    PropertyPayload,
    build_runtime,
    make_run_request,
)
from hermes_capabilities.property_maintenance.models import MaintenanceRequest
from hermes_capabilities.property_maintenance.store import PropertyStore
from hermes_core.runtime import ConcurrentRunError
from hermes_core.trace import AgentRunStatus, AgentStepType

TAP = json.dumps({"category": "plumbing", "urgency": "routine", "description": "tap", "estimated_cost": 50})


def req(msg="leaking tap", unit="U-101", resident="R-001"):
    return make_run_request(MaintenanceRequest(request_id="REQ-1", resident_id=resident, unit_id=unit, message=msg), PropertyPayload(10.0))


def rt_with(calls=(), store=None, wrap=None, **over):
    store = store or PropertyStore()
    return build_runtime(FakeClient(list(calls)), store, wrap, **over), store


def dump(rt):
    return json.dumps([s.model_dump(mode="json") for s in rt.last_run.steps], default=str)


def tool_steps(rt):
    return [s for s in rt.last_run.steps if s.step_type == AgentStepType.TOOL_EXECUTION]


# G1
def test_g1_tool_outside_allowlist_denied():
    rt, store = rt_with([call_item("create_work_order", TAP)], allowed_tools=frozenset({"get_unit_details"}))
    rt.run(req())
    assert store.work_orders == {} and "authorization denied" in tool_steps(rt)[0].error


@pytest.mark.parametrize("patch", [{"context": None}, {"policy": None}])
def test_g1_missing_authority_denies(patch):
    rt, store = rt_with([call_item("create_work_order", TAP)])
    rt.reconfigure(dataclasses.replace(rt.profile, **patch))
    rt.run(req())
    assert store.work_orders == {}


def test_g1_approval_required_never_executes():
    rt, store = rt_with([call_item("create_emergency_work_order", json.dumps({"category": "gas", "description": "g", "estimated_cost": 1}))])
    rt.run(req("gas smell"))
    assert store.work_orders == {} and "requires approval" in tool_steps(rt)[0].error


# G2
def test_g2_identity_from_trusted_context_only():
    seen = []
    rt, store = rt_with([call_item("create_work_order", TAP)], wrap=lambda n, h: (lambda **kw: (seen.append(kw), h(**kw))[1]))
    rt.run(req())
    assert seen[0]["trusted_unit_id"] == "U-101" and seen[0]["trusted_resident_id"] == "R-001"
    assert next(iter(store.work_orders.values())).unit_id == "U-101"


def test_g2_model_cannot_override_trusted_params():
    forged = json.dumps({"category": "plumbing", "urgency": "routine", "description": "x", "estimated_cost": 1, "trusted_unit_id": "U-202"})
    rt, store = rt_with([call_item("create_work_order", forged)])
    rt.run(req())
    assert store.work_orders == {}


def test_g2_identity_unavailable_outside_run():
    seen = []
    rt, _ = rt_with([call_item("get_unit_details", "{}")], wrap=lambda n, h: (lambda **kw: (seen.append(kw), h(**kw))[1]))
    rt.run(req())
    seen.clear()
    rt.execute_function_call(call_item("get_unit_details", "{}"))
    assert all(v is None for v in seen[0].values())


# G3
def test_g3_exception_text_not_exposed():
    def boom(name, h):
        def inner(**kw):
            raise RuntimeError("Alex Sample SYNTH_SECRET_G3")
        return inner

    rt, _ = rt_with([call_item("get_unit_details", "{}")], wrap=boom)
    rt.run(req())
    blob = dump(rt) + json.dumps(rt.client.requests, default=str)
    assert "SYNTH_SECRET_G3" not in blob and "Alex" not in blob


# G4
def test_g4_trace_metadata_only():
    rt, _ = rt_with([call_item("get_unit_details", "{}")])
    rt.run(req("leaking tap, Alex Sample +000-0100"))
    assert "Alex" not in dump(rt) and "+000" not in dump(rt)


# G5
def test_g5_concurrent_run_rejected():
    gate, inside = threading.Event(), threading.Event()

    class Blocking(FakeClient):
        def _create(self, **kw):
            inside.set()
            gate.wait(5)
            return super()._create(**kw)

    rt = build_runtime(Blocking(), PropertyStore())
    t = threading.Thread(target=lambda: rt.run(req()))
    t.start()
    assert inside.wait(5)
    try:
        with pytest.raises(ConcurrentRunError):
            rt.run(req())
    finally:
        gate.set()
        t.join()


# G6
def test_g6_trace_never_left_running_on_failure():
    class Boom(FakeClient):
        def _create(self, **kw):
            raise RuntimeError("provider down")

    rt = build_runtime(Boom(), PropertyStore())
    with pytest.raises(RuntimeError):
        rt.run(req())
    assert rt.last_run.status == AgentRunStatus.FAILED


# G7
def test_g7_degrade_step_failure_means_no_llm_no_tools():
    client = FakeClient([call_item("create_work_order", TAP)])
    store = PropertyStore()
    rt = build_runtime(client, store)
    rt.run(req(unit="U-202", resident="R-001"))
    assert client.requests == [] and store.work_orders == {} and rt.last_run.summary()["degraded"]


# G8: capability не получает права; профиль — единственный источник (детально: test_hostile_capability.py)
def test_g8_effective_tools_are_profile_allowlist_subset():
    rt, _ = rt_with(allowed_tools=frozenset({"get_unit_details"}))
    assert set(rt.profile.context.allowed_tools) == {"get_unit_details"}
