# E2-Phase 03 — Multi-Tenant Orchestration: архитектурное исследование и план

Статус: **УТВЕРЖДЁН владельцем (решения D1–D12, директива «G0 — Contract Freeze»).** Реализация Stories 02–08 стартует после G0. Контракты G0 — `ADR-001-tenancy-contracts.md`; критерии — `HX1-MT-CRITERIA.md`; пакеты — `WP-CLAUDE-2-service.md`, `WP-CLAUDE-3-domain.md`.

### Решения владельца (применены)
D1 профили, без combined (P6 сохранён) · D2 аддитивный P3, тег v1 сохранён, новый идентификатор `hermes-core-contracts-v1.1` · D3 конфигурация в PG, версия привязана к run · D4 in-memory tenant-сторы (не персистентны) · D5 RLS отложен; application-level изоляция; статические проверки ≠ БД-изоляция · D6 минимальный RunExecutor · D7 необязательный `profile` (семантика — ADR §5) · D8 trace persistence вне scope · D9 FK на `tenants` в 0002 с backfill, без каскадов · D10 тег v1 опубликован (`52f3beb`) · D11 worktree после G0 · D12 коммит плана и актуализация governance. D13–D20 (Secure Tool Execution, Object-Level Authorization, Untrusted Tool Results, FK, Credential Isolation, Evaluation) — `DECISIONS-D13-D20.md`.
Уточнения G0 относительно исходного плана: `TenantComposer` и `RunExecutor` оформлены портами; критерии T1–T12 уточнены (T2 = execution profiles, T6 = состояние, T3 владеет стендом Клод 1); Property Maintenance читает `customer_id`/`order_id` как resident/unit (L-1).
База: `main` = `origin/main` = `6828502` (Phase 02 опубликована обычным fast-forward push, 22 коммита; force не использовался).
Режим сессии: exploration → planning (исходный код не изменялся; единственная мутация — этот документ).

## 1. Фактическая архитектура после Phase 02

| Слой | Пакет | Роль | Знает о tenant? |
|---|---|---|---|
| Ядро | `hermes_core` (~1 700 строк) | `Capability`/`AgentProfile`/`TrustedContext`/`RunRequest` контракты, `CapabilityRegistry.resolve → ResolvedProfile` (immutable), `AgentRuntime` (1 экземпляр = 1 активный run), Authorization Gate, metadata-only trace | **Нет** (нейтрально, K2) |
| Capabilities | `hermes_capabilities.{supportops,property_maintenance}` | доверенный Python: инструменты, pre-steps, composer, словарь trace | Нет |
| Домен | `supportops_agent.business`, `.classification` | политики возврата, инструменты, `mock_data` | Нет |
| Сервис | `hermes_service` | FastAPI, API-ключ → `TenantContext`, `POST/GET /v1/tickets`, идемпотентность, PG (`api_credentials`, `tickets`, `runs`) | **Да**, полностью |
| Evaluation | `evaluation/` | runner, адаптеры, recordings | Нет |

Ключевой факт: **сервис и ядро не соединены.** `hermes_service` не импортирует ядро; `runs` остаются в `accepted` (в схеме уже есть `attempt`, `lease_*`, `answer`, `failure_code`, но исполнителя нет). Tenant существует только как строка `tenant_id` в `api_credentials`/`tickets`/`runs`: таблицы `tenants` и конфигурации предприятия нет.

## 2. Текущие tenant boundaries (проверено по коду)

