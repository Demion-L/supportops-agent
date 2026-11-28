"""Lifecycle management for agent runs (SupportOps view over the core manager)."""

from hermes_core.trace import AgentRunManager as _CoreRunManager

from supportops_agent.models import AgentRun


class AgentRunManager(_CoreRunManager):
    """Manage the lifecycle and trace of a single agent run."""

    run_class = AgentRun

    def __init__(self, ticket_id: str):
        super().__init__(ticket_id)
