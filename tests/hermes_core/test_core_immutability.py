"""G8 boundary: ResolvedProfile / Capability / TrustedContext cannot be changed through supported
interfaces (attribute assignment, item assignment, mutating container methods).

Not claimed: isolation from arbitrary hostile Python (``object.__setattr__``, mutating class
attributes such as an ``arguments_model``, introspection). That needs a sandbox, which is out of
scope (see docs/hermes/phase02/HANDOFF-core-contracts.md).
"""

import pytest
from core_toy_domain import Calls, build, make_capability, request

from hermes_core.contracts import Capability


def _blocked(action):
    with pytest.raises((AttributeError, TypeError, ValueError)):
        action()


def test_resolved_profile_is_deeply_immutable_through_supported_interfaces():
    p = build().profile
    _blocked(lambda: setattr(p, "model", "x"))
    _blocked(lambda: p.tools.__setitem__("x", 1))
    _blocked(lambda: p.tools.pop("boom"))
    _blocked(lambda: setattr(p.tools["boom"], "requires_approval", True))
    _blocked(lambda: p.tools["read_item"].trusted_params.__setitem__("a", "b"))
    _blocked(lambda: setattr(p.context, "agent_id", "x"))
    _blocked(lambda: p.context.allowed_tools.add("x"))
    _blocked(lambda: p.trace_vocabulary.__setitem__("k", frozenset()))
    _blocked(lambda: p.trace_vocabulary["level"].add("x"))
    _blocked(lambda: p.trusted_keys.add("x"))
    _blocked(lambda: p.pre_steps.append(1))


def test_capability_and_trusted_context_are_immutable():
    cap = make_capability(Calls())
    _blocked(lambda: setattr(cap, "id", "x"))
    _blocked(lambda: cap.tools.append(1))
    _blocked(lambda: cap.trace_vocabulary.__setitem__("k", frozenset()))
    t = request().trusted
    _blocked(lambda: setattr(t, "_values", {}))
    _blocked(lambda: t._values.__setitem__("owner_id", "bob"))


def test_inputs_are_copied_so_later_mutation_of_the_source_changes_nothing():
    src = {"level": frozenset({"urgent"})}
    cap = Capability(id="z", trace_vocabulary=src)
    src["level"] = frozenset({"EVIL"})
    assert cap.trace_vocabulary["level"] == frozenset({"urgent"})