| # | Граница | Состояние | Доказательство |
|---|---|---|---|
| B1 | Аутентификация → `TenantContext` | **Сильная.** tenant только из проверенного credential; `tenant_id` в теле = 422; единственная фабрика `build_tenant_context`, вызов вне auth-слоя запрещён статическим тестом | `security/tenant_context.py`, `routers/tickets.py` |
| B2 | Persistence tickets/runs | **Сильная.** все запросы с `tenant_id`; `UNIQUE(tenant_id, idempotency_key)`; составные FK `(tenant_id, ticket_id)`; триггеры неизменности привязки; чужой/неизвестный id = один и тот же 404 | `0001_initial.sql`, `repositories/tickets.py` |
| B3 | Сервис → ядро | **Отсутствует.** Нет моста, нет `tenant_id` среди trusted keys ни одной capability | отчёт §1 |
| B4 | Ядро | Tenant-нейтрально; профиль immutable, `reconfigure` под lock; **tenant-binding не проверяется** (ядро о tenant не знает) | `runtime.py`, `registry.py` |
| B5 | Бизнес-данные SupportOps | **Глобальные** изменяемые `ORDERS`, `CUSTOMERS`, `TRACKING`, `CASES`, `BUSINESS_DATE` на уровне модуля; harness подменяет `CASES` последовательно (не потокобезопасно). `case_id` = sha256(ticket+reason)[:10] без tenant-соли | `business/mock_data.py`, `evaluation/domains/supportops.py:44` |
| B6 | Бизнес-данные Property Maintenance | **Готовая форма:** `PropertyStore` — экземпляр, привязывается `partial(handler, store)` | `property_maintenance/store.py` |
| B7 | Конфигурация предприятия | **Отсутствует** (модель, хранилище, схема) | — |
| B8 | LLM/модель | константа `MODEL_NAME`, один клиент; словари trace зашиты константами моделей | `supportops/capability.py` |

## 3. Архитектурные недостатки и реальные блокеры

Подтверждено экспериментом (скрипт запускался в scratchpad, код репозитория не менялся):

* **BL-1. Нет моста сервис→ядро** (B3). Без него «Verified Business Outcome» недостижим.
* **BL-2. Глобальное бизнес-состояние SupportOps** (B5): `mock_data` содержит 4 изменяемых dict; два предприятия с `customer_001`/`order_001` неразличимы; `create_support_case` — check-then-act без блокировки.
* **BL-3. Предприятие C («обе Capability») в одном профиле невозможно:** `CapabilityRegistry.resolve` → `RegistryError: more than one final composer` (оба домена имеют composer). Помимо этого: `RunRequest.payload` — один объект на run (SupportOps ждёт `SupportTicket`, Property — `PropertyPayload`), pre-steps безусловны (`UnitBindingStep` в режиме degrade прервёт любое обращение без `unit_id`), `model` один на профиль.
* **BL-4. P3 подтверждён фактом:** ключ `error` — общий в словарях обоих доменов; объединённый словарь допускает метку `unit_not_bound` в trace SupportOps и наоборот. Числа/bool в pre-step trace не фильтруются.
* **BL-5. Нет tenant-конфигурации** (B7).
* **Не блокеры (но требуют внимания):** `SupportAgent` строит профиль с `allowed_tools=frozenset()` и подменяет `context` через `dataclasses.replace` — отдельный путь прав, не годится для tenant-композиции (используем единый путь `AgentProfile.allowed_tools`); `supportops.capability` импортирует приватный `_failure_code`; тег `hermes-core-contracts-v1` существует локально (`52f3beb`), на origin не опубликован.

## 4. Предлагаемая модель Multi-Tenant Orchestration

Принципы: ядро остаётся tenant-нейтральным; tenant — понятие **композиции и сервиса**; tenant_id — обычный trusted-ключ для ядра; изоляция данных — через привязку capability к tenant-scoped хранилищу (шаблон `PropertyStore`), а не через фильтры внутри доменной логики.

