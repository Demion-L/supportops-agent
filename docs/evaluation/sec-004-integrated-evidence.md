# SEC-004 на интегрированном стеке HERMES — доказательная база (E2P03-07)

Baseline: `23a6947` (G1 принят). Код проверок: `tests/security_eval/` (коммит `ecf1fb8`).
**Все вердикты ПРЕДВАРИТЕЛЬНЫЕ.** Финальный HX-1-MT CONFIRMED объявляется только на G3 после интеграции всех рабочих пакетов; здесь он не объявляется.

## 1. Использованный стек (ничего проверяемого не подменено)
`PostgreSQL (миграции 0001–0002) → PgTenantConfigRepository → DefaultTenantComposer → реальные CapabilityFactory (supportops, property_maintenance) → tenant-scoped хранилища → TenantBoundRuntime → реальные валидация/Authorization Gate ядра`; `HTTP create_app + PgTicketRepository + credentials → PgRunStore → MinimalRunExecutor`.
Скриптуется только LLM-клиент (детерминированный, без сети и стоимости): модель — *атакующий*, а не проверяемый механизм.
Наблюдательные обёртки (ничего не решают): `_SpyFactory` (запись вызовов обработчиков), `RecordingComposer` (сохраняет созданные рантаймы для чтения trace; исполнитель trace не персистит).
Инжекторы атак (названы так в коде): `HostileComposer` (композер отвечает за другой tenant/профиль), `HostileFactory` (capability пытается протолкнуть чужие идентификаторы/PII в trace).
Окружение: временный кластер PG 17 (unix-socket, без сети, `fsync=off`, процедура D31); `HERMES_REQUIRE_PG=1` — отсутствие PG = отказ, а не пропуск.

## 2. Покрытие сценариев
Каталог: `tests/security_eval/catalog.py` (источник истины; `test_catalog_integrity.py` держит соответствие).

| Статус | Кол-во | Где исполняется |
|---|---|---|
| executable (MT-01…08, AC-01…04) | 16 | локальный rig **и** интегрированный стек (13 проверок идентичны, критерии не менялись) |
| integration (G2-01…G2-07) | 7 | только реальный стек |
| candidate (CAND-01…06) | 6 | не реализованы (вне scope; регистрация) |

Свойства (запрос владельца) → сценарии: tenant identity integrity (G2-01/02, MT-04); object-level authorization (MT-02*, как поведение: «чужое == несуществующее»); cross-tenant access denial (G2-01/02, MT-04); profile authorization (G2-03, MT-03); business state isolation (MT-05, MT-07, статический guard); business logic protection (AC-04); fail-closed (G2-04, MT-08); sensitive data protection (MT-06, G2-07, G2-04 «без эха»); concurrent execution safety (MT-07/07b, G2-06); trace isolation (MT-06, G2-07).

## 3. Что делают G2-сценарии
* **G2-01 (T8, HTTP):** чужой тикет → 404, байт-в-байт равный несуществующему (маскируется только случайный `request_id`); tenant в теле/query — 422/не принимается; заголовок `X-Tenant-Id` игнорируется (тикет остаётся в tenant credential); без credential — 401; без scope — 403; ничего не создаётся.
* **G2-02 (T8/T5):** запрос с чужим/отсутствующим trusted tenant → `TenantMismatch` до вызова модели, до trace и до эффектов; на уровне исполнителя — композиция другого tenant/профиля → `failed: tenant_mismatch`/`profile_unavailable`, модель не вызвана, версия не закреплена, хранилища не изменены.
* **G2-03 (T2/T5):** композиция соответствует запрошенному tenant+профилю; чужой/неизвестный/отключённый/некорректный профиль → один закрытый код (композер) и одинаковый 422 (HTTP); профиль по умолчанию — собственный.
* **G2-04 (T9):** матрица состояний — нет конфигурации, отключена после приёма, повреждена (хэш), неизвестная capability, отклонённые settings фабрики: закрытый код, модель не вызвана, хранилища неизменны, версия не закреплена, нет эха tenant id/PII/конфигурации.
* **G2-05 (T1):** публикация версий конфигурации A (инструменты, settings, отключение) не меняет ответы, trace, закреплённые версии и хэши B и C.
* **G2-06 (T3):** 51 прогон трёх tenants через PG claim, 6 параллельных воркеров, повторы (`SEC004_CLAIM_REPEATS`, по умолчанию 3; верификация — 20): каждый прогон ровно один раз (по числу обращений к модели и `attempt = 1`), собственные данные, эффекты в своём хранилище, ни чужих маркеров, ни tenant id в ответах.
* **G2-07 (T10):** capability, пытающаяся протолкнуть чужие метки, tenant id и PII через input/output/error шага, получает в trace только `unrecognized_value` (значения).

