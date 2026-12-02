# Handoff Клода 2 → Клод 1: G1 (E2P03-03 repo + независимая часть E2P03-06)

Ветка `e2/p03-c2-service`, baseline `354d095` (G0). Merge выполняет Клод 1 после своей проверки. Файл добавлен новым, в каталог Клода 1; правок чужих файлов в нём нет.

## Что реализовано (только `src/hermes_service/**` и тесты своей зоны)
| Результат | Где |
|---|---|
| Миграция 0002 (0001 не менялась, её байты закреплены тестом) | `db/migrations/0002_tenants_and_run_config.sql` |
| `PgTenantConfigRepository` (строгое чтение, fail-closed при повреждении) | `repositories/tenant_configs.py` |
| `PgRunStore` (claim `FOR UPDATE SKIP LOCKED`, fencing, `max_attempts=1`) | `repositories/run_store.py` |
| `MinimalRunExecutor` на портах `RunStore`/`TenantComposer` | `execution/executor.py` |
| Необязательное `profile` в `POST /v1/tickets` (ADR §5) | `schemas.py`, `routers/tickets.py`, `repositories/{tickets,_inputs,protocols,fakes}.py` |
| Статический SQL-guard (не RLS) | `tests/repositories/test_sql_tenant_guard.py` |

## Схема 0002
`tenants(tenant_id, active_config_version, created_at)`; `tenant_configs(tenant_id, version, config jsonb, config_hash, created_at)`; `runs.execution_profile`, `runs.config_version`. Статус и `default_profile` живут только внутри версионной конфигурации (единый источник; отклонение от наброска §10 плана, разрешённое «свободой исполнителя»). Отключение tenant = публикация новой активной версии.
Принуждается БД: FK на `tenants` из `api_credentials/tickets/runs/tenant_configs` (все `RESTRICT`, каскадов нет, проверено по `pg_constraint`); `tenant_configs` неизменяема и неудаляема (триггер); документ принадлежит своему ключу (CHECK tenant/version); активный указатель — только на собственную версию tenant и никогда назад/в NULL; pin run → `(tenant_id, config_version)` составным FK (чужая версия невозможна), pin write-once, `execution_profile` неизменяем, pin только у claimed run, `running → accepted` запрещён. Backfill `tenants` из данных 0001 проверен на заполненной БД; повторный запуск — no-op.

## Решения, о которых Клоду 1 нужно знать
1. **`create_ticket` идемпотентно регистрирует tenant** (`INSERT … ON CONFLICT DO NOTHING`) в той же транзакции: иначе FK ломает каждый репозиторный путь для tenant без строки в `tenants`. Строка ничего не разрешает (без конфигурации — `tenant_config_missing`); для аутентифицированного запроса это no-op (credential уже ссылается на `tenants`). Это можно заменить явным provisioning в Phase 10.
2. **Активация конфигурации не идёт назад** (`publish(..., activate=True)` при активной версии выше → `ConfigVersionConflict`, транзакция откатывается). Откат = публикация новой версии. Дублируется триггером.
3. **Повреждённая строка → `TenantConfigCorrupt`** (подкласс `StorageFailure`, фиксированный текст), а не `None`: `None` скрыл бы порчу. Исполнитель мапит исключение композиции в `composition_error`; HTTP отвечает общим 500. Просьба к композеру Клода 1: не глотать это исключение и не подменять его значением по умолчанию.
4. **Публикация проверяет round-trip jsonb** (jsonb нормализует числа, напр. `1e22`): документ, который не читается с тем же хэшем, отклоняется при публикации, а не при исполнении.
5. `request_hash` без `profile` побитно равен прежнему (тест с независимо посчитанным хэшем и вставленной «старой» строкой); с `profile` — ключ входит в канонический JSON. Валидация профиля идёт ДО вставки, в том числе для реплеев (ADR §5).
6. 422 для malformed/unknown/disabled/чужого профиля и отключённого tenant неразличимы (`type=value_error`, путь `body.profile`, без эха значения). Пробелы вокруг `profile` нормализуются как у остальных полей.
7. `lease_until` записывается, но не проверяется на истечение (reclaim нет, D6): иначе просроченный результат только терялся бы.

## Изменения существующих тестов (не ослабление)
Расширение набора миграций и FK потребовало: `test_migrations_pg` (`[1]`→`[1, 2]`, версия 2), `test_static_boundaries` (число `execute` в `tickets.py` 4→5 из-за регистрации tenant; правило «нет глобального tenant-состояния» не тронуто), и регистрацию tenant перед прямыми SQL-вставками в `test_schema_pg`, `test_tickets_pg` (3 места + lock-timeout), `test_alpha_beta_integration_pg.issue`, `security_pg` (2 места); `TRUNCATE` в `tests/db/conftest.py` дополнен новыми таблицами. Ни одна проверка не удалена и не смягчена; для некорректного slug регистрация намеренно пропускается, чтобы CHECK по-прежнему был тем, что отказывает.
Новый каталог `tests/c2_support/` (общие двойники: `FakeComposer`, `CountingClient`, `make_config`) лежит вне перечисленных каталогов зоны, но используется только моими тестами.

## Результаты (PG 17.10, локальный временный экземпляр, unix-socket, scram; baseline той же версии: 1557 passed, 12 xfailed)
Полный `pytest tests` с `HERMES_REQUIRE_PG=1`: **1730 passed, 12 xfailed, 0 failed, 0 skipped** (xfail — каркас HX-1 Клода 1). Новых тестов: 173. Мутационная проверка: удаление `lease_owner` из fence → 11 падений; удаление `SKIP LOCKED` + guard статуса → падение теста конкурентного claim (после усиления: исключения воркеров раньше глотались).
Критерии: T9 (PG) — `test_c2_executor_pg`; T8 (HTTP, `profile`/кросс-tenant) — `test_c2_profile_pg`, `test_tickets_profile_http`; T3-PG вариант — 60 run × 3 tenant × 6 исполнителей × 3 повтора + 60 run × 12 claimers. Полный T3 (≥50 run, 20 повторов, потоки+стенд) принадлежит Клоду 1.
Запуск: `HERMES_TEST_DATABASE_URL=<DSN сервера с правом CREATE DATABASE> HERMES_REQUIRE_PG=1 pytest tests`.

## Что НЕ является гарантией
Изоляция tenant — **application-level**. БД принуждает только перечисленное выше; запрос без tenant-предиката в будущем коде БД не остановит (один DB-пользователь, RLS нет, D5). SQL-guard лексический: ловит забытый предикат, не доказывает его корректность. Владелец таблиц может отключить триггеры (тесты это используют для имитации порчи); `TRUNCATE` триггеры обходит. `config_hash` обнаруживает порчу при чтении, но не защищает от писателя, переписавшего и документ, и хэш. Процессной, сетевой и credential-изоляции в пакете нет.

## Ограничения
Зависший `running` не возвращается в работу (L-2); справедливость claim между tenant не обеспечена (L-3); `claim_next` глобален по tenant (L-4, единственная allowlist-запись в guard, помимо credential-запросов). Исполнитель — один процесс, одна попытка; планировщика нет.

## До G2 осталось
Подключить реальный `TenantComposer` (Клод 1, E2P03-04) вместо `FakeComposer`; реальные `CapabilityFactory`/сторы (Клод 3); вертикальный сценарий A/B/C на PG; способ планирования `execute_next` (вне Durable Orchestration); проверка, что композер пробрасывает `TenantConfigCorrupt`/`CompositionRejected` как описано в п. 3.