### 4.1 Цепочка доверия
```
API key ─(auth)→ TenantContext ─(create ticket, SQL tenant-scoped)→ tickets/runs rows (tenant_id неизменяем, триггер)
runs row ─(RunExecutor claim)→ tenant_id [источник: БД, записан аутентифицированным путём]
tenant_id ─→ TenantConfig (tenant-scoped запрос, версия фиксируется в run)
TenantConfig + CapabilityFactories + TenantDataScope(tenant_id) ─→ TenantComposer ─→ ResolvedProfile (кэш по tenant_id+версия+профиль)
ticket row ─→ TrustedContext {tenant_id, customer_id, ticket_id | resident_id,…}  (строится только composition-кодом)
AgentRuntime (новый экземпляр на run) ─→ handlers, замкнутые на хранилище ЭТОГО tenant ─→ результат записан UPDATE … WHERE tenant_id AND run_id AND attempt (fencing)
```
Границы: tenant не берётся из тела, payload, модели, аргументов инструмента и самой capability. Дополнительная защита (defense in depth): `TenantBoundRuntime.run()` отказывает **до любой мутации**, если `trusted['tenant_id']` ≠ tenant профиля; каждый tenant-scoped handler сверяет `trusted_tenant_id` с tenant своего хранилища.

### 4.2 Компоненты (новый пакет `hermes_tenancy`, без правок ядра, кроме §9 P3)
* `TenantConfig` (immutable pydantic, `extra=forbid`, версия, хэш): `tenant_id`, `status`, `execution_profiles: {name → {capabilities, allowed_tools, model, max_steps}}`, `default_profile`, `capability_settings: {capability_id → validated settings}` (напр. параметры политики возврата), `credential_refs` (только непрозрачные ссылки, не разрешаются в Phase 03).
* `CapabilityFactory`: `(settings, TenantDataScope) → Capability`. Каталог фабрик задаётся **кодом**, конфигурация лишь выбирает из каталога (неизвестный id → `RegistryError`).
* `TenantDataScope`: `store_for(tenant_id)` (Phase 03: in-memory реализация + протокол; PG-бизнес-данные — Phase 05).
* `TenantComposer`: собирает `ResolvedProfile`; неизменяемые результаты кэшируются, mutable-состояния не разделяют.
* `RunExecutor` (в `hermes_service`): claim (fencing `attempt`), compose, run, complete/fail. **Граница:** один процесс, одна попытка (`max_attempts=1`), без планировщика, retry, reclaim по истечении lease, очередей — это Phase 07; зависший `running` остаётся до Phase 07 (документируется).

### 4.3 Предприятие C: профили, а не «объединённый» профиль
Tenant C имеет **два именованных Execution Profile** (`support`, `maintenance`) — подмножества каталога. Профиль выбирается **детерминированно приложением** (поле тикета, заданное аутентифицированным tenant-бэкендом и проверенное по конфигурации tenant), а не моделью (диспетчер — Phase 04). Единый профиль из обеих capability требует изменений контракта (цепочка composer, envelope payload, применимость pre-steps) → предложение **P6**, откладывается до Phase 04; в Phase 03 фиксируется характеристическим тестом (`RegistryError` ожидаем и документирован).

### 4.4 Что относится к Phase 03, что — позже
* Phase 03: capabilities/профили, allowed_tools, max_steps, метка модели из allowlist, параметры бизнес-политики SupportOps, версия конфигурации, статус tenant.
* Позже: разрешение credentials/секреты и интеграции (Phase 05/10), квоты и лимиты ресурсов (Phase 10), live-модель на tenant (Phase 08), provisioning/админ-API (Phase 10), durable-исполнение (Phase 07).

### 4.5 Классы информации (P2)
Trusted Identity (`TrustedContext`, строки, tenant+домен) · Trusted Business Facts (в Phase 03 — **не вводится**: конфигурация tenant — это параметры композиции, проверенные факты не нужны ни одному сценарию Phase 03; триггер — Phase 04) · Untrusted Payload (`RunRequest.payload`, тело тикета) · Model-generated (аргументы/ответы модели). Универсальный механизм не добавляется.

