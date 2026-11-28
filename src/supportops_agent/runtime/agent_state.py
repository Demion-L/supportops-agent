"""In-progress state for a single agent run (SupportOps view: the request payload is the ticket)."""

from hermes_core.runtime import AgentState as _CoreAgentState

from supportops_agent.models import SupportTicket


class AgentState(_CoreAgentState):
    @property
    def ticket(self) -> SupportTicket:
        return self.request.payload
