"""Execution boundary for model-requested tool calls.

Two kinds of outcome are kept apart:
  * business outcomes (e.g. record not found) are normal ``output`` values;
  * execution failures (bad arguments, handler crashed, non-serializable
    output) set ``error`` and ``error_type`` and leave ``output`` empty.

Every execution passes the Authorization Gate first (see ``authorization``).
The handler is reached only on an explicit ALLOW; anything else - missing
context, missing/failing policy, unknown tool, denied, approval required -
returns a structured error result and never invokes the handler.
"""

import json
import logging
from typing import Literal

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from hermes_core.authorization import (
    DEFAULT_POLICY,
    AuthorizationDecision,
    AuthorizationReason,
    AuthorizationResult,
    ExecutionContext,
    ToolAuthorizationPolicy,
)
from hermes_core.tools import ToolSpec

__all__ = [
    "INVALID_ARGUMENTS_CODE",
    "SAFE_ERROR_CODES",
    "ToolCall",
    "build_tool_call",
    "ToolResult",
    "execute_tool_call",
]

logger = logging.getLogger(__name__)

# Закрытый набор диагностических категорий (SEC-003 §17.16 OQ-5). Только эти
# коды попадают в trace / summary() / ToolResult.error / контекст LLM вместо
# текста исключения: str(exc) может содержать PII, аргументы, секреты.
SAFE_ERROR_CODES = frozenset(
    {
        "validation_error",
        "tool_execution_error",
        "classification_error",
        "agent_execution_error",
        "unknown_error",
    }
)

# Специальный код ошибок валидации аргументов инструмента (OQ-3); не входит в
# SAFE_ERROR_CODES и совпадает с ToolResult.error_type.
INVALID_ARGUMENTS_CODE = "invalid_arguments"


class ToolCall(BaseModel):
    """Structured request to execute a tool (provider-independent)."""

    model_config = ConfigDict(extra="forbid")

    call_id: str = Field(min_length=1)
    name: str
    arguments: BaseModel


def build_tool_call(
    registry: Mapping[str, ToolSpec], *, call_id: str, name: str, arguments: object
) -> ToolCall:
    """Validate raw arguments against the tool's own model (unknown tool -> ValueError)."""

    spec = registry.get(name)
    if spec is None:
        raise ValidationError.from_exception_data(
            "ToolCall",
            [
                {
                    "type": "value_error",
                    "loc": ("name",),
                    "input": name,
                    "ctx": {"error": ValueError(f"Unknown tool: {name!r}")},
                }
            ],
        )
    if not isinstance(arguments, spec.arguments_model):
        arguments = spec.arguments_model.model_validate(arguments)
    return ToolCall(call_id=call_id, name=name, arguments=arguments)


class ToolResult(BaseModel):
    """Structured, JSON-serializable result of a tool execution."""

    model_config = ConfigDict(extra="forbid")

    call_id: str
    name: str
    output: dict[str, object] | None = None
    error: str | None = None
    error_type: (
        Literal[
            "invalid_arguments",
            "execution_failed",
            "authorization_denied",
            "approval_required",
        ]
        | None
    ) = None
    reason_code: str | None = None
    # Только имя класса исключения политики; текст исключения не хранится.
    diagnostic_type: str | None = None


# Закрытый список безопасных категорий диагностики исключений политики. Динамические
# имена классов (в т.ч. синтаксически валидные, напр. SYNTH_SECRET_ABC123) в trace/логи не
# попадают: всё неизвестное заменяется фиксированным PolicyError.
UNKNOWN_DIAGNOSTIC_TYPE = "PolicyError"
SAFE_DIAGNOSTIC_TYPES = frozenset({
    UNKNOWN_DIAGNOSTIC_TYPE,
    "Exception", "RuntimeError", "ValueError", "TypeError", "KeyError", "IndexError",
    "LookupError", "AttributeError", "AssertionError", "ArithmeticError",
    "ZeroDivisionError", "NotImplementedError", "OSError", "TimeoutError",
    "ConnectionError", "PermissionError", "FileNotFoundError", "RecursionError",
    "UnicodeError", "ValidationError",
})


def safe_diagnostic_type(name: object) -> str:
    if type(name) is str and name in SAFE_DIAGNOSTIC_TYPES:
        return name
    return UNKNOWN_DIAGNOSTIC_TYPE


