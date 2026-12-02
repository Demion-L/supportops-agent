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
from collections.abc import Mapping

from hermes_core.tools import ToolSpec
from hermes_capabilities.supportops.tools import SUPPORT_ARGUMENT_MODELS, support_tools, tools_by_name

__all__ = [
    "INVALID_ARGUMENTS_CODE",
    "SAFE_ERROR_CODES",
    "ToolCall",
    "ToolResult",
    "execute_tool_call",
]


class ToolCall(_core.ToolCall):
    """Structured request to execute a tool (arguments validated against the SupportOps tools)."""

    @model_validator(mode="before")
    @classmethod
    def _validate_arguments(cls, data):
        if not isinstance(data, dict):
            return data

        name = data.get("name")
        model = SUPPORT_ARGUMENT_MODELS.get(name) if isinstance(name, str) else None

        if model is None:
            raise ValueError(f"Unknown tool: {name!r}")

        arguments = data.get("arguments")

        if not isinstance(arguments, model):
            arguments = model.model_validate(arguments)

        return {**data, "arguments": arguments}


def execute_tool_call(
    call: ToolCall,
    context: ExecutionContext | None = None,
    policy: ToolAuthorizationPolicy | None = DEFAULT_POLICY,
    *,
    trusted_customer_id: str | None = None,
    trusted_ticket_id: str | None = None,
    registry: Mapping[str, ToolSpec] | None = None,
) -> ToolResult:
    """Authorize, then execute a validated tool call (see ``hermes_core.executor``)."""

    # Без явного registry — инструменты над НОВЫМ стором (общего состояния нет).
    registry = tools_by_name(support_tools()) if registry is None else registry
    return _core.execute_tool_call(
        call,
        registry,
        context,
        policy,
        trusted={"customer_id": trusted_customer_id, "ticket_id": trusted_ticket_id},
    )
