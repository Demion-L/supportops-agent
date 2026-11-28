"""SupportOps agent: the execution core configured with the SupportOps capability.

``SupportAgent`` is a thin shell over ``hermes_core.runtime.AgentRuntime``: it assembles the
SupportOps capability (tools, classification and refund pre-steps, refund final composer) and
resolves it through the ``CapabilityRegistry``. Rights (``context``/``policy``) are supplied by
application code exactly as before; the capability never sees them.

Extraction of the capability into its own package is HERMES-E2P02-05.
"""

import dataclasses
import re
import threading
from datetime import UTC, datetime

from openai import OpenAI

from hermes_core import tracing as _tracing
from hermes_core.contracts import (
    AgentProfile,
    Capability,
    PreStepDefect,
    PreStepDegrade,
    PreStepResult,
    RunRequest,
    TrustedContext,
)
from hermes_core.executor import execute_tool_call, safe_diagnostic_type
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import (  # noqa: F401
    PRE_STEP_DEFECT_ERROR,
    UNKNOWN_TOOL_LABEL,
    AgentRuntime,
    ConcurrentRunError,
    _failure_code as _core_failure_code,
)
from hermes_core.tracing import (  # noqa: F401
    TRACE_MAX_DEPTH,
    TRACE_MAX_KEY,
    TRACE_MAX_NODES,
    TRACE_MAX_STRING,
    TRACE_MAX_TOTAL_CHARS,
    answer_metadata as _answer_metadata,
    bound_payload as _bound_payload,
    bound_value as _bound_value,
    record_bounded as _record_bounded,
    safe_usage as _safe_usage,
)
from hermes_core.trace import AgentStepType

from supportops_agent.business.policy import PolicyDecisionType
from supportops_agent.business.refund_evaluation import (
    RefundEvaluationOrchestrator,
    RefundEvaluationResult,
    RefundEvaluationStatus,
)
from supportops_agent.business.refund_response import build_policy_context, compose_final_answer
from supportops_agent.classification import (
    CLASSIFIER_MODEL_NAME,
    ClassificationError,
    ClassificationResult,
    TicketClassification,
    TicketClassifier,
    TicketIntent,
    format_classification_context,
)
from supportops_agent.models import SupportTicket
from supportops_agent.runtime.agent_state import AgentState as SupportAgentState
from supportops_agent.runtime.run_manager import AgentRunManager
from supportops_agent.tools.authorization import (
    DEFAULT_POLICY,
    ExecutionContext,
    ToolAuthorizationPolicy,
)
from supportops_agent.tools.definitions import TOOL_REGISTRY

MAX_AGENT_STEPS = 10
MODEL_NAME = "gpt-4.1-mini"

SUPPORT_CAPABILITY_ID = "supportops"
CLASSIFICATION_STEP = "classification"
REFUND_STEP = "refund_evaluation"

# Fail-closed ответ при ожидаемой ошибке классификации (M03-D3): фиксированный,
# не генерируется LLM, не зависит от тикета и не содержит диагностики.
CLASSIFICATION_FAILURE_RESPONSE = (
    "We're unable to process your request right now. "
    "Please try again later or contact support."
)

# Допустимые значения ClassificationError.kind в trace (F-1); прочее -> "unknown".
_SAFE_CLASSIFICATION_KINDS = frozenset({"invalid_output", "api_error"})

_VALIDATION_STATUSES = ("valid", "invalid_json", "invalid_schema")
_UNKNOWN_REASON_CODE = "unknown_reason"


_KNOWN_INTENTS = frozenset(i.value for i in TicketIntent)
_UNKNOWN_INTENT_LABEL = "unknown_intent"
_KNOWN_MODELS = frozenset({MODEL_NAME, CLASSIFIER_MODEL_NAME})
_UNKNOWN_MODEL_LABEL = "unknown_model"


def _safe_model(model) -> str:
    """Имя модели для trace: только известные константы, иначе фиксированная метка."""

    if type(model) is str and model in _KNOWN_MODELS:
        return model
    return _UNKNOWN_MODEL_LABEL


def _safe_intent(intent) -> str:
    value = intent.value if isinstance(intent, TicketIntent) else intent
    if type(value) is str and value in _KNOWN_INTENTS:
        return value
    return _UNKNOWN_INTENT_LABEL


