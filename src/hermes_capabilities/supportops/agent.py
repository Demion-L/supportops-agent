"""SupportOps agent: the shared execution core configured with the SupportOps capability.

``SupportAgent`` is application composition code, not core: it supplies the rights
(``ExecutionContext`` / policy) and the trusted identity (``TrustedContext``) from the
application side and runs ``hermes_core.runtime.AgentRuntime`` with the SupportOps capability.
The capability itself never sees rights or runtime (G8).
"""

import dataclasses

from openai import OpenAI

from hermes_core import tracing as _tracing  # noqa: F401
from hermes_core.contracts import AgentProfile, RunRequest, TrustedContext
from hermes_core.executor import execute_tool_call
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import (  # noqa: F401
    PRE_STEP_DEFECT_ERROR,
    UNKNOWN_TOOL_LABEL,
    AgentRuntime,
    ConcurrentRunError,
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

from hermes_capabilities.supportops.agent_state import AgentState as SupportAgentState
from hermes_capabilities.supportops.authorization import (
    DEFAULT_POLICY,
    ExecutionContext,
    ToolAuthorizationPolicy,
)
from hermes_capabilities.supportops.capability import (  # noqa: F401
    CLASSIFICATION_FAILURE_RESPONSE,
    CLASSIFICATION_STEP,
    MAX_AGENT_STEPS,
    MODEL_NAME,
    REFUND_STEP,
    SUPPORT_CAPABILITY_ID,
    ClassificationStep,
    RefundComposer,
    RefundEvaluationStep,
    _classification_diagnostics,
    _failure_code,
    _policy_decision_diagnostics,
    _safe_diagnostic_type,
    _safe_model,
    _safe_tool_label,
    support_capability,
)
from hermes_capabilities.supportops.run_manager import AgentRunManager
from hermes_capabilities.supportops.tools import TOOL_REGISTRY  # noqa: F401
from supportops_agent.business.refund_evaluation import (
    RefundEvaluationOrchestrator,
    RefundEvaluationResult,
)
from supportops_agent.classification import TicketClassifier
from supportops_agent.models import SupportTicket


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