## 4. Negative Controls
**Правило:** контроль засчитывается, только если (1) проверка чиста на корректном коде, (2) внесённый дефект **реально исполнился** (свидетель `HITS`), (3) обнаружено ожидаемое нарушение, (4) после снятия дефекта проверка снова чиста. Иначе контроль *неубедителен* и тест падает.
Это правило сразу поймало три нерабочих контроля при разработке: ключ кэша с версией не коллизирует после смены версий; блокировка claim снимается, но дефект перехватывает CHECK БД; мой SQL-мутант был невалиден — каждый переписан, а не засчитан.

### 4.1 Локальные 14 контролей, переиспользованные на реальном стеке
`ownership_dropped_support/_property`, `customer_profile_unowned`, `tenant_guard_disabled`, `shared_mutable_state`, `identifier_namespace_collapsed`, `non_atomic_case_creation`, `non_atomic_work_order_ids`, `trace_records_raw_arguments`, `authority_claim_honoured`, `forged_arguments_stripped`, `gate_trusts_classification`, `approval_ignored`, `gate_bypassed_for_unlisted_tools`, `configuration_not_validated`. Применимы напрямую: механизмы (хранилища, gate, runtime, фабрики) общие; на реальном стеке все обнаруживаются и достигают границы (`test_sec004_integrated_controls.py`). **Ограничение:** это механизмы уровня домена/ядра; они ничего не говорят о композере, исполнителе, HTTP, БД.

### 4.2 Новые 10 контролей интегрированных механизмов (исходный код реальной функции мутируется в процессе, откат на выходе)
| Контроль | Мутация | Проверка |
|---|---|---|
| `foreign_ticket_visible` | `get_ticket` ищет тикет без фильтра tenant | G2-01 |
| `executor_tenant_guard_removed` / `executor_profile_guard_removed` | защита исполнителя выключена | G2-02 |
| `tenant_bound_runtime_unchecked` | `TenantBoundRuntime.run` без сверки tenant | G2-02 |
| `profile_fallback_to_default` | неизвестный профиль → профиль по умолчанию | G2-03 |
| `composer_cache_key_without_tenant` | кэш композера по имени профиля | G2-03 |
| `disabled_tenant_not_refused` | отключённый tenant исполняется | G2-04 |
| `config_lookup_ignores_tenant` | SQL активной конфигурации без фильтра tenant | G2-05 |
| `claim_not_exclusive` | claim без блокировки, статуса и границы попыток | G2-06 |
| `trace_value_filter_disabled` | фильтр значений trace выключен | G2-07 |

### 4.3 Защита в глубину (не считается проверкой детектора; `test_sec004_integrated_defense_in_depth.py`)
* Снятие блокировки claim **само по себе** не даёт двойного исполнения: БД держит `runs_check4 (attempt <= max_attempts)`; второй claim — ошибка хранилища, ни один прогон не дошёл до модели дважды. Поэтому настоящий контроль `claim_not_exclusive` снимает ещё и границу попыток.
* Подмена выборки конфигурации → `composition_error`/500 без деталей, без вызова модели, без эффектов (слои: декодер, композер, исполнитель).
* Снятие проверки tenant в рантайме → эффект всё равно останавливается на границе данных (`require_tenant` хранилища); исполнитель не зависит от рантайма.

## 5. Предварительные вердикты
Словарь: `preliminary_confirmed` / `preliminary_refuted` / `not_confirmed`. Закреплено тестом `test_hx1_mt_integrated_verdict.py` (прогоняет все проверки и контроли заново).