def _classification_diagnostics(classification) -> dict[str, object]:
    """Безопасное представление классификации для trace.

    Только закрытые intents, булевы флаги и фиксированные метки. claimed_reason,
    order_id и любые произвольные строки в trace не попадают (раскрывается лишь
    факт наличия). Сам объект классификации не изменяется и не копируется.
    """

    try:
        intents = [_safe_intent(i) for i in list(classification.intents)[: len(_KNOWN_INTENTS)]]
        return {
            "intents": intents,
            "primary_intent": _safe_intent(classification.primary_intent),
            "requires_clarification": classification.requires_clarification is True,
            "exception_requested": classification.context.exception_requested is True,
            "has_order_id": bool(classification.entities.order_id),
            "has_claimed_reason": bool(classification.context.claimed_reason),
        }
    except Exception:  # noqa: BLE001 - диагностика не должна ломать прогон
        return {"classification_summary_unavailable": True}

_KNOWN_POLICY_REASONS = frozenset({
    # RefundPolicyEngine
    "unknown_order_status", "already_refunded", "order_cancelled", "not_delivered_yet",
    "missing_delivery_date", "delivery_date_in_future", "within_standard_window",
    "within_grace_period", "outside_grace_period",
    # RefundEvaluationOrchestrator
    "not_a_refund_request", "classification_requires_clarification",
    "order_id_conflict", "missing_order_id", "order_not_owned_by_customer",
    "order_not_found", "facts_unavailable", "policy_engine_error",
    "refund_evaluation_error",
})
_POLICY_VERSION_RE = re.compile(r"[a-z0-9._-]{1,32}")


def _safe_policy_reason(code) -> str:
    if type(code) is str and code in _KNOWN_POLICY_REASONS:
        return code
    return _UNKNOWN_REASON_CODE


def _safe_diagnostic_type(name) -> str:
    return safe_diagnostic_type(name)


def _policy_decision_diagnostics(result) -> dict[str, object]:
    """Безопасное представление результата оценки возврата для trace.

    Закрытые enum-ы и коды, версия политики по строгому шаблону, ограниченное
    число дней, булев факт наличия order_id и число полей provenance. Сами
    order_id и provenance (значения) в trace не пишутся. Никогда не бросает.
    """

    try:
        decision = result.decision
        days = decision.days_since_delivery if decision else None
        version = decision.policy_version if decision else None
        status = result.status
        return {
            "status": status.value if isinstance(status, RefundEvaluationStatus) else _UNKNOWN_REASON_CODE,
            "decision": (
                decision.decision.value
                if decision and isinstance(decision.decision, PolicyDecisionType)
                else None
            ),
            "reason_code": _safe_policy_reason(result.reason_code),
            "policy_version": (
                version
                if type(version) is str and _POLICY_VERSION_RE.fullmatch(version)
                else None
            ),
            "has_order_id": bool(result.order_id),
            "days_since_delivery": (
                days if type(days) is int and 0 <= days <= 10**5 else None
            ),
            "provenance_field_count": (
                len(result.provenance) if type(result.provenance) is dict else 0
            ),
        }
    except Exception:  # noqa: BLE001
        return {"policy_summary_unavailable": True}


def _safe_tool_label(name) -> str:
    """Имя инструмента для trace: только ключ реестра, иначе фиксированная метка."""

    if type(name) is str and name in TOOL_REGISTRY:
        return name
    return UNKNOWN_TOOL_LABEL



def _failure_code(exc: BaseException) -> str:
    """Безопасная категория сбоя прогона (см. ``hermes_core.runtime._failure_code``)."""

    if isinstance(exc, ClassificationError):
        return "classification_error"
    return _core_failure_code(exc)


# --- SupportOps capability: pre-steps, composer, vocabulary ---------------------


