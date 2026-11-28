"""E2P02-03: registry assembly is fail-closed and its result is immutable."""

import dataclasses

import pytest
from core_toy_domain import Args, Calls, LooseArgs, TriageStep, make_capability, make_profile

from hermes_core.contracts import AgentProfile, Capability, ToolSpec
from hermes_core.registry import CapabilityRegistry, RegistryError


def _reg(*caps):
    return CapabilityRegistry(list(caps))


def _tool(name="t", **kw):
    return ToolSpec(name, "d", kw.pop("model", Args), lambda **k: {}, **kw)


def test_resolves_and_exposes_only_declared_tools():
    resolved = _reg(make_capability(Calls())).resolve(make_profile())
    assert set(resolved.tools) == {"read_item", "write_item", "boom"}
    assert resolved.context.allowed_tools == {"read_item", "write_item", "boom"}
    assert resolved.model == "m-1" and resolved.max_steps == 4


def test_resolved_profile_and_collections_are_immutable():
    resolved = _reg(make_capability(Calls())).resolve(make_profile())
    with pytest.raises(dataclasses.FrozenInstanceError):
        resolved.model = "other"
    with pytest.raises(TypeError):
        resolved.tools["x"] = object()
    with pytest.raises(TypeError):
        resolved.tools["read_item"].trusted_params["owner_id"] = "evil"
    with pytest.raises(dataclasses.FrozenInstanceError):
        resolved.tools["read_item"].requires_approval = False


@pytest.mark.parametrize(
    "profile_kw",
    [
        dict(capabilities=("missing",)),
        dict(capabilities=("toy", "toy")),
        dict(allowed_tools=frozenset({"nonexistent"})),
        dict(agent_id=""),
        dict(model=""),
        dict(max_steps=0),
        dict(max_steps=True),
        dict(trusted_keys=frozenset()),  # tools reference owner_id, which is no longer declared
    ],
)
def test_invalid_profile_fails_closed(profile_kw):
    with pytest.raises(RegistryError):
        _reg(make_capability(Calls())).resolve(make_profile(**profile_kw))


def test_duplicate_capability_ids_rejected():
    with pytest.raises(RegistryError):
        _reg(make_capability(Calls()), make_capability(Calls()))


def test_tool_name_collision_between_capabilities_rejected():
    a = Capability(id="a", tools=(_tool("same"),))
    b = Capability(id="b", tools=(_tool("same"),))
    with pytest.raises(RegistryError):
        _reg(a, b).resolve(AgentProfile("x", ("a", "b"), frozenset(), "m"))


def test_arguments_model_must_forbid_extra_fields():
    cap = Capability(id="a", tools=(_tool("loose", model=LooseArgs),))
    with pytest.raises(RegistryError):
        _reg(cap).resolve(AgentProfile("x", ("a",), frozenset(), "m"))


def test_trusted_param_must_not_shadow_an_argument():
    cap = Capability(id="a", tools=(_tool("t", trusted_params={"item": "owner_id"}),))
    with pytest.raises(RegistryError):
        _reg(cap).resolve(AgentProfile("x", ("a",), frozenset(), "m", trusted_keys=frozenset({"owner_id"})))


def test_degrade_step_requires_degraded_response():
    cap = Capability(id="a", pre_steps=(TriageStep(),))
    with pytest.raises(RegistryError):
        _reg(cap).resolve(AgentProfile("x", ("a",), frozenset(), "m"))


def test_second_composer_and_duplicate_step_names_rejected():
    c1 = dataclasses.replace(make_capability(Calls()), id="c1", tools=())
    c2 = dataclasses.replace(make_capability(Calls()), id="c2", tools=())
    with pytest.raises(RegistryError):  # same composer slot + same pre-step name
        _reg(c1, c2).resolve(AgentProfile("x", ("c1", "c2"), frozenset(), "m"))


def test_capability_has_no_authority_fields():
    names = {f.name for f in dataclasses.fields(Capability)}
    assert not names & {"allowed_tools", "policy", "context", "context_override"}
