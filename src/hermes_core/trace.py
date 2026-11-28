"""Execution trace models and per-run lifecycle (domain-neutral)."""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class AgentStepType(StrEnum):
    CLASSIFICATION = "classification"
    POLICY_DECISION = "policy_decision"
    LLM_CALL = "llm_call"
    TOOL_EXECUTION = "tool_execution"
    FINAL = "final"
    FAILURE = "failure"


class AgentStep(BaseModel):
    """A single step in an agent execution."""

    step_id: str = Field(default_factory=lambda: str(uuid4()))
    step_number: int
    step_type: AgentStepType
    input: dict[str, object] | None = None
    output: dict[str, object] | None = None
    error: str | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    duration_ms: float | None = None


class AgentRunStatus(StrEnum):
    """Lifecycle state of an agent run."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AgentRun(BaseModel):
    """Execution trace for a single agent run."""

    run_id: str = Field(default_factory=lambda: str(uuid4()))
    subject_id: str
    status: AgentRunStatus = AgentRunStatus.RUNNING
    steps: list[AgentStep] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None

    def summary(self) -> dict[str, object]:
        """One-shot overview of the run, for debugging and evaluation."""

        llm_steps = [s for s in self.steps if s.step_type == AgentStepType.LLM_CALL]
        tool_steps = [s for s in self.steps if s.step_type == AgentStepType.TOOL_EXECUTION]
        failure_steps = [s for s in self.steps if s.step_type == AgentStepType.FAILURE]
        classification_steps = [
            s for s in self.steps if s.step_type == AgentStepType.CLASSIFICATION
        ]

        duration_ms = None
        if self.finished_at is not None:
            duration_ms = (self.finished_at - self.started_at).total_seconds() * 1000

        total_tokens = sum(
            usage["total_tokens"]
            for step in [*classification_steps, *llm_steps]
            if (usage := (step.output or {}).get("usage"))
        )

        return {
            "status": self.status,
            "duration_ms": duration_ms,
            "llm_calls": len(llm_steps),
            "classification_failed": any(
                s.error is not None for s in classification_steps
            ),
            # Fail-closed исход (M03-D2): degraded только у COMPLETED прогона с
            # degraded FINAL-шагом. FAILED (в т.ч. сбой complete() после FINAL)
            # никогда не degraded; trace при этом не изменяется.
            "degraded": self.status == AgentRunStatus.COMPLETED
            and any(
                s.step_type == AgentStepType.FINAL
                and (s.output or {}).get("degraded") is True
                for s in self.steps
            ),
            "tool_calls": len(tool_steps),
            "failed_tool_calls": sum(1 for s in tool_steps if s.error is not None),
            "total_tokens": total_tokens or None,
            "error": failure_steps[-1].error if failure_steps else None,
        }


class AgentRunManager:
    """Manage the lifecycle and trace of a single agent run."""

    run_class: type[AgentRun] = AgentRun

    def __init__(self, subject_id: str):
        self.run = self.run_class(subject_id=subject_id)

    def add_step(self, step: AgentStep) -> None:
        """Append an execution step to the current run."""

        self.run.steps.append(step)

    def next_step_number(self) -> int:
        """Return the next sequential step number."""

        return len(self.run.steps) + 1

    def record(
        self,
        step_type: AgentStepType,
        *,
        input: dict[str, object] | None = None,
        output: dict[str, object] | None = None,
        error: str | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        duration_ms: float | None = None,
    ) -> AgentStep:
        """Build, append, and return the next step in the run."""

        step_kwargs = {
            "step_number": self.next_step_number(),
            "step_type": step_type,
            "input": input,
            "output": output,
            "error": error,
            "finished_at": finished_at,
            "duration_ms": duration_ms,
        }
        if started_at is not None:
            step_kwargs["started_at"] = started_at

        step = AgentStep(**step_kwargs)
        self.add_step(step)

        return step

    def complete(self) -> None:
        """Mark the run as successfully completed."""

        self.run.status = AgentRunStatus.COMPLETED
        self.run.finished_at = datetime.now(UTC)

    def fail(self, error: str | None = None) -> None:
        """Mark the run as failed."""
        if error is not None:
            self.record(AgentStepType.FAILURE, error=error)

        self.run.status = AgentRunStatus.FAILED
        self.run.finished_at = datetime.now(UTC)
