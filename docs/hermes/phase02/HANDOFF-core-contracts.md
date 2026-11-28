# Handoff: hermes_core (E2P02-02/03/04) — для Клода 2 и Клода 3

**Статус: CONTRACT FREEZE v1** (после интеграции: `AgentRuntime.profile` — read-only, замена только через `reconfigure()`; `supportops_agent.runtime/tools` удалены, SupportOps — `hermes_capabilities.supportops`; инструменты — неизменяемые `ToolSpec`, глобального реестра нет; см. `PHASE-02-VALIDATION.md` §1) · tag `hermes-core-contracts-v1` · `main` содержит ядро (merge `0e8f279`, проверенный коммит `da81715`; дерево идентично). Старт Stories 05 и 06 — от этого `main` (или тега).
Заморозка не запрещает обоснованных изменений: если эксперимент HX-1 покажет недостаточность контрактов, правка оформляется **запросом Клоду 1** с обоснованием и явно согласуется (она считается дефектом контрактов, HX-1 K3). Молча менять `hermes_core/**` нельзя.

## Что полностью готово
`hermes_core/`: `contracts` (TrustedContext, RunRequest, ToolSpec, PreStep*, FinalComposer, Capability, AgentProfile), `registry` (resolve, fail-closed сборка), `runtime` (AgentRuntime), `authorization` (Gate), `executor`, `trace` (AgentRun/AgentStep/AgentRunManager — **универсальные trace-модели, ответственность ядра**), `tracing` (bounded/metadata-only, фильтр словаря). Тесты: `tests/hermes_core/`, `tests/test_core_independence.py`. PG 16: 1418 passed.

## Клод 2 (E2P02-05) — передаётся
- `src/supportops_agent/business/**`, `classification.py`, доменная часть `models.py` (`SupportTicket`, `OrderRecord`, `SupportCase`, `OrderStatus`, `CasePriority`), `tools/definitions.py` (инструменты SupportOps и глобальный `TOOL_REGISTRY`; ядро его не использует), новый `hermes_capabilities/supportops/**`, доменные тесты.
- **Временные адаптеры, которые устраняет Story 05:** (1) `runtime/agent.py` — оболочка `SupportAgent` + `ClassificationStep`/`RefundEvaluationStep`/`RefundComposer`/`support_capability`/словарь trace; права подставляются `dataclasses.replace(resolved, context=..., policy=...)`; профиль пересобирается на каждый `run()`; (2) `ToolDefinition.to_spec()` — снимок изменяемого `ToolDefinition` в `ToolSpec` (тесты мутируют `TOOL_REGISTRY`); (3) `tools/executor.py` и `tools/authorization.py` — совместимые обёртки (`trusted_customer_id/ticket_id`, `support_agent_context`); (4) `runtime/agent_state.py` (`.ticket`), `runtime/run_manager.py` (`ticket_id`), `AgentRun` с алиасом `ticket_id`; (5) ratchet `tests/test_core_coupling_baseline.py` — довести до нулей.
- **Разделение trace-моделей уже выполнено ядром.** `AgentRunStatus/AgentStep/AgentStepType` re-экспортируются из `supportops_agent.models` (блок «Trace models are domain-neutral…» в конце файла) и `AgentRun` — подкласс с алиасом `ticket_id`. Клод 2 при разделении `models.py` **не переносит и не меняет trace-определения** — только доменные модели; блок re-export и подкласс `AgentRun` сохраняются, пока живут тесты на `ticket_id` (решение об их удалении — после 05, по согласованию). Конфликтов с Клодом 1 по `models.py` не ожидается: Клод 1 его больше не правит.
- Не трогать `hermes_core/**` и `tests/hermes_core/**` (запрос Клоду 1).

## Клод 3 (E2P02-06) — доступные интерфейсы
`CapabilityRegistry`, `AgentProfile`, `AgentRuntime(client, resolved)`, `RunRequest/TrustedContext`, `PreStep`/`FinalComposer`, `PreStepDegrade/Defect`; conformance-набор `tests/hermes_core/test_core_conformance.py` (расширять `CAPABILITY_CASES`/фабрикой — согласовать с Клодом 1); враждебные фикстуры — по образцу `core_toy_domain.py`. Evaluation harness по-прежнему SupportOps-специфичен (`SupportAgent`, глобальный `TOOL_REGISTRY`, `mock_data`) — параметризация `evaluation/**` принадлежит Клоду 3; для второго домена fault-injection делается копией `ToolSpec` (`dataclasses.replace(spec, handler=...)`).

