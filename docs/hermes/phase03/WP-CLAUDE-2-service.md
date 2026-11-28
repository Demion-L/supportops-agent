# Рабочий пакет — Клод 2: Service, PostgreSQL, RunExecutor (E2P03-03 repo, E2P03-06)

Старт: после G0 и создания worktree. Читать: `ADR-001-tenancy-contracts.md`, `src/hermes_tenancy/{config,contracts,errors}.py`, `HX1-MT-CRITERIA.md` (T3-PG, T8, T9), `docs/security/api-004-security-contract.md`.

## Цель
Соединить HERMES Service с общим ядром через tenancy-контракты: хранить версионную конфигурацию tenant в PostgreSQL, принимать необязательный `profile`, исполнять run через минимальный `RunExecutor` с claim/fencing и без ложного успеха.

## Ожидаемый результат
1. Миграция `0002_*` (0001 **не менять**): `tenants`, `tenant_configs` (append-only, неизменяемые версии), `runs.execution_profile`, `runs.config_version`, FK на `tenants` (D9) с **корректным backfill** существующих `api_credentials/tickets/runs`; никакого неявного каскадного удаления (`ON DELETE` не `CASCADE`).
2. `PgTenantConfigRepository` по контракту `TenantConfigRepository` (хранение `TenantConfig.to_dict()`, проверка `config_hash`/строгий `from_dict` при чтении; повреждённая строка → fail-closed).
3. `PgRunStore` (`claim_next / record_config_version / complete / fail`) с fencing; `max_attempts=1`; `running` не перехватывается.
4. `RunExecutor` по нормативной последовательности ADR §3/`contracts.RunExecutor`; против `TenantComposer` (порт; до интеграции — fake композер).
5. `POST /v1/tickets`: необязательное `profile` по ADR §5 (обратная совместимость, идемпотентность, единый 422), `GET /v1/tickets/{id}` показывает исход (status/answer/failure_code) без новых утечек.
6. Статический guard: каждый SQL-текст в `hermes_service` либо содержит предикат tenant, либо находится в явном allowlist (credential по префиксу, claim); тест не выдаётся за эквивалент RLS (D5).
7. PG-интеграционные тесты: T9 (PG-часть), T8 (HTTP), вариант T3 через PG-claim (≥ 50 run).

## Критерии приёмки
* Все существующие тесты HTTP/PG проходят без ослабления; существующий контракт API обратно совместим (hash без `profile` побитно прежний — тест на старых фикстурах).
* Нет ложного успеха: `completed` только при `COMPLETED`-trace и непустом ответе; сбой/рассинхронизация fence → без записи; исключения не просачиваются текстом (только закрытые коды).
* `failure_code` ∈ `EXECUTION_FAILURE_CODES`; модель не вызывается при отказе композиции (T9).
* Миграция применима на пустую БД и на БД с данными 0001; повторный запуск идемпотентен.

## Зона ответственности
`src/hermes_service/**`, `src/hermes_service/db/migrations/0002_*`, `tests/service`, `tests/integration`, `tests/db`, `tests/repositories`, `tests/security_pg`.

## Доступные контракты
`hermes_tenancy` (config, contracts, errors, trusted, data) — **только чтение**; ядро v1.1.

## Независимые задачи (можно сразу)
Миграция + репозиторий конфигурации; `PgRunStore` и fencing; `profile` в API и идемпотентность; SQL-guard.

## Реальные зависимости
`RunExecutor` на реальном композере — после G2 (Клод 1, E2P03-04); до этого — fake композер и fake `CapabilityFactory`. Реальные фабрики и сторы — от Клода 3 (G1+).

## Точки передачи
G1: репозиторий+миграция+RunStore+API в ветке, regression зелёный → Клод 1 мержит. G2: исполнитель на реальном композере, вертикальный сценарий A/B/C.

## Ограничения на общие файлы
Не править `hermes_core/**`, `hermes_tenancy/**`, `hermes_capabilities/**`, `supportops_agent/**`, `evaluation/**`, `pyproject.toml`, `tests/conftest.py`, `AGENTS.md`, `.monolith/**`. Изменения контрактов — запросом Клоду 1. Нумерация миграций: только `0002`.

## Свобода исполнителя
Схема таблиц/индексов, SQL, структура модулей, формат тела 422 (при соблюдении неразличимости и отсутствия эха), способ планирования вызова `execute_next` (вне Durable Orchestration).
