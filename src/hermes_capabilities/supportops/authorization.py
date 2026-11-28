"""Tool Authorization Gate (implementation: ``hermes_core.authorization``).

This module keeps the SupportOps agent's fixed configuration; the gate itself is domain-neutral.
"""

from hermes_core.authorization import (  # noqa: F401
    DEFAULT_POLICY,
    AllowListPolicy,
    AuthorizationDecision,
    AuthorizationReason,
    AuthorizationResult,
    ExecutionContext,
    ToolAuthorizationPolicy,
)

__all__ = [
    "AuthorizationDecision",
    "AuthorizationReason",
    "AuthorizationResult",
    "AllowListPolicy",
    "DEFAULT_POLICY",
    "ExecutionContext",
    "SUPPORT_AGENT_ALLOWED_TOOLS",
    "ToolAuthorizationPolicy",
    "support_agent_context",
]

SUPPORT_AGENT_ID = "support_agent"

# Fixed configuration; no write/high-risk tools beyond case creation.
SUPPORT_AGENT_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "lookup_order",
        "lookup_customer",
        "get_order_tracking",
        "check_refund_eligibility",
        "create_support_case",
    }
)


def support_agent_context() -> ExecutionContext:
    """Trusted context of the Support Agent (call from application code)."""

    return ExecutionContext(
        agent_id=SUPPORT_AGENT_ID, allowed_tools=SUPPORT_AGENT_ALLOWED_TOOLS
    )
