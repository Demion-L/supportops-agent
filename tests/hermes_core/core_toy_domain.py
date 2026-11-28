"""A tiny domain-neutral capability and fakes for core tests (stand-in for a second domain)."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

from pydantic import BaseModel, ConfigDict

from hermes_core.contracts import (
    AgentProfile,
    Capability,
    PreStepDegrade,
    PreStepResult,
    RunRequest,
    ToolSpec,
    TrustedContext,
)
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import AgentRuntime
from hermes_core.trace import AgentStepType

SECRET = "SYNTH_SECRET_ABC123"


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: str


class LooseArgs(BaseModel):  # no extra="forbid": must be rejected at assembly
    item: str


@dataclass
class Calls:
    handled: list = field(default_factory=list)


def make_tools(calls: Calls) -> tuple[ToolSpec, ...]:
    def read(item: str, owner_id: str | None):
        calls.handled.append(("read", item, owner_id))
        return {"item": item, "owner": owner_id}

    def write(item: str, owner_id: str | None):
        calls.handled.append(("write", item, owner_id))
        return {"written": item}

    def boom(item: str):
        raise RuntimeError(f"db password {SECRET}")

    return (
        ToolSpec("read_item", "read", Args, read, trusted_params={"owner_id": "owner_id"}),
        ToolSpec("write_item", "write", Args, write, has_side_effects=True,
                 requires_approval=True, trusted_params={"owner_id": "owner_id"}),
        ToolSpec("boom", "fails", Args, boom),
    )


class TriageStep:
    name = "triage"
    step_type = AgentStepType.CLASSIFICATION
    on_failure = "degrade"

    def __init__(self, mode="ok"):
        self.mode = mode

    def run(self, request: RunRequest, prior):
        if self.mode == "degrade":
            raise PreStepDegrade("triage_failed", {"fallback": True}, final_trace={"triage_failed": True})
        if self.mode == "leak":  # hostile: free text in trace
            return PreStepResult(outcome="x", trace_output={"note": SECRET, "level": "urgent"},
                                 trace_error=SECRET)
        return PreStepResult(outcome="urgent", context="level=urgent",
                             trace_output={"level": "urgent", "count": 1})


class Composer:
    def compose(self, outcomes, llm_text):
        return f"[{outcomes.get('triage')}] {llm_text}", {"composed": True}


def make_capability(calls: Calls, mode="ok") -> Capability:
    return Capability(
        id="toy",
        tools=make_tools(calls),
        pre_steps=(TriageStep(mode),),
        composer=Composer(),
        trace_vocabulary={"level": frozenset({"urgent", "normal"}), "error": frozenset({"triage_failed"})},
        degraded_response="Cannot process right now.",
    )


def make_profile(**over) -> AgentProfile:
    base = dict(agent_id="toy_agent", capabilities=("toy",), allowed_tools=frozenset({"read_item", "write_item", "boom"}),
                model="m-1", max_steps=4, trusted_keys=frozenset({"owner_id"}))
    base.update(over)
    return AgentProfile(**base)


def request(message="hello", owner="alice", **trusted):
    t = {"owner_id": owner, **trusted}
    return RunRequest(subject_id="s1", message=message, trusted=TrustedContext(t))


def build(calls: Calls | None = None, mode="ok", client=None, **profile_over) -> AgentRuntime:
    calls = calls or Calls()
    resolved = CapabilityRegistry([make_capability(calls, mode)]).resolve(make_profile(**profile_over))
    return AgentRuntime(client or FakeClient(), resolved)


# --- fake OpenAI-shaped client --------------------------------------------------------------
def call_item(name, args_json, call_id="c1"):
    return SimpleNamespace(type="function_call", name=name, arguments=args_json, call_id=call_id)


class FakeClient:
    """First response requests ``first_calls`` (if any); the next one answers with text."""

    def __init__(self, first_calls=(), text="done"):
        self.first_calls, self.text, self.requests = list(first_calls), text, []
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        n = len(self.requests)
        output = self.first_calls if (n == 1 and self.first_calls) else []
        return SimpleNamespace(id=f"r{n}", output=list(output), output_text=self.text,
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1, total_tokens=2))