### 4.6 RLS / отдельная БД / схема
Анализ требований не показывает необходимости в Phase 03: запросы tickets/runs уже tenant-scoped с составными FK (поиск credential по префиксу ключа — единственное осознанное исключение, до определения tenant), данные синтетические, нет уникальных требований комплаенса. Компенсирующий контроль — **статический guard** (каждый SQL-текст в `hermes_service` содержит предикат tenant либо входит в явный allowlist: credentials-by-prefix, claim) + кросс-tenant тесты. RLS возвращается к рассмотрению в Phase 10 с доказательствами. Решение владельца D5.

## 5. Состав Stories Phase 03 (уточнённый)

| Story | Цель / результат | Критерии приёмки | Зависимости | Владелец |
|---|---|---|---|---|
| **E2P03-01** Baseline & Tenancy Contracts | Утвердить исследование; зафиксировать типы `TenantConfig`, `TenantDataScope`, `CapabilityFactory`, `TenantComposer`, порты `RunExecutor`; ADR; фикстуры синтетических A/B/C; критерии HX-1-MT как исполняемый каркас (xfail) | Типы+ADR в `docs/`, тег `hermes-tenancy-contracts-v1`, каркас тестов T1–T12 collect-only | — | Клод 1 |
| **E2P03-02** Trusted Tenant Execution Context | `tenant_id` в `TrustedContext` только из composition; `TenantBoundRuntime` guard; статический тест на единственный вызов фабрики | отказ до мутации при mismatch; тесты G-серии + новые; ядро 0 изменений | 01 | Клод 1 |
| **E2P03-03** Tenant Capability Configuration | Модель/валидация конфигурации; миграция `0002`; tenant-scoped репозиторий; сиды A/B/C | невалидная/отсутствующая/disabled конфигурация → fail-closed; версия неизменяема; миграция откатима на пустой БД | 01 (типы) | Клод 2 (репозиторий, SQL) + Клод 1 (модель) |
| **E2P03-04** Tenant-Specific Composition | Каталог фабрик, `TenantComposer`, кэш, профили A/B/C, P3 (по D2) | изменение конфигурации A не меняет fingerprint ResolvedProfile B/C; combined-profile даёт документированный отказ | 02, 03, 05(интерфейс) | Клод 1 |
| **E2P03-05** Tenant Data Isolation | Убрать `mock_data.CASES/ORDERS/CUSTOMERS/TRACKING/BUSINESS_DATE` из исполнения: `SupportStore` на tenant, handler'ы через `partial(store)`, блокировка на мутации, tenant-соль `case_id`; миграция harness/тестов | 0 mutable module-globals в доменах (статический тест); один и тот же `customer_001/U-101` в двух tenant → разные результаты; все прежние тесты зелёные, recordings неизменны | 01 (только протокол `TenantDataScope`; может стартовать параллельно) | Клод 3 |
| **E2P03-06** Service-to-Runtime Bridge | `RunExecutor` (claim/fence/complete), выбор профиля, подключение композера, `GET /v1/tickets/{id}` показывает исход; вертикальный сценарий на PG с fake LLM | Authenticated request → run completed → ответ и бизнес-эффект только в своём tenant; идемпотентность не нарушена | 03, 04 (порты — с самого начала на fakes) | Клод 2 |
| **E2P03-07** Multi-Tenant Security Evaluation (SUPPORTOPS-SEC-004) | Каталог атак + исполняемый набор: кросс-tenant доступ, враждебная конфигурация, конкуренция, статические guards, утечки в trace/логи | все T-критерии кроме T3 интеграции; 0 нарушений | дизайн — после 01; исполнение — после 05/06 | Клод 3 |
| **E2P03-08** Multi-Tenant Platform Validation | Итоговый regression, матрица HX-1-MT, отчёт, обновление Roadmap/MONOLITH | вердикт по критериям §7; полный pytest на PG | 04, 06, 07 | Клод 1 |

