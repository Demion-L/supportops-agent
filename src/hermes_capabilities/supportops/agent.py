"""SupportOps agent: the shared execution core configured with the SupportOps capability.

``SupportAgent`` is application composition code, not core: it supplies the rights
(``ExecutionContext`` / policy) and the trusted identity (``TrustedContext``) from the
application side and runs ``hermes_core.runtime.AgentRuntime`` with the SupportOps capability.
The capability itself never sees rights or runtime (G8).
"""

import dataclasses
from collections.abc import Sequence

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
from hermes_capabilities.supportops.tools import (  # noqa: F401
    SUPPORT_TOOL_NAMES,
    support_tools,
    wrap_tools,
)
from hermes_core.tools import ToolSpec
from supportops_agent.business.refund_evaluation import (
    RefundEvaluationOrchestrator,
    RefundEvaluationResult,
)
from supportops_agent.business.store import SupportStore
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
        tools: Sequence[ToolSpec] | None = None,
        store: SupportStore | None = None,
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

        `tools` — локальная конфигурация инструментов этого агента (неизменяемые
        ``ToolSpec``; для harness — копии с обёрнутыми handler'ами, см. ``wrap_tools``).
        Глобального реестра нет. ``store`` — бизнес-хранилище этого агента (привязано к своему владельцу данных); без
        ``store`` и ``tools`` агент получает НОВЫЙ засеянный стор (общего состояния между
        агентами нет), доступный как ``agent.store``.
        """

        self.store = store if store is not None else SupportStore()

        self._classifier = classifier
        self._context = context
        self._policy = policy
        self._refund_evaluator = refund_evaluator
        self._tools = tuple(tools if tools is not None else support_tools(self.store))
        super().__init__(client, self._build_profile())

    # Зависимости меняются только между прогонами: каждая смена пересобирает профиль
    # через ``reconfigure`` (во время активного run() — ConcurrentRunError).
    def _set(self, name: str, value) -> None:
        old = getattr(self, name)
        setattr(self, name, value)
        try:
            self.reconfigure(self._build_profile())
        except BaseException:
            # Отказ (активный прогон) не должен оставлять подменённую зависимость: иначе
            # следующая пересборка профиля молча подхватила бы её.
            setattr(self, name, old)
            raise

    classifier = property(lambda s: s._classifier, lambda s, v: s._set("_classifier", v))
    refund_evaluator = property(lambda s: s._refund_evaluator, lambda s, v: s._set("_refund_evaluator", v))
    context = property(lambda s: s._context, lambda s, v: s._set("_context", v))
    policy = property(lambda s: s._policy, lambda s, v: s._set("_policy", v))

    # Совместимость: результат оценки возврата последнего прогона.
    @property
    def refund_result(self) -> RefundEvaluationResult | None:
        return self.outcomes.get(REFUND_STEP)

    @refund_result.setter
    def refund_result(self, value) -> None:
        self.outcomes[REFUND_STEP] = value

    def _build_profile(self):
        """Профиль из зависимостей агента (права приходят только из `context` приложения)."""

        profile = AgentProfile(
            agent_id=self._context.agent_id if self._context else "unauthenticated",
            capabilities=(SUPPORT_CAPABILITY_ID,),
            # Права приходят из `context` приложения; профиль их не расширяет.
            allowed_tools=frozenset(),
            model=MODEL_NAME,
            max_steps=MAX_AGENT_STEPS,
            trusted_keys=frozenset({"customer_id", "ticket_id"}),
        )
        resolved = CapabilityRegistry(
            [support_capability(self._classifier, self._refund_evaluator, tools=self._tools)]
        ).resolve(profile)
        return dataclasses.replace(resolved, context=self._context, policy=self._policy)

    def _execute_tool(self, tool_call, trusted):
        # Модульное имя (его подменяют тесты-шпионы на границе исполнения инструментов).
        return execute_tool_call(
            tool_call,
            self.profile.tools,
            self.profile.context,
            self.profile.policy,
            trusted=trusted,
        )

    def run(self, ticket: SupportTicket) -> str:
        """Один экземпляр — один активный run() (M04-D3)."""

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