class ClassificationStep:
    """Classify before the loop (режим ``degrade``): ожидаемая ошибка -> fail-closed ответ."""

    name = CLASSIFICATION_STEP
    step_type = AgentStepType.CLASSIFICATION
    on_failure = "degrade"

    def __init__(self, classifier: TicketClassifier):
        self.classifier = classifier

    def run(self, request: RunRequest, prior) -> PreStepResult:
        ticket: SupportTicket = request.payload
        # Текст обращения в trace не пишем (персональные данные) — только длину.
        trace_input = {"message_length": len(ticket.message)}

        try:
            result: ClassificationResult = self.classifier.classify(ticket)
        except ClassificationError as exc:
            # kind нормализуется allowlist-ом: сторонний TicketClassifier не может
            # протащить произвольный текст (PII) в trace через exc.kind.
            safe_kind = (
                exc.kind
                if type(exc.kind) is str and exc.kind in _SAFE_CLASSIFICATION_KINDS
                else "unknown"
            )
            raise PreStepDegrade(
                f"ClassificationError: {safe_kind}",
                {"fallback": True},
                trace_input=trace_input,
                final_trace={"classification_failed": True},
            ) from None
        except Exception as exc:
            # Программный дефект: фиксируем диагностику и НЕ подавляем (run -> FAILED).
            raise PreStepDefect(
                "Unexpected classifier error [classification_error]",
                {"fallback": False, "unexpected_error": True},
                trace_input=trace_input,
                original=exc,
            ) from None

        return PreStepResult(
            outcome=result.classification,
            context=format_classification_context(result.classification),
            trace_input=trace_input,
            # SR-4/H5: только закрытые метаданные.
            trace_output={
                **_classification_diagnostics(result.classification),
                "model": _safe_model(result.model),
                "usage": _safe_usage(result.usage),
            },
        )


class RefundEvaluationStep:
    """Детерминированная оценка возврата политикой (без LLM), режим ``continue``.

    Решение принимает политика, а не LLM; сбои не прерывают прогон и не превращаются
    в ALLOW. Для нерелевантных обращений (NOT_APPLICABLE) шаг не пишется.
    """

    name = REFUND_STEP
    step_type = AgentStepType.POLICY_DECISION
    on_failure = "continue"

    def __init__(self, evaluator: RefundEvaluationOrchestrator):
        self.evaluator = evaluator

    def run(self, request: RunRequest, prior) -> PreStepResult:
        ticket: SupportTicket = request.payload
        try:
            result: RefundEvaluationResult = self.evaluator.evaluate(
                ticket, prior.get(CLASSIFICATION_STEP)
            )
        except Exception:
            # Текст исключения в trace не пишем.
            result = RefundEvaluationResult(
                status=RefundEvaluationStatus.POLICY_ERROR,
                reason_code="refund_evaluation_error",
            )

        if result.status == RefundEvaluationStatus.NOT_APPLICABLE:
            return PreStepResult(record=False)

        return PreStepResult(
            outcome=result,
            context=build_policy_context(result),
            trace_input={"refund_evaluation": True},
            trace_output=_policy_decision_diagnostics(result),
            trace_error=(
                _safe_policy_reason(result.reason_code)
                if result.status
                in (
                    RefundEvaluationStatus.FACTS_UNAVAILABLE,
                    RefundEvaluationStatus.POLICY_ERROR,
                )
                else None
            ),
        )


class RefundComposer:
    """Детерминированная refund-часть итогового ответа."""

    def compose(self, outcomes, llm_text: str):
        result = outcomes.get(REFUND_STEP)
        answer, dropped = compose_final_answer(result, llm_text)
        extra = {"refund_llm_text_dropped": dropped} if result is not None else {}
        return answer, extra


def _trace_vocabulary(evaluator) -> dict[str, frozenset[str]]:
    intents = frozenset(_KNOWN_INTENTS | {_UNKNOWN_INTENT_LABEL})
    reasons = frozenset(_KNOWN_POLICY_REASONS | {_UNKNOWN_REASON_CODE})
    versions = {"refund-policy-v1"}
    version = getattr(getattr(getattr(evaluator, "engine", None), "config", None), "policy_version", None)
    if type(version) is str and _POLICY_VERSION_RE.fullmatch(version):
        versions.add(version)
    return {
        "intents": intents,
        "primary_intent": intents,
        "model": frozenset(_KNOWN_MODELS | {_UNKNOWN_MODEL_LABEL}),
        "status": frozenset({s.value for s in RefundEvaluationStatus} | {_UNKNOWN_REASON_CODE}),
        "decision": frozenset(d.value for d in PolicyDecisionType),
        "reason_code": reasons,
        "policy_version": frozenset(versions),
        "error": frozenset(
            {
                *(f"ClassificationError: {k}" for k in (*_SAFE_CLASSIFICATION_KINDS, "unknown")),
                "Unexpected classifier error [classification_error]",
                *reasons,
            }
        ),
    }