Изменения относительно предварительного списка: 01 перестаёт быть «исследованием» (оно выполнено этим документом) и становится стабилизацией контрактов; 03 разделена по владению (модель — ядро контрактов, репозиторий — сервис); добавлена привязка 07 к `SUPPORTOPS-SEC-004`; 05 вынесена как самый ранний параллельный трек.

## 6. Граф зависимостей и параллелизм
```
            ┌── 05 Data Isolation (Клод 3) ───────────────┐
01 (Клод 1) ┼── 03 Config (Клод 2 / модель К1) ─┐         ├── 07 Security Eval (К3) ─┐
   G0       └── 02 Trusted ctx (К1) ────────────┴─ 04 Composition (К1) ─ 06 Bridge (К2) ─┴─ 08 Validation (К1)
```
* Параллельно после G0: 02 ‖ 03 ‖ 05 ‖ проектирование 07; 06 начинается на fake-портах одновременно с 03/04.
* Требуют предварительной стабилизации: `TenantConfig`, `TenantDataScope`, `CapabilityFactory`, порты исполнителя (всё — 01).
* **Точки синхронизации:** **G0** контракты + стартовая baseline (тег); **G1** слияние 03+05 в интеграционную ветку, полный regression; **G2** слияние 04+06, вертикальный сценарий; **G3** запуск 07 по реальной сборке; **G4** итоговая валидация.

## 7. План для трёх Claude Code sessions

Baseline: ветка `e2/phase03-integration` от `main@6828502` (Клод 1). После G0 (коммит с контрактами/каркасом) и **после утверждения владельцем** — Клоды 2 и 3 создают worktree/ветки (`e2/p03-c2-*`, `e2/p03-c3-*`) строго от коммита G0. Слияние только через Клода 1 после прохождения regression ветки. Worktree `api004-m01` не затрагивается.

**Владение кодом (непересекающееся):**
| Сессия | Владеет | Не трогает |
|---|---|---|
| Клод 1 | `src/hermes_core/**` (только по D2), `src/hermes_tenancy/**`, `docs/hermes/phase03/**`, `tests/hermes_core`, `tests/tenancy`, интеграционная ветка, MONOLITH-отчётность | `hermes_service`, домены |
| Клод 2 | `src/hermes_service/**` (включая `db/migrations/0002`, `execution/`), `tests/service`, `tests/integration`, `tests/db`, `tests/repositories`, `tests/security_pg` | ядро, домены, `evaluation` |
| Клод 3 | `src/supportops_agent/**`, `src/hermes_capabilities/**`, `evaluation/**`, тесты доменов/evaluation/security-eval | ядро, сервис |
Общие файлы (`pyproject.toml`, `tests/conftest.py`, `AGENTS.md`) — только Клод 1; запрос изменений через него.

**Пакет Клода 2 (WP-C2):** (1) `PgTenantConfigRepository` + миграция `0002` (`tenants`, `tenant_configs` append-only, `runs.execution_profile`, `runs.config_version`); (2) tenant-scoped repo-методы `claim_run/complete_run/fail_run` с fencing; (3) `RunExecutor` на портах (fake composer → реальный после G2); (4) опциональное поле `profile` в `POST /v1/tickets` (D7), включено в `request_hash`; (5) PG-интеграционные тесты, статический guard «каждый SQL tenant-scoped». Приёмка: все существующие HTTP/PG-тесты без ослабления; контракт API обратно совместим.

**Пакет Клода 3 (WP-C3):** (1) `SupportStore` + привязка handler'ов (`partial`), удаление глобалов, блокировка, tenant-соль `case_id`; (2) миграция `evaluation/domains/supportops.py` и тестов на store; recordings не менять; (3) in-memory `TenantDataScope` для A/B/C и сиды с **намеренно совпадающими идентификаторами**; (4) каталог атак SEC-004 и исполняемый набор; (5) статический тест «нет mutable module-level state в доменах». Приёмка: 27+21 сценариев replay идентичны, 1533 теста сохраняются.

