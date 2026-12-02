"""Configurable Capability Registry (HERMES-E2P02-03).

``CapabilityRegistry`` holds the available capabilities; ``resolve(profile)`` is the single
assembly point and returns an immutable ``ResolvedProfile``. Every check below fails closed at
assembly time (``RegistryError``) - never at run time and never by silently dropping something.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from pydantic import BaseModel

from hermes_core.authorization import ExecutionContext, ToolAuthorizationPolicy
from hermes_core.contracts import AgentProfile, Capability, FinalComposer, PreStep
from hermes_core.tools import ToolSpec

__all__ = ["CapabilityRegistry", "RegistryError", "ResolvedPreStep", "ResolvedProfile"]


class RegistryError(ValueError):
    """Invalid capability or profile configuration (messages carry names, never data)."""


@dataclass(frozen=True)
class ResolvedPreStep:
    step: PreStep
    capability_id: str
    degraded_response: str | None  # only meaningful for on_failure == "degrade"


@dataclass(frozen=True)
class ResolvedProfile:
    """Immutable, ready-to-run configuration. ``context``/``policy`` are held by the core only."""

    agent_id: str
    tools: Mapping[str, ToolSpec]
    context: ExecutionContext | None
    policy: ToolAuthorizationPolicy | None
    pre_steps: tuple[ResolvedPreStep, ...]
    composer: FinalComposer | None
    trace_vocabulary: Mapping[str, frozenset[str]]
    model: str
    max_steps: int
    trusted_keys: frozenset[str]
    # Contracts v1.1 (HERMES-E2P03, P3): closed trace vocabularies per owning capability. A trace
    # value emitted on behalf of a capability is checked against ITS vocabulary only. The merged
    # ``trace_vocabulary`` above is kept for readers; it is no longer used to filter when this
    # mapping is present. A profile built without it (empty mapping) keeps the v1 merged filter.
    trace_vocabulary_by_capability: Mapping[str, Mapping[str, frozenset[str]]] = MappingProxyType({})
    composer_capability_id: str | None = None

    def vocabulary_for(self, capability_id: str | None) -> Mapping[str, frozenset[str]]:
        """Vocabulary that may filter trace data of ``capability_id`` (fail-closed when unknown)."""

        if not self.trace_vocabulary_by_capability:
            return self.trace_vocabulary
        return self.trace_vocabulary_by_capability.get(capability_id, _EMPTY_VOCABULARY)


_EMPTY_VOCABULARY: Mapping[str, frozenset[str]] = MappingProxyType({})


def _check_tool(spec: ToolSpec, trusted_keys: frozenset[str]) -> None:
    if not isinstance(spec, ToolSpec) or not spec.name or not callable(spec.handler):
        raise RegistryError("invalid tool spec")
    model = spec.arguments_model
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise RegistryError(f"tool {spec.name}: arguments_model must be a pydantic model")
    if model.model_config.get("extra") != "forbid":
        raise RegistryError(f"tool {spec.name}: arguments_model must forbid extra fields")
    for kwarg, key in spec.trusted_params.items():
        if key not in trusted_keys:
            raise RegistryError(f"tool {spec.name}: undeclared trusted key {key!r}")
        if kwarg in model.model_fields:
            raise RegistryError(f"tool {spec.name}: trusted param {kwarg!r} shadows an argument")


class CapabilityRegistry:
    """Immutable set of available capabilities, unique by id."""

    def __init__(self, capabilities: Sequence[Capability]):
        by_id: dict[str, Capability] = {}
        for cap in capabilities:
            if not isinstance(cap, Capability) or not cap.id:
                raise RegistryError("invalid capability")
            if cap.id in by_id:
                raise RegistryError(f"duplicate capability id {cap.id!r}")
            by_id[cap.id] = cap
        self._capabilities: Mapping[str, Capability] = MappingProxyType(by_id)

    @property
    def capability_ids(self) -> frozenset[str]:
        return frozenset(self._capabilities)

    def resolve(self, profile: AgentProfile) -> ResolvedProfile:
        if not profile.agent_id:
            raise RegistryError("agent_id is required")
        if not profile.model:
            raise RegistryError("model is required")
        if type(profile.max_steps) is not int or profile.max_steps < 1:
            raise RegistryError("max_steps must be a positive integer")
        if len(set(profile.capabilities)) != len(profile.capabilities):
            raise RegistryError("duplicate capability in profile")

        selected: list[Capability] = []
        for cap_id in profile.capabilities:
            cap = self._capabilities.get(cap_id)
            if cap is None:
                raise RegistryError(f"unknown capability {cap_id!r}")
            selected.append(cap)

        tools: dict[str, ToolSpec] = {}
        pre_steps: list[ResolvedPreStep] = []
        step_names: set[str] = set()
        composer: FinalComposer | None = None
        vocabulary: dict[str, frozenset[str]] = {}
        by_capability: dict[str, Mapping[str, frozenset[str]]] = {}
        composer_capability_id: str | None = None

        for cap in selected:
            for spec in cap.tools:
                _check_tool(spec, profile.trusted_keys)
                if spec.name in tools:
                    raise RegistryError(f"duplicate tool name {spec.name!r}")
                tools[spec.name] = spec
            for step in cap.pre_steps:
                if step.name in step_names:
                    raise RegistryError(f"duplicate pre-step {step.name!r}")
                if step.on_failure not in ("degrade", "continue"):
                    raise RegistryError(f"pre-step {step.name}: invalid on_failure")
                if step.on_failure == "degrade" and not cap.degraded_response:
                    raise RegistryError(
                        f"pre-step {step.name}: degrade requires a degraded_response"
                    )
                step_names.add(step.name)
                pre_steps.append(ResolvedPreStep(step, cap.id, cap.degraded_response))
            if cap.composer is not None:
                if composer is not None:
                    raise RegistryError("more than one final composer")
                composer = cap.composer
                composer_capability_id = cap.id
            by_capability[cap.id] = MappingProxyType(dict(cap.trace_vocabulary))
            for key, values in cap.trace_vocabulary.items():
                vocabulary[key] = vocabulary.get(key, frozenset()) | values

        unknown = profile.allowed_tools - tools.keys()
        if unknown:
            raise RegistryError(f"allowed_tools not provided by any capability: {sorted(unknown)}")

        return ResolvedProfile(
            agent_id=profile.agent_id,
            tools=MappingProxyType(dict(tools)),
            context=ExecutionContext(
                agent_id=profile.agent_id, allowed_tools=profile.allowed_tools
            ),
            policy=profile.policy,
            pre_steps=tuple(pre_steps),
            composer=composer,
            trace_vocabulary=MappingProxyType(vocabulary),
            model=profile.model,
            max_steps=profile.max_steps,
            trusted_keys=profile.trusted_keys,
            trace_vocabulary_by_capability=MappingProxyType(by_capability),
            composer_capability_id=composer_capability_id,
        )
