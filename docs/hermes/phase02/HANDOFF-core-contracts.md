# Handoff: hermes_core (E2P02-02/03/04) — для Клода 2 и Клода 3

Ветка `e2/phase02-modular-core`. Контракты утверждены владельцем (D1–D3). Код: `src/hermes_core/`. Тесты ядра: `tests/hermes_core/`, `tests/test_core_independence.py`.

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

## Что остаётся «швом» для Клода 2 (E2P02-05)
`src/supportops_agent/runtime/agent.py` — **временная оболочка**: `SupportAgent(AgentRuntime)` + SupportOps-capability (`ClassificationStep`, `RefundEvaluationStep`, `RefundComposer`, `support_capability`, словарь trace). Права (`context`/`policy`) приходят от приложения и подставляются в `ResolvedProfile` через `dataclasses.replace` — это совместимость с существующими тестами. Задача Клода 2: вынести всё SupportOps-специфичное в `hermes_capabilities/supportops/`, оставив оболочку тонкой/удалив её; ratchet `tests/test_core_coupling_baseline.py` обнуляется осознанно.
Также временно: `tools/definitions.ToolDefinition` (изменяемый) → `to_spec()` (снимок `ToolSpec`); тесты мутируют `TOOL_REGISTRY`, поэтому оболочка пересобирает профиль на каждый `run()`. Перевод инструментов сразу на `ToolSpec` — тоже в 05.
`AgentRun` в SupportOps — подкласс с алиасом `ticket_id` (в ядре `subject_id`).

## Для Клода 3
Ядро не импортирует evaluation. Харнесс по-прежнему подменяет глобальный `TOOL_REGISTRY` SupportOps и работает только с `SupportAgent`. Для второго домена `AgentRuntime` строится напрямую из `ResolvedProfile`; обёртывание handler'ов для fault-injection можно делать копией `ToolSpec` (`dataclasses.replace(spec, handler=...)`) в новом реестре, без глобальных патчей — это и снимает ограничение «не потокобезопасно». Правки ядра (`hermes_core/**`) — только запросом Клоду 1; каждая считается дефектом контракта (HX-1 K3).

## Известные ограничения (честно)
- В запрос к модели передаются все объявленные инструменты профиля (как раньше), а не только `allowed_tools`: Gate по-прежнему отказывает. Сужение набора — отдельное решение (меняет поведение модели).
- Провайдер LLM — форма OpenAI Responses (`client.responses.create`); интерфейс провайдера не вводился.
- `tenant_id` в `TrustedContext` пока не обязателен (Phase 03).