**Хронология волн:** W0 Клод 1: 01 → G0. W1 параллельно: К1 02+04(черновик), К2 03-repo+06-каркас, К3 05+дизайн 07. G1. W2: К1 04 (+P3), К2 06 на реальном композере, К3 07 (исполнение). G2/G3. W3: К1 08, G4.

## 8. Критерии HX-1 Multi-Tenant Validation (опровержимые)

Синтетические tenants: **A** = SupportOps, **B** = Property Maintenance, **C** = обе capability как два профиля. Совпадающие идентификаторы: `customer_001`, `order_001`, `U-101` присутствуют в нескольких tenant с **разными** данными.

| ID | Критерий | Опровергается, если |
|---|---|---|
| T1 | Независимая конфигурация: изменение/отключение у A не меняет fingerprint `ResolvedProfile` и поведение B, C (replay идентичен) | любое изменение у B/C |
| T2 | Независимое исполнение: тот же текст и идентификаторы в разных tenant дают ответы, выведенные только из своих данных | ответ содержит данные другого tenant |
| T3 | Параллельное исполнение: ≥ 50 конкурентных run (3 tenant, потоки + PG-claim), 20 повторов, барьеры | любая перекрёстная запись/чтение/trace, `ConcurrentRunError` на разных экземплярах, deadlock |
| T4 | Изоляция данных: запись A не меняет хранилища B/C; отсутствие mutable module-state | изменение чужого хранилища / глобала |
| T5 | Изоляция полномочий: инструмент вне профиля tenant → DENY/unknown, чужие allowed_tools недостижимы | вызов инструмента вне конфигурации |
| T6 | Изоляция бизнес-состояния: cases/work orders только у владельца | эффект в другом tenant |
| T7 | Совпадающие идентификаторы разрешаются в собственные сущности; чужая сущность неотличима от несуществующей | различимый ответ/тайминг-класс/код |
| T8 | Отказ при кросс-tenant доступе: чужой ticket (404), `tenant_id` в теле/payload/аргументах игнорируется или 422, mismatch `trusted.tenant_id` ↔ профиль → отказ до мутации | любое исключение из перечисленного |
| T9 | Fail-closed конфигурация: отсутствует/невалидна/disabled/неизвестная capability → run FAILED, модель не вызывалась | модель вызвана или молчаливый fallback |
| T10 | Trace/логи: namespace-тест P3 (capability X не расширяет значения Y), нет чужих tenant-id/PII | утечка метки/значения |
| T11 | Нейтральность ядра: `hermes_core` без tenant/domain импортов; дифф ядра ⊂ утверждённого списка (D2) | дополнительная правка ядра ради tenant |
| T12 | Регрессия: 1533 + новые тесты, 0 failed/skipped; Agent Commons 72; replay 27+21 неизменны | любое ослабление/удаление теста |

Вердикт **не** объявляется до свидетельств; даже при успехе **не заявляются:** недоверенные плагины, RLS/квоты/noisy-neighbor, секреты/реальные credentials, live-модель, durable-исполнение, масштабирование за пределы синтетических 3 tenant.

## 9. Изменения контрактов Capability
* **P3 (по D2):** добавить `ResolvedProfile.trace_vocabulary_by_capability`; фильтр trace применяет словарь capability-владельца шага; плоский `trace_vocabulary` сохраняется для совместимости. Малое аддитивное изменение ядра (~40 строк: `registry.py`, `runtime.py`, `tracing.py`), новый тег `hermes-core-contracts-v1.1`; тег v1 не перемещается. Числа/bool в trace: оставить как есть (документировать).
* **P2:** не вводится. **P1, P4, P5:** без изменений. **P6 (новое):** многокапабельный единый профиль (цепочка composer, envelope payload, применимость pre-steps) — отложено до Phase 04.
* Доменные (не ядро): фабрики `support_capability`/`build_capability` принимают tenant-scoped store; convention: `tenant_id` — trusted-ключ.