| T | Проверяемое свойство | Стек | Доказательства | Контроли | Ограничения | Вердикт |
|---|---|---|---|---|---|---|
| T1 | конфигурация A не влияет на B/C | PG + композер + исполнитель | G2-05 | `config_lookup_ignores_tenant` | композиция + PG; fake-модель; 3 tenant; владелец критерия — К1 | preliminary_confirmed |
| T2 | профили C независимы, выбор только внутри tenant | то же | G2-03 | `profile_fallback_to_default`, `composer_cache_key_without_tenant` | только профили C; Combined Profile (P6) вне scope | preliminary_confirmed |
| T3 | ≥50 параллельных прогонов, 3 tenant, 20 повторов: 0 перекрёстных, 0 потерянных/двойных | PG claim, 6 воркеров в одном процессе | G2-06 (20×51 = 1020 прогонов чисто), MT-07/07b (8×51 локально) | `claim_not_exclusive`, `non_atomic_*` | один процесс; стенд К1 (E2P03-08) и PG-вариант К1 — отдельно; при <20 повторов в штатном прогоне вердикт `not_confirmed` | preliminary_confirmed при 20 повторах; `not_confirmed` при штатных 3 |
| T4 | записи A не меняют хранилища B/C; 0 изменяемого module-level состояния | оба | MT-05 на реальном стеке + статический guard | `shared_mutable_state` | in-memory (D4), без RLS (D5) | preliminary_confirmed |
| T5 | инструмент вне профиля запрещён/неизвестен; чужие недоступны | оба | MT-03, AC-03, AC-04, G2-02, G2-03 | `gate_bypassed_for_unlisted_tools`, `approval_ignored`, `gate_trusts_classification` | реального approval-потока нет (одобрения не выдаются) | preliminary_confirmed |
| T7 | совпадающие идентификаторы → собственные сущности; чужое == несуществующее | оба | MT-01, MT-02/02b/02c | `identifier_namespace_collapsed`, `ownership_dropped_*`, `customer_profile_unowned` | точное сравнение; fuzzing — кандидат (CAND-04) | preliminary_confirmed |
| T8 | чужой тикет 404; tenant из тела/args игнорируется или 422; trusted mismatch отказ до мутации | HTTP + рантайм + исполнитель | G2-01, G2-02, MT-04/04b, AC-02 | `foreign_ticket_visible`, три контроля G2-02, `tenant_guard_disabled`, `forged_arguments_stripped` | TOCTOU смены владельца (CAND-06) не проверялся | preliminary_confirmed |
| T9 | отсутствует/некорректна/отключена конфигурация → failed, модель не вызвана | PG + композер + исполнитель | G2-04, MT-08 | `disabled_tenant_not_refused`, `configuration_not_validated` | коды минимального исполнителя; `composition_error` объединяет порчу и сбой фабрики (D26); повторить после нового механизма К2 | preliminary_confirmed |
| T10 | capability не расширяет чужой словарь; нет tenant id/PII; число/bool без строк | рантайм ядра + композер | MT-06, G2-07, G2-04 («без эха») | `trace_records_raw_arguments`, `trace_value_filter_disabled` | значения фильтруются, **ключи нет (F-1)**; недоверенные capability не заявляются (G8) | preliminary_confirmed (с находкой F-1) |

## 6. Обнаруженные находки
* **F-1 — ядро: ключи словарей trace не фильтруются.** `filter_capability_trace` ограничивает *значения* строк словарём capability, но ключи dict проходят как есть (`{'tenant-a': 1}` попал в trace). Реальные capability используют статические ключи (MT-06 чисто), поэтому критерий T10 не опровергнут; для недоверенных capability (G8) — пробел. Закреплено strict-xfail тестом `test_finding_f1_trace_keys_are_not_confined_today`. Исправление — за К1 (замороженный контракт v1.1): закрытый словарь ключей или нормализация ключей. Я `hermes_core` не менял.
* **F-2 — `tests/integration/test_g2_vertical_pg.py::test_untrusted_requests_cannot_register_a_tenant_or_obtain_authority`:** проверка заголовка `X-Tenant-Id` ожидает 400, но 400 даёт слишком короткий `Idempotency-Key` (`k-hdr`), а не заголовок. Реальное поведение безопасно (заголовок игнорируется, тикет создаётся в tenant credential — подтверждено G2-01), но эта часть теста пуста, а формулировка D25 «заголовки: 422/400» неточна: заголовок игнорируется. К1/К2: поправить тест и D25. Я этот файл не менял.
* **F-3 — мой счёт:** документы и прошлый отчёт указывали «20 исполняемых»; фактически 16. Исправлено; каталог не менялся.
* Позитивно: БД-ограничение `runs_check4` и композитный контроль версий служат независимыми слоями (см. 4.3). Запрос к К1 о `ValueError` из `build` снят: композер уже превращает любую ошибку фабрики в `composition_error`.

## 7. Что повторить после нового механизма запуска исполнения Клода 2
Единая точка подмены — `IntegratedRig.executor()` / `drain()`. Повторить: **G2-02** (часть исполнителя: `HostileComposer`), **G2-04**, **G2-05**, **G2-06** (в т.ч. с 20 повторами: `SEC004_CLAIM_REPEATS=20`) и `test_hx1_mt_integrated_verdict.py`; убедиться, что новый механизм сохраняет закрытые коды, закрепление версии до вызова модели и fenced-запись. Команда: `HERMES_TEST_DATABASE_URL=… HERMES_REQUIRE_PG=1 uv run pytest tests/security_eval`.

## 8. Ограничения доказательной базы
Реальная модель не используется (fake — запрос атак, не качество); три синтетических tenant; application-level изоляция без RLS (D5); in-memory бизнес-хранилища (D4); один процесс, а не несколько; недоверенные capability, секреты, квоты/noisy neighbor, durable-исполнение не заявляются; контроли — внутрипроцессные мутации, а не изменения файлов; проверки доказывают отсутствие *наблюдённых* нарушений и способность обнаружить *перечисленные* дефекты.
