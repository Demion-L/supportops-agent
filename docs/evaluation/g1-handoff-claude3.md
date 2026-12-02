# G1 handoff — Claude 3 (E2P03-05 Tenant Data Isolation, подготовка E2P03-07)

Baseline: `354d095`. Ветка: `e2/p03-c3-domain`. Push/merge не выполнялись.

## Коммиты
* `6a0dbdd` — E2P03-05: tenant-scoped business stores, capability factories, удалено глобальное изменяемое состояние.
* `9ab8b3c` — E2P03-07 (подготовка): каталог SEC-004, исполняемые проверки, negative controls, вердикты.
* Документы `docs/evaluation/*` — отдельный коммит поверх `9ab8b3c` (см. `git log`; для интеграции брать HEAD ветки).

## Готовность фабрик
`hermes_capabilities.supportops.factory` и `...property_maintenance.factory` реализуют `CapabilityFactory.build/prepare`,
берут стор из `TenantDataScope`, валидируют settings (ошибка — `hermes_capabilities.errors.CapabilityConfigurationError(ValueError)`),
делают инструменты tenant-bound (`trusted_params` содержит `tenant_id`). Без персистентности (D4).

## Доказательства изоляции
* Статический guard `tests/test_no_global_business_state.py` (0 изменяемых module-level структур, negative controls на самом guard).
* Поведенческие проверки MT-01…MT-08, AC-01…AC-04; 14 negative controls обнаруживаются.
* Реплей/fake отчёты 27+21 сценариев байт-в-байт совпадают с baseline; recordings/datasets не менялись.

## Просьбы к Claude 1
1. `tests/conftest.py`: убрать фикстуру `mock_data.CASES.clear()` (сейчас — tripwire-shim `_RetiredCases`).
2. Композер: считать `ValueError` из `build` ошибкой конфигурации.
3. `tests/security_eval/rig.py` — временная замена композера до G2; заменить на интегрированный стек.
Guard-тесты `test_core_independence` / `test_package_layering` не менялись.

## Ограничения
PG-тесты (161) не запускались локально (PG недоступен). T3/T8/T9/T10 — `not_confirmed` до G2. Реальных LLM-вызовов нет.

## Зависимости
G2: интегрированный композер/исполнитель (Claude 1/2) для сценариев `needs_g2`.
