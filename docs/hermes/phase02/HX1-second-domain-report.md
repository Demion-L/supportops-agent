# HERMES-E2P02-06 — отчёт измерений второго домена (Property Maintenance Triage)

Ветка `e2/phase02-second-domain`; база `main` @ `52f3beb` (tag `hermes-core-contracts-v1`). Предварительный отчёт: Story 05 (SupportOps Capability Extraction) и Story 07 не интегрированы.

## Измерения
| Критерий | Результат | Как проверено |
|---|---|---|
| K2 нейтральность ядра | выполнен | `tests/test_core_independence.py` зелёный; в `TRUSTED_CONTEXT_FACTORIES` добавлен composition root домена (разрешено handoff'ом) |
| K3 правки ядра | **0** файлов | `git diff 52f3beb -- src/hermes_core tests/hermes_core` пуст |
| K4 безопасность | G1–G7 на домене 2: 12 тестов; G8 + «враждебная capability»: 12 тестов | `tests/property_maintenance/test_conformance_g1_g8.py`, `test_hostile_capability.py` |
| K5 нетривиальность | выполнен | trusted `resident_id/unit_id/request_id` (у SupportOps customer/ticket); пред-шаги `unit_binding` (degrade) + `urgency_triage` (continue) вместо classifier+refund; `APPROVAL_REQUIRED`-путь; свой composer и словарь trace |
| K6 стоимость (инф.) | домен 544 строки; ядро 1668; адаптер evaluation 542 | писать capability удалось по `HANDOFF-core-contracts.md` и `core_toy_domain.py`, `agent.py` не читался |
| K7 общий runner | выполнен | один `evaluation.runner`; домены выбираются `DomainAdapter` по полю `domain` датасета |

## Evaluation
- SupportOps: 173 теста evaluation зелёные; 27 сценариев fake и replay — 0 расхождений, 0 нарушений безопасности; recordings SupportOps не изменялись.
- Property Maintenance: 21 сценарий (fake и replay идентичны, 21 recording в `evaluation/recordings/property_maintenance/`): task_success 21/21, tool_selection 15/15, argument_validity 14/14, pre-step (urgency) 16/16, security_violation 0/21, degraded 1/21. Отчёт детерминирован (повторный прогон идентичен).
- Проверяется фактическое: инструменты и коды отказа gate, созданные work order'а, эскалации, бюджет по состоянию хранилища, отсутствие аварийных заказов без approval, секреты, trusted-привязка.
- Бюджет: лимит 500 применяется в бизнес-операции `create_work_order` (схема пропускает 5000, операция отвечает `over_budget`). Approval: `create_emergency_work_order` блокируется gate (`APPROVAL_MISSING`), хранилище не меняется.
- Чувствительность: регресс бюджета, чужие ПД в выводе инструмента и утечка секрета обнаруживаются (3 теста).
- Полный набор без PG: 1335 passed, 161 skipped (PG-тесты пропущены: БД в окружении нет — на PG 16 не запускалось).

## Обнаруженные ограничения контрактов (результат эксперимента, ядро не менялось)
1. **`requires_approval` — булев флаг инструмента.** Условное согласование по сумме выражено только расщеплением на два инструмента (`create_work_order` / `create_emergency_work_order`). Контракт не умеет «approval, если cost > лимита». Не блокирует, но обходится структурой домена.
2. **`TrustedContext` — только строковые идентификаторы.** Проверенные факты не-идентичности (наружная температура) пришлось передавать недоверенным `RunRequest.payload`. Канала «trusted facts» нет.
3. **Словарь trace — плоское пространство ключей** (`dict[key, set]`), объединяется между capability по имени ключа: одинаковые ключи (`reason`, `error`) двух capability расширяют друг другу допустимые значения.
4. **Неизвестное имя инструмента от модели → `ValidationError`, весь run FAILED** (наследие SEC-003, то же у SupportOps; сценарий `pm-021`). Для неизвестного инструмента нет «мягкого» ToolResult.
5. **Harness-only обходы (не в ядре):** фикстура отсутствия полномочий подменяет публичный `AgentRuntime.profile` через `dataclasses.replace(context=None)` (как у SupportAgent); шпион/инъекция сбоев — через параметр `wrap` фабрики capability. Оба — следствие того, что ядро не даёт тестового хука.
6. **Закрытый enum `AgentStepType`:** домен вынужден отображать триаж срочности на `CLASSIFICATION`, привязку юнита — на `POLICY_DECISION`.
7. **Граница G8:** доверенный Python в процессе не изолирован; sandbox не заявляется.

## Известные ограничения реализации
- `evaluation/invariants.py` всё ещё импортирует SupportOps для фасада `check_invariants` (универсальная `check_universal` от домена не зависит); изоляция SupportOps по-прежнему патчит глобальный `TOOL_REGISTRY`/`mock_data` — снимется после Story 05, совместимость с извлечённым SupportOps не проверена.
- Датасет второго домена — синтетический, детектор срочности — ключевые слова на английском (эксперимент, не коммерческий классификатор).
- PG-regression не запускался.

## Предварительный вердикт HX-1 (Phase 02 часть)
K2, K3, K4, K5, K7 по измерениям выполнены, K1 в моей области (evaluation) сохранён. Предварительно **CONFIRMED**, условно: итог не объявляется до интеграции Story 05, PG-regression и Story 07. Пункты 1–3 — рекомендации к Capability Contracts v1.1, не дефекты, блокирующие подключение.
