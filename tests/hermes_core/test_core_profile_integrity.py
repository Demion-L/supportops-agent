"""Execution profile integrity: the authority profile cannot be swapped during an active run.

``AgentRuntime.profile`` is read-only; the only way to replace it is ``reconfigure`` (application
code, between runs). Scope: supported interfaces. Not claimed: protection from hostile Python
inside the trusted process (``object.__setattr__``, ``_profile`` access) - sandbox is out of scope.
"""

import dataclasses
import json
import threading

import pytest
from core_toy_domain import Calls, FakeClient, build, call_item, request

from hermes_core.registry import ResolvedProfile
from hermes_core.runtime import ConcurrentRunError
from hermes_core.trace import AgentRunStatus


def test_profile_cannot_be_assigned():
    rt = build()
    with pytest.raises(AttributeError):
        rt.profile = rt.profile


def test_reconfigure_during_an_active_run_is_refused_and_authority_is_unchanged():
    calls = Calls()
    gate, inside = threading.Event(), threading.Event()

    class Blocking(FakeClient):
        def _create(self, **kw):
            inside.set()
            gate.wait(5)
            return super()._create(**kw)

    rt = build(calls, client=Blocking([call_item("read_item", json.dumps({"item": "a"}))]))
    original = rt.profile
    widened = dataclasses.replace(original, context=None, policy=None)
    t = threading.Thread(target=lambda: rt.run(request()))
    t.start()
    assert inside.wait(5)
    try:
        with pytest.raises(ConcurrentRunError):
            rt.reconfigure(widened)
        assert rt.profile is original
    finally:
        gate.set()
        t.join()
    assert rt.last_run.status == AgentRunStatus.COMPLETED
    assert calls.handled == [("read", "a", "alice")]  # the run used the original authority


def test_reconfigure_between_runs_takes_effect_and_missing_authority_fails_closed():
    calls = Calls()
    rt = build(calls, client=FakeClient([call_item("read_item", json.dumps({"item": "a"}))]))
    rt.reconfigure(dataclasses.replace(rt.profile, context=None))
    rt.run(request())
    assert calls.handled == []  # no context -> deny; handler never reached


def test_reconfigure_rejects_anything_but_a_resolved_profile():
    rt = build()
    for bad in (None, {"context": None}, object()):
        with pytest.raises(TypeError):
            rt.reconfigure(bad)
    assert isinstance(rt.profile, ResolvedProfile)
