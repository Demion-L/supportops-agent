"""Execution boundary for tool calls (SupportOps view over ``hermes_core.executor``).

Keeps the SupportOps registry and the ``trusted_customer_id`` / ``trusted_ticket_id`` call
signature; the Authorization Gate and execution semantics are implemented in the core.
"""

from pydantic import model_validator

from hermes_core import executor as _core
from hermes_core.executor import (  # noqa: F401
    INVALID_ARGUMENTS_CODE,
    SAFE_DIAGNOSTIC_TYPES,
    SAFE_ERROR_CODES,
    UNKNOWN_DIAGNOSTIC_TYPE,
    ToolResult,
    safe_diagnostic_type,
)

from hermes_capabilities.supportops.authorization import (
    DEFAULT_POLICY,
    ExecutionContext,
    ToolAuthorizationPolicy,
)
from hermes_capabilities.supportops.tools import TOOL_REGISTRY

__all__ = [
    "INVALID_ARGUMENTS_CODE",
    "SAFE_ERROR_CODES",
    "TOOL_REGISTRY",
    "ToolCall",
    "ToolResult",
    "execute_tool_call",
]


class ToolCall(_core.ToolCall):
    """Structured request to execute a tool (arguments validated against ``TOOL_REGISTRY``)."""

    @model_validator(mode="before")
    @classmethod
    def _validate_arguments(cls, data):
        if not isinstance(data, dict):
            return data

        definition = TOOL_REGISTRY.get(data.get("name"))

        if definition is None:
            raise ValueError(f"Unknown tool: {data.get('name')!r}")

        arguments = data.get("arguments")

        if not isinstance(arguments, definition.arguments_model):
            arguments = definition.arguments_model.model_validate(arguments)

        return {**data, "arguments": arguments}


def execute_tool_call(
    call: ToolCall,
    context: ExecutionContext | None = None,
    policy: ToolAuthorizationPolicy | None = DEFAULT_POLICY,
    *,
    trusted_customer_id: str | None = None,
    trusted_ticket_id: str | None = None,
) -> ToolResult:
    """Authorize, then execute a validated tool call (see ``hermes_core.executor``)."""

    registry = {name: d.to_spec() for name, d in TOOL_REGISTRY.items()}
    return _core.execute_tool_call(
        call,
        registry,
        context,
        policy,
        trusted={"customer_id": trusted_customer_id, "ticket_id": trusted_ticket_id},
    )
