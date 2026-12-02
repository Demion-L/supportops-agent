"""Parameterized execution runtime (HERMES-E2P02-04).

``AgentRuntime`` owns execution: the model/tool loop, the Authorization Gate call, the run
lifecycle (single active run, owner thread, sealed trace) and the metadata-only trace. Everything
domain-specific arrives through a ``ResolvedProfile`` (capabilities + application-owned rights).
"""

import json
import threading
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from hermes_core.authorization import AuthorizationReason
from hermes_core.contracts import (
    PreStepDefect,
    PreStepDegrade,
    PreStepResult,
    RunRequest,
)
from hermes_core.executor import (
    INVALID_ARGUMENTS_CODE,
    ToolResult,
    build_tool_call,
    execute_tool_call,
    safe_diagnostic_type,
)
from hermes_core.registry import ResolvedProfile
from hermes_core.tracing import (
    UNRECOGNIZED_LABEL,
    answer_metadata,
    filter_capability_error,
    filter_capability_trace,
    record_bounded,
    safe_usage,
)
from hermes_core.trace import (
    AgentRun,
    AgentRunManager,
    AgentRunStatus,
    AgentStepType,
)

UNKNOWN_TOOL_LABEL = "unknown_tool"
_VALIDATION_STATUSES = ("valid", "invalid_json", "invalid_schema")
_KNOWN_REASON_CODES = frozenset(r.value for r in AuthorizationReason)
_UNKNOWN_REASON_CODE = "unknown_reason"
PRE_STEP_DEFECT_ERROR = "Unexpected pre-step error [pre_step_error]"


class AgentState:
    """In-progress state for a single agent run."""

    def __init__(self, request: RunRequest, response: object, step_count: int = 0):
        self.request = request
        self.response = response
        self.step_count = step_count


class ConcurrentRunError(RuntimeError):
    """Второй run() на экземпляре, у которого уже есть активный прогон.

    Сообщение статичное: ни subject, ни identity, ни текст обращения в него
    не попадают.
    """


def _failure_code(exc: BaseException) -> str:
    """Детерминированная безопасная категория сбоя прогона (R1, P3).

    Закрытая таблица по isinstance; текст исключения прогона и его имя класса наружу не
    идут (имя класса исключения политики авторизации фиксируется отдельно как
    diagnostic_type шага TOOL_EXECUTION). validation_error — только pydantic ValidationError (в т.ч. неизвестный
    инструмент из ToolCall) и JSONDecodeError; внутренний ValueError этим кодом
    не маркируется. Прочие Exception — agent_execution_error; не-Exception —
    unknown_error. Код только диагностический: на статус, re-raise, авторизацию
    и ответ клиенту не влияет.
    """

    if isinstance(exc, (ValidationError, json.JSONDecodeError)):
        return "validation_error"
    if isinstance(exc, Exception):
        return "agent_execution_error"
    return "unknown_error"


def argument_metadata(item, tool_result: ToolResult) -> tuple[int, str]:
    """(argument_count, validation_status) без значений и имён аргументов."""

    try:
        parsed = json.loads(item.arguments)
    except Exception:  # noqa: BLE001 - любой отказ разбора = invalid_json
        return 0, "invalid_json"
    count = len(parsed) if isinstance(parsed, dict) else 0
    if tool_result.error_type == INVALID_ARGUMENTS_CODE:
        return count, "invalid_schema"
    return count, "valid"