def support_capability(
    classifier: TicketClassifier | None, refund_evaluator: RefundEvaluationOrchestrator | None
) -> Capability:
    steps = []
    if classifier is not None:
        steps.append(ClassificationStep(classifier))
    if refund_evaluator is not None:
        steps.append(RefundEvaluationStep(refund_evaluator))
    return Capability(
        id=SUPPORT_CAPABILITY_ID,
        tools=tuple(d.to_spec() for d in TOOL_REGISTRY.values()),
        pre_steps=tuple(steps),
        composer=RefundComposer() if refund_evaluator is not None else None,
        trace_vocabulary=_trace_vocabulary(refund_evaluator),
        degraded_response=CLASSIFICATION_FAILURE_RESPONSE,
    )


class SupportAgent(AgentRuntime):
    manager_class = AgentRunManager
    state_class = SupportAgentState

    def __init__(
        self,
        client: OpenAI,
        classifier: TicketClassifier | None = None,
        *,
        context: ExecutionContext | None = None,
        policy: ToolAuthorizationPolicy | None = DEFAULT_POLICY,
        refund_evaluator: RefundEvaluationOrchestrator | None = None,
    ):
        """`classifier=None` отключает классификацию (поведение как раньше).

        Граница доверия: `ticket.customer_id` считается подтверждённой
        идентичностью — его обязано установить приложение из аутентифицированной
        сессии. Текст обращения, вывод LLM и аргументы tool call идентичность
        не задают и не меняют.

        `context` / `policy` — доверенные полномочия, задаются только кодом
        приложения (никогда из ответа модели и не capability). Неявных
        полномочий нет: без явно переданного `context` любой вызов бизнес-
        инструмента отклоняется Authorization Gate (MISSING_CONTEXT).
        """

        self.classifier = classifier
        self.context = context
        self.policy = policy
        # Опционально: None -> оценка возврата отключена (поведение как раньше).
        self.refund_evaluator = refund_evaluator
        super().__init__(client, self._resolve_profile())

    # Совместимость: результат оценки возврата последнего прогона.
    @property
    def refund_result(self) -> RefundEvaluationResult | None:
        return self.outcomes.get(REFUND_STEP)

    @refund_result.setter
    def refund_result(self, value) -> None:
        self.outcomes[REFUND_STEP] = value

    def _resolve_profile(self):
        """Профиль из текущего реестра/зависимостей (снимок на момент вызова)."""

        profile = AgentProfile(
            agent_id=self.context.agent_id if self.context else "unauthenticated",
            capabilities=(SUPPORT_CAPABILITY_ID,),
            # Права приходят из `context` приложения; профиль их не расширяет.
            allowed_tools=frozenset(),
            model=MODEL_NAME,
            max_steps=MAX_AGENT_STEPS,
            trusted_keys=frozenset({"customer_id", "ticket_id"}),
        )
        resolved = CapabilityRegistry(
            [support_capability(self.classifier, self.refund_evaluator)]
        ).resolve(profile)
        return dataclasses.replace(resolved, context=self.context, policy=self.policy)

    def _refresh_profile(self) -> None:
        # Снимок профиля — на каждый run(); вне активного прогона — и для прямых вызовов.
        if not self._run_lock.locked():
            self.profile = self._resolve_profile()

    def _execute_tool(self, tool_call, trusted):
        # Модульное имя (его подменяют тесты-шпионы на границе исполнения инструментов).
        return execute_tool_call(
            tool_call,
            self.profile.tools,
            self.profile.context,
            self.profile.policy,
            trusted=trusted,
        )

    def execute_function_call(self, item):
        self._refresh_profile()
        return super().execute_function_call(item)

    def run(self, ticket: SupportTicket) -> str:
        """Один экземпляр — один активный run() (M04-D3)."""

        if not self._run_lock.locked():
            self._refresh_profile()
        request = RunRequest(
            subject_id=ticket.ticket_id,
            message=ticket.message,
            # Доверенная идентичность задаётся здесь, кодом приложения.
            trusted=TrustedContext(
                {"customer_id": ticket.customer_id, "ticket_id": ticket.ticket_id}
            ),
            payload=ticket,
        )
        return super().run(request)
