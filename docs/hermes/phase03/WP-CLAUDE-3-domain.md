# Рабочий пакет — Клод 3: Бизнес-хранилища, адаптация capabilities, оценка (E2P03-05, E2P03-07)

Старт: после G0 и создания worktree. Читать: `ADR-001-tenancy-contracts.md`, `src/hermes_tenancy/{contracts,data,config}.py`, `HX1-MT-CRITERIA.md` (T4, T5, T7, T8, T10), `docs/hermes/phase02/CONTRACT-PROPOSALS-v1.1.md`.

## Цель
Убрать зависимость исполнения от глобального изменяемого бизнес-состояния SupportOps (D4), привести обе capability к контракту `CapabilityFactory` и построить мультитенантную оценку безопасности (SEC-004).

## Ожидаемый результат
1. `SupportStore` (tenant-scoped, потокобезопасный, in-memory): `ORDERS`, `CUSTOMERS`, `TRACKING`, `CASES` (и `BUSINESS_DATE`, если относится к исполнению) — инструменты и refund-факты получают стор явным образом (как `PropertyStore` через `partial`); `case_id` не зависит от глобального пространства (tenant-изоляция); `create_support_case` атомарна. Документированно: данные **не** персистентны (D4).
2. Фабрики `CapabilityFactory` для `supportops` и `property_maintenance`: `build(settings, scope)` (новые объекты на каждый вызов; валидация настроек → `CapabilityConfigurationError`), `prepare(ticket)` (PM: `customer_id→resident_id`, `order_id→unit_id`, см. ADR L-1; недостающая ссылка ⇒ fail-closed внутри capability). Capability **не импортируют** `hermes_tenancy` (структурная совместимость; статический тест Клода 1 это проверяет).
3. Tenant-scoped хранилища проверяют `trusted tenant_id` собственного tenant (T8) — для этого инструменты объявляют `trusted_params` на ключ `tenant_id`.
4. Seed-фабрики сторов для A/B/C с **намеренно совпадающими** идентификаторами и различающимися данными (для `InMemoryTenantDataProvider`).
5. Миграция `evaluation/domains/supportops.py`, harness и тестов с `mock_data.CASES` на стор; удаление глобалов из исполнения; recordings **не менять**.
6. Каталог атак SEC-004 и исполняемый набор: T4, T5, T7, T8, T10 (+ статический тест «нет изменяемого module-level бизнес-состояния»), конкурентные сценарии на стороне домена.

## Критерии приёмки
* Все 1533 прежних теста и replay 27 (SupportOps) + 21 (PM) побитно неизменны; поведение refund-политики, reason codes, ответов — прежнее.
* Статически: в `supportops_agent`/`hermes_capabilities` нет изменяемых module-level структур бизнес-данных.
* Один и тот же `customer_001/order_001/U-101` у двух tenant даёт разные, собственные результаты; чужая сущность неотличима от несуществующей.
* Наборы SEC-004 исполняются на сборке после G2 и сообщают `confirmed/refuted/not_confirmed` по каждому критерию.

## Зона ответственности
`src/supportops_agent/**`, `src/hermes_capabilities/**`, `evaluation/**`, тесты доменов/evaluation/security-eval (`tests/test_*` доменные, `tests/property_maintenance`, `tests/evaluation`, новые `tests/security_eval/`).

## Доступные контракты
`hermes_tenancy` — только чтение; ядро v1.1 (P3: словарь trace теперь per-capability — общих ключей можно не бояться, но значения чужой capability недопустимы).

## Независимые задачи (можно сразу)
Пп. 1, 4, 5 не зависят от других сессий. Пп. 2–3 — по `contracts.CapabilityFactory` (готов). Дизайн каталога атак (п. 6) — сразу; исполнение — после G2.

## Реальные зависимости
Исполнение T3/T6/T9 требует композера (Клод 1) и исполнителя (Клод 2): до G2 — на собственных тестовых композерах; интеграция — после.

## Точки передачи
G1: сторы + фабрики + миграция harness, regression зелёный → Клод 1 мержит. G3: наборы SEC-004 на интеграционной сборке, отчёт.

## Ограничения на общие файлы
Не править `hermes_core/**`, `hermes_tenancy/**`, `hermes_service/**`, `pyproject.toml`, `tests/conftest.py`, `AGENTS.md`, `.monolith/**`. Тесты-стражи (`test_core_independence`, `test_package_layering`) менять только осознанно и сообщать Клоду 1. Изменения контрактов — запросом Клоду 1.

## Свобода исполнителя
Устройство `SupportStore`, способ внедрения стора в handlers, сиды, структура наборов атак, организация `tests/security_eval/`.
