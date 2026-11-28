"""Capability contracts (HERMES-E2P02-02).

Trust boundary
--------------
* ``TrustedContext`` is the only carrier of verified identity. It is created by *application*
  code (the HTTP/service layer or a composition root) from an authenticated session, never from
  request text, LLM output, tool arguments or a capability declaration. Capabilities may *read*
  it through ``RunRequest``; they cannot change it (immutable) and cannot add keys: a run is
  rejected when it carries a key the ``AgentProfile`` did not declare in ``trusted_keys``.
* Permissions live in ``AgentProfile`` (application configuration), never in a ``Capability``.
  A capability only *declares* tools; the effective authority is the profile's allow-list,
  evaluated by the Authorization Gate. Capabilities never receive ``ExecutionContext`` or the
  policy object.
* ``RunRequest.payload`` is opaque, **untrusted** domain input handed to the capability's
  pre-steps; it never feeds identity or authorization.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, Protocol

from hermes_core.authorization import AllowListPolicy, ToolAuthorizationPolicy
from hermes_core.tools import ToolSpec
from hermes_core.trace import AgentStepType

__all__ = [
    "AgentProfile",
    "Capability",
    "FinalComposer",
    "PreStep",
    "PreStepDefect",
    "PreStepDegrade",
    "PreStepResult",
    "RunRequest",
    "ToolSpec",
    "TrustedContext",
    "TRUSTED_KEY_PATTERN",
]

TRUSTED_KEY_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}")


class TrustedContext:
    """Immutable mapping of application-verified identifiers (see module docstring)."""

    __slots__ = ("_values",)

    def __init__(self, values: Mapping[str, str]):
        checked: dict[str, str] = {}
        for key, value in dict(values).items():
            if type(key) is not str or not TRUSTED_KEY_PATTERN.fullmatch(key):
                raise ValueError("invalid trusted key")
            if type(value) is not str or not value:
                raise ValueError("invalid trusted value")
            checked[key] = value
        object.__setattr__(self, "_values", MappingProxyType(checked))

    def __setattr__(self, name, value):  # pragma: no cover - trivial
        raise AttributeError("TrustedContext is immutable")

    def get(self, key: str) -> str | None:
        return self._values.get(key)

    def keys(self) -> frozenset[str]:
        return frozenset(self._values)

    def __repr__(self) -> str:  # values are identifiers: never printed
        return f"TrustedContext(keys={sorted(self._values)})"


@dataclass(frozen=True)
class RunRequest:
    """Input of one run. ``trusted`` is the only identity source."""

    subject_id: str
    message: str
    trusted: TrustedContext
    payload: object | None = None  # untrusted opaque domain input


@dataclass(frozen=True)
class PreStepResult:
    """Outcome of a pre-step. ``trace_output``/``trace_error`` pass the core's trace filter."""

    outcome: object | None = None  # visible to later pre-steps and the FinalComposer
    context: str | None = None  # becomes a developer message for the model
    trace_input: dict[str, object] | None = None
    trace_output: dict[str, object] | None = None
    trace_error: str | None = None
    record: bool = True  # False: not applicable, no trace step


class PreStepDegrade(Exception):
    """Expected failure of a ``degrade`` pre-step: the run ends with the fixed degraded answer.

    No model call, no tools. The payload is trace metadata only (filtered by the core).
    """

    def __init__(
        self,
        trace_error: str,
        trace_output: dict[str, object] | None = None,
        *,
        trace_input: dict[str, object] | None = None,
        final_trace: dict[str, object] | None = None,
    ):
        super().__init__("pre-step degraded")
        self.trace_error = trace_error
        self.trace_output = trace_output
        self.trace_input = trace_input
        self.final_trace = final_trace or {}  # extra metadata for the degraded FINAL step


class PreStepDefect(Exception):
    """Programming defect inside a pre-step: traced, then re-raised (the run becomes FAILED)."""

    def __init__(
        self,
        trace_error: str,
        trace_output: dict[str, object] | None = None,
        *,
        trace_input: dict[str, object] | None = None,
        original: BaseException | None = None,
    ):
        super().__init__("pre-step defect")
        self.trace_error = trace_error
        self.trace_output = trace_output
        self.trace_input = trace_input
        self.original = original  # re-raised to the caller unchanged, when given


class PreStep(Protocol):
    """Deterministic or intelligent step executed before the model loop.

    ``on_failure``: ``degrade`` -> a ``PreStepDegrade`` ends the run with the capability's fixed
    ``degraded_response`` (no model, no tools); ``continue`` -> the step itself reports failures
    through its result and the run proceeds.
    """

    name: str
    step_type: AgentStepType
    on_failure: Literal["degrade", "continue"]

    def run(
        self, request: RunRequest, prior: Mapping[str, object]
    ) -> PreStepResult: ...


class FinalComposer(Protocol):
    """Builds the final answer from pre-step outcomes and the model text."""

    def compose(
        self, outcomes: Mapping[str, object], llm_text: str
    ) -> tuple[str, dict[str, object]]: ...


@dataclass(frozen=True)
class Capability:
    """Immutable bundle of domain contributions. Holds no authority."""

    id: str
    tools: tuple[ToolSpec, ...] = ()
    pre_steps: tuple[PreStep, ...] = ()
    composer: FinalComposer | None = None
    # Closed label sets for trace metadata: ``{trace key: allowed string values}``. A string in a
    # pre-step trace output (or error, under the key ``"error"``) outside its set is replaced by a
    # fixed label by the core; keys without a declared set carry no strings.
    trace_vocabulary: Mapping[str, frozenset[str]] = field(default_factory=dict)
    degraded_response: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tools", tuple(self.tools))
        object.__setattr__(self, "pre_steps", tuple(self.pre_steps))
        object.__setattr__(
            self,
            "trace_vocabulary",
            MappingProxyType({k: frozenset(v) for k, v in dict(self.trace_vocabulary).items()}),
        )


@dataclass(frozen=True)
class AgentProfile:
    """Application-owned configuration: which capabilities, which rights, which model."""

    agent_id: str
    capabilities: tuple[str, ...]
    allowed_tools: frozenset[str]
    model: str
    max_steps: int = 10
    trusted_keys: frozenset[str] = frozenset()
    policy: ToolAuthorizationPolicy = field(default_factory=AllowListPolicy)

    def __post_init__(self) -> None:
        object.__setattr__(self, "capabilities", tuple(self.capabilities))
        object.__setattr__(self, "allowed_tools", frozenset(self.allowed_tools))
        object.__setattr__(self, "trusted_keys", frozenset(self.trusted_keys))