## Что гарантирует G8 и что нет
Гарантируется: capability не получает `ExecutionContext`/policy/runtime; права — только из `AgentProfile.allowed_tools` (∩ объявленных инструментов, проверяется при сборке); `ResolvedProfile`, `ToolSpec`, `Capability`, `TrustedContext`, словари и множества внутри них неизменяемы через присваивание атрибутов, `__setitem__` и мутирующие методы коллекций; входные коллекции копируются (`tests/hermes_core/test_core_immutability.py`).
**Не гарантируется** (sandbox и недоверенные сторонние плагины вне scope): защита от произвольного вредоносного Python — `object.__setattr__`, изменение атрибутов класса (`arguments_model.model_config`), интроспекция, мутация состояния самих объектов `PreStep`/`FinalComposer`/handler/policy, прямой доступ к `AgentRuntime`. Capability — код, которому доверяет разработчик приложения; ядро защищает от ошибок и от LLM, не от злонамеренного кода внутри процесса.
Найденное при проверке: `AgentRuntime.profile` — публичный переприсваиваемый атрибут (его используют оболочка `SupportAgent` и тесты). Capability его не получает, поэтому это не путь эскалации через capability-интерфейс; но подмена профиля кодом приложения посреди прогона из другого потока изменила бы права. Рекомендация: сделать атрибут только для чтения после устранения оболочки (05) — до тех пор остаётся как есть.

## Ограничения до Phase 03
`tenant_id` не обязателен в `TrustedContext`; нет tenant-конфигурации/изоляции; `Scope` в `hermes_service` — закрытый enum `tickets:*`; моста сервис→ядро нет (API-004 M03); модели отдаются все объявленные инструменты профиля (Gate отказывает); провайдер LLM — форма OpenAI Responses; канала approval нет (`requires_approval` = не выполняется).

---

## Как написать Capability (всё, что нужно знать)

```python
from hermes_core.contracts import AgentProfile, Capability, ToolSpec, PreStepResult, RunRequest, TrustedContext
from hermes_core.registry import CapabilityRegistry
from hermes_core.runtime import AgentRuntime

cap = Capability(id="my_domain", tools=(ToolSpec(...),), pre_steps=(...,), composer=..., trace_vocabulary={...}, degraded_response="...")
profile = AgentProfile(agent_id="...", capabilities=("my_domain",), allowed_tools=frozenset({...}),
                       model="...", max_steps=10, trusted_keys=frozenset({"resident_id"}))
runtime = AgentRuntime(client, CapabilityRegistry([cap]).resolve(profile))
runtime.run(RunRequest(subject_id=..., message=..., trusted=TrustedContext({"resident_id": ...}), payload=<domain input>))
```

Правила, которые ядро проверяет само (fail-closed при `resolve` — `RegistryError`):
- `arguments_model` обязан иметь `extra="forbid"`; `trusted_params` (`kwarg handler'а → ключ TrustedContext`) не должен пересекаться с полями аргументов, ключ обязан быть в `profile.trusted_keys`.
- Имена инструментов/pre-step уникальны; не больше одного `composer`; `degrade`-шаг требует `degraded_response`.
- `allowed_tools` ⊆ инструментов выбранных capability. Capability **никогда** не получает `ExecutionContext`/policy.
- `run()` отклоняет `TrustedContext` с ключами вне `profile.trusted_keys`.
- Строки в trace от pre-step (`trace_input/output/error`, `final_trace`) проходят закрытый словарь `trace_vocabulary` (`{ключ: допустимые значения}`; ошибки — под ключом `"error"`); всё остальное → `unrecognized_value`. Числа/bool/None проходят без словаря.
- `TrustedContext` создаёт **только код приложения** (список разрешённых мест — `tests/test_core_independence.py`). Добавляя новое место (например, адаптер второго домена), расширьте список осознанно.
- Handler получает доверенные значения только через `trusted_params`; отсутствующий ключ → `None` (handler обязан отказать).
- Режимы pre-step: `degrade` — шаг бросает `PreStepDegrade` (прогон завершается фиксированным ответом, без модели/инструментов); `continue` — шаг сам возвращает статус в `PreStepResult`. Программный дефект: `PreStepDefect(..., original=exc)` (trace + повторный выброс `exc`).
- `requires_approval=True` → инструмент не выполняется (канала approval пока нет).

## Conformance G1–G8
`tests/hermes_core/test_core_conformance.py`: параметризован `CAPABILITY_CASES`. Чтобы прогнать гарантии на своей capability, добавьте фабрику рядом с `core_toy_domain.build` (свою capability + профиль) — правки только в `tests/hermes_core/` по согласованию с Клодом 1 (общий файл).
