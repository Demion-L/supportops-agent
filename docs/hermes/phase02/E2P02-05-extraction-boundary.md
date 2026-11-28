# HERMES-E2P02-05 — граница извлечения SupportOps (подготовительный этап)

Статус: РЕАЛИЗОВАНО (после contract freeze v1, baseline `52f3beb`). См. итоговый отчёт сессии и `E2P02-05-migration-handoff-claude3.md`.
Фактическая раскладка: `hermes_capabilities/supportops/{capability,agent,tools,authorization,executor,agent_state,run_manager}.py`; домен остался в `supportops_agent/{business,classification,models}`.
База: `55d8d38`. Ветка: `e2/phase02-supportops-capability`.

## 1. Что становится capability `supportops`

| Сегодня | Куда (в `hermes_capabilities/supportops/`) | Зависимость |
|---|---|---|
| `business/*` (policy, refund_*, support_tools, mock_data) | домен, переезд/реэкспорт | нет |
| `classification.py` (классификатор, интенты, `format_classification_context`) | `PreStep` (`on_failure="degrade"`) | контракт `PreStep` |
| `RefundEvaluationOrchestrator` + `build_policy_context` | `PreStep` (`on_failure="continue"`) | контракт `PreStep` |
| `compose_final_answer`, `CLASSIFICATION_FAILURE_RESPONSE` | `FinalComposer`, `degraded_response` | контракт `FinalComposer` |
| 5 инструментов и `*Arguments` из `tools/definitions.py` | `ToolSpec` (`trusted_params`) | после merge E2P02-03 |
| `_KNOWN_INTENTS`, `_KNOWN_POLICY_REASONS`, `_safe_tool_label` (agent.py) | `trace_vocabulary` | контракт + E2P02-04 |
| `SUPPORT_AGENT_ID/ALLOWED_TOOLS`, `support_agent_context()` (authorization.py) | `AgentProfile` владельца приложения (не capability, G8) | E2P02-03/04 |
| `SupportTicket`, `OrderRecord`, `SupportCase`, `OrderStatus`, `CasePriority` (models.py) | доменная часть моделей | независимо (моя зона) |

Остаётся в ядре (не мигрирует): `AgentRun`, `AgentStep`, `AgentStepType`, `AgentRunStatus`, lock/owner/seal/fail-closed, `ToolResult`, gate.

## 2. Разделение `models.py` (независимая часть, моя зона)

Два набора символов с нулевым пересечением:

- домен: `SupportTicket`, `OrderRecord`, `OrderStatus`, `SupportCase`, `CasePriority`;
- trace: `AgentRun`, `AgentStep`, `AgentStepType`, `AgentRunStatus`.

Потребители: домен — 16 тестовых файлов, `classification`, `business/*`, `tools/definitions`, `runtime/agent*` (там же `SupportTicket`, что снимается только в E2P02-04), `evaluation/runner.py`, `run_agent.py`, `scripts/eval_classification.py`.
Решение по выполнению: сохранить совместимый реэкспорт `supportops_agent.models`, пока `runtime/**` (зона Клода 1) импортирует `SupportTicket`; убрать реэкспорт только после E2P02-04.
Замечание: `AgentRun.summary()` и `AgentStepType.CLASSIFICATION/POLICY_DECISION` содержат доменные по названию, но универсальные по форме элементы. Менять их — зона Клода 1 (`models.py` trace-часть переезжает в 04), прошу уточнить владельца.

## 3. Что сделано сейчас (независимо от D1)

- `tests/test_domain_models_characterization.py` — фиксирует JSON-схемы доменных моделей, значения enum, `extra="forbid"`, нормализацию и значения по умолчанию. Эти ожидания не меняются при разделении.
- Базовый прогон в worktree до изменений: 793 passed (без PG), после добавления теста — +11 passed.

## 4. Зависимости и открытые вопросы к Клоду 1

1. Контракты (E2P02-02) — для `PreStep`, `FinalComposer`, `ToolSpec`, `trace_vocabulary`.
2. Реестр (E2P02-03) — для переноса определений инструментов.
3. Runtime (E2P02-04) — для обнуления доменных импортов в `runtime/agent.py` и доведения ratchet до нуля.
4. Вопрос: кто разделяет trace-часть `models.py` (в плане §5 — «в 04»)? Предлагаю: Клод 2 делает перенос доменной части, Клод 1 — переименование `ticket_id→subject_id`.