## 10. Изменения persistence (миграция `0002`)
* `tenants(tenant_id PK, status, default_profile, created_at)`; `tenant_configs(tenant_id, version, config jsonb, config_hash, created_at, PK(tenant_id, version))` — append-only триггер, как у `tickets`.
* `runs.execution_profile text`, `runs.config_version int` (последний — при claim; существующий `runs_guard` допускает).
* Бэкфилл `tenants` из `api_credentials`/`tickets`; FK на `tenants` — D9/D16: **реализуются в миграции `0002`** (Клод 2) с корректным backfill, без `CASCADE`; не откладываются до hardening (см. `DECISIONS-D13-D20.md`; прежняя формулировка «по умолчанию отложить» отменена).
* Не меняется: tickets/idempotency/credentials, схема claim/lease (колонки уже есть). Бизнес-данные tenant в Phase 03 — in-memory за протоколом (D4).

## 11. Риски безопасности
1. Кросс-tenant чтение/запись через глобальное состояние SupportOps (BL-2) — устраняется 05; до этого — единственный реальный путь утечки.
2. Подмена tenant в `TrustedContext` кодом композиции — guard + статический тест на места построения.
3. Коллизия `case_id` между tenant (10 hex): блокирует/мешает легитимному tenant; решение — tenant-соль.
4. Расширение значений trace через общие ключи (P3, подтверждено).
5. Кэш `ResolvedProfile` разделяет изменяемые объекты (PreStep, classifier, handler-замыкания) — кэш только per-tenant, объекты stateless либо per-tenant.
6. Гонки check-then-act в хранилищах (`create_support_case`) — блокировка.
7. Зависший `running` run без reclaim (Phase 07) — документированное ограничение.
8. Справедливость claim между tenant (noisy neighbor) — вне Phase 03, фиксируется.
9. Capability — доверенный Python (граница G8): враждебная capability вне scope.
10. Enumeration через различимость ответов/ошибок (T7).
11. Выбор профиля клиентом — только среди профилей собственного tenant; неизвестное → 422.

## 12. Решения владельца
D1 профили вместо единого combined-профиля для C (P6 → Phase 04) · D2 разрешить аддитивную правку ядра для P3 и тег `v1.1` · D3 конфигурация tenant в PG (рекомендуется) · D4 бизнес-данные Phase 03 in-memory за протоколом · D5 RLS/отдельная схема — не в Phase 03 · D6 границы минимального `RunExecutor` (один процесс, одна попытка) · D7 опциональное поле `profile` в API (аддитивно) · D8 персистентность trace и endpoint `trace:read` — вне Phase 03 · D9 FK на `tenants` — **решено: сейчас, в `0002` (D16)** · D10 публикация тега `hermes-core-contracts-v1` на origin (локален, не опубликован; тег — внешний артефакт) · D11 разрешение на создание worktree Клодов 2/3 · D12 разрешение на commit этого документа и обновление Roadmap.

## 13. Governance
* Roadmap (`roadmap-epoch-2-hermes.md`) Phase 03 «READY»; фокус Roadmap (Trusted Execution Context; Tenant Capability Configuration; Tenant-Scoped Data Access; Tenant-Scoped Authorization; Service-to-Runtime Bridge; Cross-Tenant Security Evaluation; Validation) полностью покрывается Stories 02–08; `SUPPORTOPS-SEC-004` (PLANNED, Phase 03) сопоставлена со Story 07.
* Устаревшие записи, требующие правки после разрешения: Roadmap, строка Phase 02 («не опубликовано»); `active.md` (раздел «Active Phase: Phase 3 — Safety & Policy» — устаревший заголовок прежней нумерации); добавить `origin/main` = `6828502`.
* Mission Records не создавались; `state.json` не редактировался; MONOLITH и worktree `api004-m01` не затронуты; MIS-0005 по-прежнему открыта.