def _authorization_failure(
    call: ToolCall,
    decision: AuthorizationDecision,
    reason: str,
    diagnostic_type: str | None = None,
) -> ToolResult:
    """Structured refusal. Contains no arguments, business data or exception text."""

    if decision == AuthorizationDecision.APPROVAL_REQUIRED:
        error_type, text = "approval_required", "requires approval"
    else:
        error_type, text = "authorization_denied", "authorization denied"

    return ToolResult(
        call_id=call.call_id,
        name=call.name,
        error=f"Tool '{call.name}' {text} [{reason}]",
        error_type=error_type,
        reason_code=str(reason),
        diagnostic_type=diagnostic_type,
    )


def _authorize(
    definition: ToolSpec | None,
    context: ExecutionContext | None,
    policy: ToolAuthorizationPolicy | None,
    call: ToolCall,
) -> ToolResult | None:
    """Return a refusal ToolResult, or None only on an explicit ALLOW."""

    deny = AuthorizationDecision.DENY

    if definition is None:
        return _authorization_failure(call, deny, AuthorizationReason.TOOL_UNKNOWN)

    if not isinstance(context, ExecutionContext):
        return _authorization_failure(call, deny, AuthorizationReason.MISSING_CONTEXT)

    if policy is None:
        return _authorization_failure(call, deny, AuthorizationReason.POLICY_MISSING)

    try:
        outcome = policy.authorize(definition, context)
    except Exception as exc:
        # Текст исключения может содержать секреты/внутренние адреса: он не
        # попадает ни в ToolResult (-> LLM), ни в trace. Остаётся только тип.
        diagnostic_type = safe_diagnostic_type(type(exc).__name__)
        logger.error(
            "Authorization policy failed: tool=%s diagnostic_type=%s",
            call.name,
            diagnostic_type,
        )
        return _authorization_failure(
            call, deny, AuthorizationReason.POLICY_ERROR, diagnostic_type
        )

    if not isinstance(outcome, AuthorizationResult):
        return _authorization_failure(
            call, deny, AuthorizationReason.POLICY_INVALID_RESULT
        )

    if outcome.decision == AuthorizationDecision.ALLOW:
        return None

    # Политика — расширяемая точка: объект результата мог быть создан в обход
    # валидации (model_construct/подкласс). В диагностику (ToolResult.error,
    # trace, контекст LLM) идёт только значение из закрытого набора; иное — код
    # POLICY_INVALID_RESULT. Решение (не ALLOW) при этом не меняется.
    try:
        reason = AuthorizationReason(outcome.reason_code)
    except ValueError:
        reason = AuthorizationReason.POLICY_INVALID_RESULT
    return _authorization_failure(call, outcome.decision, reason)


def execute_tool_call(
    call: ToolCall,
    registry: Mapping[str, ToolSpec],
    context: ExecutionContext | None = None,
    policy: ToolAuthorizationPolicy | None = DEFAULT_POLICY,
    *,
    trusted: Mapping[str, str | None] | None = None,
) -> ToolResult:
    """Authorize, then execute a validated tool call.

    ``context`` must come from trusted application code. Omitting it (or
    passing anything that is not an ``ExecutionContext``) is a DENY.

    ``trusted`` holds the application-verified values of the run's ``TrustedContext``. Each
    tool receives only the ones its ``trusted_params`` map, injected after ``model_dump()`` so
    model-supplied values can never override them. They are never read from ``call.arguments``
    (the argument models forbid extra fields).
    """

    definition = registry.get(call.name)

    refusal = _authorize(definition, context, policy, call)

    if refusal is not None:
        return refusal

    try:
        kwargs = call.arguments.model_dump()
        for kwarg, key in definition.trusted_params.items():
            kwargs[kwarg] = (trusted or {}).get(key)

        result = definition.handler(**kwargs)

        if isinstance(result, BaseModel):
            result = result.model_dump(mode="json")

        # Guarantees JSON-serializable output (fails on e.g. raw dates/sets).
        output = None if result is None else json.loads(json.dumps(result))
    except Exception:
        # Текст исключения handler'а (PII, значения аргументов) наружу не идёт:
        # call.name — ключ реестра (ToolCall валидирует имя), код — константа.
        return ToolResult(
            call_id=call.call_id,
            name=call.name,
            error=f"Tool '{call.name}' failed [tool_execution_error]",
            error_type="execution_failed",
        )

    return ToolResult(call_id=call.call_id, name=call.name, output=output)