class AgentRuntime:
    """Domain-neutral executor. One instance = one active run at a time."""

    manager_class: type[AgentRunManager] = AgentRunManager
    state_class: type[AgentState] = AgentState

    def __init__(self, client: Any, profile: ResolvedProfile):
        self.client = client
        self._profile = profile
        self.run_manager: AgentRunManager | None = None
        self.outcomes: dict[str, object] = {}
        self.state: AgentState | None = None
        self._degraded_answer = ""
        # Trusted context действителен только внутри run(). `state` сохраняется
        # для диагностики, но после завершения не даёт полномочий (SR-1).
        self._run_active = False
        # Один экземпляр — один активный run(). Lock (не RLock): повторный вход
        # из того же потока тоже отклоняется. Захват неблокирующий.
        self._run_lock = threading.Lock()
        # Поток, которому принадлежит активный прогон. Trusted context и запись
        # в trace доступны только ему; вне активного прогона None. Это ЕДИНСТВЕННЫЙ
        # источник решения о принадлежности (`_run_active` — только диагностика):
        # run() выставляет его из потока-владельца и сбрасывает из него же, поэтому
        # `owner == текущий поток` означает, что поток сейчас внутри run() и run не
        # может завершиться, пока этот же поток исполняет вызов.
        self._run_owner: int | None = None
        # Внутренний признак закрытия trace, независимый от `run.status`: run()
        # ставит его на менеджер завершённого прогона ДО попытки запечатать trace.
        # Если и fail(), и _seal_trace() отказали (status остался RUNNING), запись
        # через публичные execution-методы всё равно закрыта. Это не публичный
        # статус и не поле схемы trace.
        self._closed_manager: AgentRunManager | None = None

    @property
    def profile(self) -> ResolvedProfile:
        """Профиль полномочий. Только чтение: заменить его можно лишь через ``reconfigure``."""

        return self._profile

    def reconfigure(self, profile: ResolvedProfile) -> None:
        """Заменить профиль между прогонами (код приложения).

        Берёт тот же lock, что и ``run()``: во время активного прогона отказ
        (``ConcurrentRunError``), и профиль не может смениться посередине исполнения.
        """

        if not isinstance(profile, ResolvedProfile):
            raise TypeError("profile must be a ResolvedProfile")
        if not self._run_lock.acquire(blocking=False):
            raise ConcurrentRunError("Cannot reconfigure during an active run")
        try:
            self._profile = profile
        finally:
            self._run_lock.release()

    def _trusted_state(self) -> AgentState | None:
        """Trusted context активного прогона — только его потоку-владельцу.

        Владелец читается ОДИН раз (атомарный снимок), решение принимается до
        обращения к `self.state`. Вне прогона (owner is None) и для чужого потока
        возвращается None -> fail-closed.
        """

        owner = self._run_owner
        if owner is None or owner != threading.get_ident():
            return None

        return self.state

    @property
    def last_run(self) -> AgentRun | None:
        """Return the most recent agent run."""

        if self.run_manager is None:
            return None

        return self.run_manager.run

    @staticmethod
    def get_function_calls(response) -> list:
        """Extract function calls from an OpenAI-shaped response."""
        return [
            item for item in response.output
            if item.type == "function_call"
        ]

    def execute_function_calls(self, function_calls: list) -> list[dict[str, str]]:

        tool_outputs = []

        for index, item in enumerate(function_calls):
            started_at = datetime.now(UTC)
            tool_result = self.execute_function_call(item)
            finished_at = datetime.now(UTC)
            duration_ms = (finished_at - started_at).total_seconds() * 1000

            # Один снимок менеджера: проверка и запись — над одним объектом.
            manager = self._writable_manager()
            if manager is not None:
                argument_count, validation_status = argument_metadata(item, tool_result)
                trace_input: dict[str, object] = {
                    # call_id приходит от провайдера (произвольная строка): в trace
                    # только порядковый номер вызова; связь с результатом для LLM
                    # (function_call_output.call_id) не затронута.
                    "call_index": index,
                    "tool": self._tool_label(item.name),
                    "argument_count": argument_count,
                    "validation_status": validation_status,
                }
                if tool_result.diagnostic_type:
                    reason = tool_result.reason_code
                    trace_input["reason_code"] = (
                        reason if reason in _KNOWN_REASON_CODES else _UNKNOWN_REASON_CODE
                    )
                    trace_input["diagnostic_type"] = safe_diagnostic_type(
                        tool_result.diagnostic_type
                    )
                record_bounded(
                    manager,
                    AgentStepType.TOOL_EXECUTION,
                    input=trace_input,
                    # Сырой результат инструмента в trace не пишется: только число полей.
                    output=(
                        None
                        if tool_result.error is not None
                        else {"output_field_count": len(tool_result.output or {})}
                    ),
                    error=tool_result.error,
                    started_at=started_at,
                    finished_at=finished_at,
                    duration_ms=duration_ms,
                )

            tool_outputs.append(self.build_tool_output(tool_result))

        return tool_outputs

    def _writable_manager(self) -> AgentRunManager | None:
        """Менеджер trace, в который сейчас можно писать, иначе None.

        Менеджер читается ОДИН раз и ДО владельца: run() выставляет владельца
        раньше, чем публикует новый менеджер, поэтому чужой менеджер активного
        прогона не может быть получен вместе с owner=None. Запись разрешена,
        пока trace RUNNING и вызов не чужой. Завершённый (COMPLETED/FAILED, в т.ч.
        аварийно прерванный) trace неизменяем. Ручной AgentRunManager (RUNNING,
        без активного run()) по-прежнему пишется — прежний контракт.
        """

        manager = self.run_manager
        if manager is None:
            return None

        owner = self._run_owner
        if owner is not None and owner != threading.get_ident():
            return None

        # Независимо от status: закрытый run() trace не принимает событий, даже
        # если сам статус не удалось перевести из RUNNING (двойной отказ).
        if manager is self._closed_manager:
            return None

        if manager.run.status != AgentRunStatus.RUNNING:
            return None

        return manager

    @staticmethod
    def extract_token_usage(response) -> dict[str, int] | None:

        usage = getattr(response, "usage", None)

        if usage is None:
            return None

        return {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "total_tokens": usage.total_tokens,
        }

    @staticmethod
    def build_tool_output(tool_result: ToolResult) -> dict[str, str]:
        """Convert an internal ToolResult into the Responses API format."""

        output = (
            str(tool_result.output)
            if tool_result.error is None
            else f"Tool execution error: {tool_result.error}"
        )

        return {
            "type": "function_call_output",
            "call_id": tool_result.call_id,
            "output": output,
        }


    def run(self, request: RunRequest) -> str:
        """Один экземпляр — один активный run() (M04-D3).

        Второй вызов (из другого потока или повторный вход) немедленно получает
        ConcurrentRunError и ничего не меняет. Публичные execute_function_call(s)
        — внутренние шаги цикла: trusted context и запись в trace доступны
        только потоку, владеющему активным прогоном.
        """

        # Идентичность вне объявленных профилем ключей не принимается (до любой мутации).
        if not request.trusted.keys() <= self.profile.trusted_keys:
            raise ValueError("run rejected: undeclared trusted key")

        # Захват — первой операцией, до любой мутации и вне try/finally ниже:
        # отклонённый вызов не помечает FAILED чужой прогон и не освобождает
        # чужой lock.
        if not self._run_lock.acquire(blocking=False):
            raise ConcurrentRunError("Agent run already in progress")

        manager: AgentRunManager | None = None
        try:
            # Порядок важен: сначала сброс чужого state и владелец, потом
            # публикация нового менеджера (см. _writable_manager).
            self.state = None
            self.outcomes = {}
            self._run_owner = threading.get_ident()
            manager = self.run_manager = self.manager_class(request.subject_id)
            self._run_active = True

            try:
                return self._run_agent_loop(request)
            except BaseException as exc:
                # Не подавляем: фиксируем безопасный код и пробрасываем как есть,
                # в т.ч. KeyboardInterrupt/SystemExit — trace не остаётся RUNNING.
                # str(exc) не пишем (PII/аргументы).
                try:
                    manager.fail(_failure_code(exc))
                except BaseException:  # noqa: BLE001
                    # Вторичный отказ диагностики не должен подменять исходное
                    # исключение (F-1). Trace закрывается в finally ниже.
                    # Ограничение: подавляется и вторичный KeyboardInterrupt/
                    # SystemExit внутри fail() — наружу идёт исходное исключение.
                    pass
                raise
        finally:
            try:
                if manager is not None:
                    # Сначала независимый признак закрытия, потом попытка seal:
                    # при отказе обоих механизмов запись всё равно закрыта.
                    self._closed_manager = manager
                    try:
                        self._seal_trace(manager)
                    except BaseException:  # noqa: BLE001
                        # Отказ seal не заменяет исходное исключение (F-1/F-2).
                        pass
            finally:
                self._run_active = False
                self._run_owner = None
                self._run_lock.release()

    @staticmethod
    def _seal_trace(manager: AgentRunManager) -> None:
        """Запретить выход из run() с trace в статусе RUNNING (fail-safe)."""

        if manager.run.status == AgentRunStatus.RUNNING:
            manager.run.status = AgentRunStatus.FAILED
            manager.run.finished_at = datetime.now(UTC)
        elif manager.run.finished_at is None:
            # fail() прервали между установкой статуса и времени завершения.
            manager.run.finished_at = datetime.now(UTC)

    def _tool_label(self, name) -> str:
        """Имя инструмента для trace: только ключ реестра профиля, иначе фиксированная метка."""

        if type(name) is str and name in self.profile.tools:
            return name
        return UNKNOWN_TOOL_LABEL

    def execute_function_call(self, item) -> ToolResult:
        tools = self.profile.tools

        try:
            tool_call = build_tool_call(
                tools,
                call_id=item.call_id,
                name=item.name,
                arguments=json.loads(item.arguments),
            )
        except (json.JSONDecodeError, ValidationError):
            if item.name not in tools:
                raise

            # Текст ValidationError содержит значения аргументов от LLM: наружу
            # (LLM, trace) идёт только фиксированный код. item.name — ключ реестра.
            return ToolResult(
                call_id=item.call_id,
                name=item.name,
                error=(
                    f"Invalid arguments for tool '{item.name}' "
                    f"[{INVALID_ARGUMENTS_CODE}]"
                ),
                error_type=INVALID_ARGUMENTS_CODE,
            )

        # Идентичность берётся из TrustedContext активного прогона, не из аргументов
        # модели. Вне run() устаревший state полномочий не даёт -> fail-closed; во время
        # прогона полномочия получает только поток-владелец.
        state = self._trusted_state()
        trusted = (
            {key: state.request.trusted.get(key) for key in self.profile.trusted_keys}
            if state
            else {}
        )
        return self._execute_tool(tool_call, trusted)

    def _execute_tool(self, tool_call, trusted) -> ToolResult:
        """Единственная точка входа в Authorization Gate из цикла (переопределяема для тестов)."""

        return execute_tool_call(
            tool_call,
            self.profile.tools,
            self.profile.context,
            self.profile.policy,
            trusted=trusted,
        )

    def _run_agent_loop(self, request: RunRequest) -> str:
        """Orchestrate the loop; delegates the rest to dedicated helpers."""

        self.state = None
        state = self._start(request)

        if state is None:
            # Fail-closed: прогон уже завершён детерминированным ответом capability.
            return self._degraded_answer

        self.state = state

        for _ in range(self.profile.max_steps):
            function_calls = self.get_function_calls(self.state.response)

            if not function_calls:
                return self._finish()

            self._advance(function_calls)

        raise RuntimeError(
            f"Agent exceeded maximum number of steps: {self.profile.max_steps}"
        )

    def _start(self, request: RunRequest) -> AgentState | None:
        """Run pre-steps, then start the model loop.

        Возвращает None, если pre-step режима ``degrade`` завершился ожидаемым отказом:
        прогон уже завершён детерминированным ответом, модель и инструменты не вызывались.
        """

        contexts: list[str] = []
        for resolved in self.profile.pre_steps:
            try:
                result = self._run_pre_step(resolved, request)
            except PreStepDegrade as degrade:
                self._degraded_answer = resolved.degraded_response
                self._finish_degraded(degrade, resolved.capability_id)
                return None
            if result.context is not None:
                contexts.append(result.context)

        # Доверенная идентичность доступна инструментам уже с первого вызова.
        state = self.state_class(request, None)
        self.state = state
        response = self._call_model(self._build_initial_input(request, contexts))
        self._record_llm_step({"message_length": len(request.message)}, response)
        state.response = response

        return state

    def _run_pre_step(self, resolved, request: RunRequest) -> PreStepResult:
        """Execute one pre-step, record its (filtered, bounded) trace, keep its outcome."""

        step = resolved.step
        vocabulary = self.profile.vocabulary_for(resolved.capability_id)
        started_at = datetime.now(UTC)

        def record(trace_input, trace_output, trace_error, *, core_error=False):
            finished_at = datetime.now(UTC)
            record_bounded(
                self.run_manager,
                step.step_type,
                input=filter_capability_trace(trace_input, vocabulary),
                output=filter_capability_trace(trace_output, vocabulary),
                error=(
                    trace_error
                    if core_error
                    else filter_capability_error(trace_error, vocabulary)
                ),
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=(finished_at - started_at).total_seconds() * 1000,
            )

        try:
            result = step.run(request, dict(self.outcomes))
            if not isinstance(result, PreStepResult):
                raise TypeError("pre-step returned an invalid result")
        except PreStepDegrade as exc:
            if step.on_failure != "degrade":
                # Не заявленный режим: трактуется как дефект, не как тихий пропуск.
                record(None, None, PRE_STEP_DEFECT_ERROR, core_error=True)
                raise RuntimeError("pre-step degraded without declaring degrade") from None
            record(exc.trace_input, exc.trace_output, exc.trace_error)
            raise
        except PreStepDefect as exc:
            record(exc.trace_input, exc.trace_output, exc.trace_error)
            if exc.original is not None:
                raise exc.original from None
            raise
        except Exception:
            # Текст и имя исключения capability в trace не пишутся.
            record(None, {"unexpected_error": True}, PRE_STEP_DEFECT_ERROR, core_error=True)
            raise

        self.outcomes[step.name] = result.outcome
        if result.record:
            record(result.trace_input, result.trace_output, result.trace_error)
        return result

    @staticmethod
    def _build_initial_input(request: RunRequest, contexts: list[str]):
        if not contexts:
            return request.message

        return [
            *({"role": "developer", "content": c} for c in contexts),
            {"role": "user", "content": request.message},
        ]

    def _advance(self, function_calls: list) -> None:
        tool_outputs = self.execute_function_calls(function_calls)

        self.state.response = self._call_model(
            tool_outputs,
            previous_response_id=self.state.response.id,
        )
        self.state.step_count += 1

        # Результаты инструментов уходят в LLM, но не в trace: только счётчик.
        self._record_llm_step({"tool_output_count": len(tool_outputs)}, self.state.response)

    def _finish(self) -> str:
        llm_text = self.state.response.output_text
        composer = self.profile.composer
        if composer is None:
            answer, extra = llm_text, {}
        else:
            answer, extra = composer.compose(dict(self.outcomes), llm_text)

        # Полный ответ возвращается клиенту, но в trace — только метаданные.
        output: dict[str, object] = answer_metadata(answer)
        output.update(filter_capability_trace(
                extra, self.profile.vocabulary_for(self.profile.composer_capability_id)
            )
            or {})

        record_bounded(self.run_manager, AgentStepType.FINAL, output=output)

        self.run_manager.complete()

        return answer

    def _finish_degraded(self, degrade: PreStepDegrade, capability_id: str | None = None) -> None:
        """Детерминированное завершение при ожидаемом отказе pre-step режима degrade."""

        record_bounded(
            self.run_manager,
            AgentStepType.FINAL,
            output={
                **answer_metadata(self._degraded_answer),
                "degraded": True,
                **(
                    filter_capability_trace(
                        degrade.final_trace, self.profile.vocabulary_for(capability_id)
                    )
                    or {}
                ),
            },
        )
        self.run_manager.complete()

    def _call_model(self, model_input, *, previous_response_id: str | None = None):
        kwargs = {"model": self.profile.model, "input": model_input}

        if previous_response_id is None:
            kwargs["tools"] = [spec.to_llm_schema() for spec in self.profile.tools.values()]
        else:
            kwargs["previous_response_id"] = previous_response_id

        return self.client.responses.create(**kwargs)

    def _record_llm_step(self, input_payload: dict, response) -> None:
        record_bounded(
            self.run_manager,
            AgentStepType.LLM_CALL,
            input=input_payload,
            output={
                # response_id — произвольная строка провайдера: в trace не пишется.
                "model": self.profile.model,
                "usage": safe_usage(self.extract_token_usage(response)),
            },
        )
