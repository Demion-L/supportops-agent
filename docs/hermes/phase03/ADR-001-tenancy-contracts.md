# ADR-001 — Tenancy contracts v1 (E2P03-01, G0)

Статус: **ПРИНЯТ владельцем (D1–D12), заморожен на G0.** Код: `src/hermes_tenancy/`, ядро v1.1 (`hermes_core/registry.py`, `runtime.py`).
Идентификаторы версий: `hermes-core-contracts-v1` (неизменён, `52f3beb`, опубликован), `hermes-core-contracts-v1.1` (аддитивно: P3), `hermes-tenancy-contracts-v1` (новый пакет).

## 1. Границы ответственности
| Слой | Владеет | Не знает |
|---|---|---|
| `hermes_core` | исполнение, Gate, trace, `ResolvedProfile` | tenant (слова `tenant` в ядре запрещены статическим тестом) |
| `hermes_tenancy` | `TenantConfig`, выбор профиля, `tenant_id` как trusted-ключ, data scopes, контракты композиции/исполнителя | SQL, HTTP, доменную логику |
| `hermes_service` | аутентификация, PG (config repo, run store), `RunExecutor`, HTTP | внутренности capability |
| capabilities | инструменты, pre-steps, composer, словарь trace; реализуют `CapabilityFactory` структурно | tenancy-импорты запрещены (статический тест) |
Направление зависимостей: `service → tenancy → core`; `tenancy` не импортирует service/capabilities/domain/evaluation.

## 2. Цепочка доверия (Trusted Tenant Execution Context)
`API key → TenantContext → строка runs.tenant_id (неизменяема триггером) → TenantConfig (запрос по этому tenant) → Composition → TrustedContext{tenant_id + domain ids} → handlers на хранилище этого tenant → UPDATE … WHERE tenant AND run AND fence`.
* `tenant_id` — зарезервированный trusted-ключ; единственный строитель — `hermes_tenancy.trusted.build_trusted_context` (вызывается только `TenantComposer`). Capability не может передать/переопределить ключ (`ValueError`); модель, payload, аргументы — не источники.
* Defence in depth (E2P03-02): `new_runtime` отказывает `TenantMismatch` до любой мутации, если trusted tenant ≠ tenant композиции; tenant-scoped хранилища сверяют `trusted tenant_id` со своим (T8).

## 3. Контракты (см. `contracts.py`, `config.py`, `data.py`)
* **TenantConfig** — immutable dataclass; профили (ровно одна capability на профиль, D1), allowed_tools, метка модели, max_steps ≤ 50, `capability_settings` (только JSON-скаляры), `credential_refs` (непрозрачные, не разрешаются); строгие `to_dict/from_dict`, `config_hash` (sha256 канонического JSON). Версия неизменяема.
* **TenantConfigRepository** — `get_active / get_version / publish`; всё в границе одного tenant, неизвестное → `None`.
* **CapabilityFactory** — `build(settings, scope)` создаёт **новую** Capability на каждый вызов; `prepare(ticket)` — чистое преобразование тикета во вход домена.
* **TenantDataScope / Provider** — стор на (tenant, capability), один раз, потокобезопасный, process-lifetime, **не персистентный** (D4).
* **TenantComposer** — `compose / prepare_run / new_runtime`; **RunStore** (`claim_next / record_config_version / complete / fail`, fencing `(run_id, attempt, lease_owner)`); **RunExecutor.execute_next** с нормативной последовательностью без ложного успеха.
* Закрытый набор `runs.failure_code` для tenancy-слоя: `errors.EXECUTION_FAILURE_CODES`.

## 4. Жизненный цикл изменяемого состояния (L1–L5, нормативно)
L1 хранилища: на (tenant, capability), создаются провайдером ровно один раз, живут весь процесс. L2 `Capability/ResolvedProfile`: кэш по `(tenant_id, config_version, config_hash, profile)`; `build()` обязан создавать новые pre-steps/composer/классификаторы/обёртки каждый вызов; ссылаться разрешено только на неизменяемые данные и **собственное** хранилище; кэш-объект принадлежит одному tenant. L3 `AgentRuntime` — новый на каждый run, не кэшируется. L4 LLM-клиент внедряется вызывающим, без tenant-состояния. L5 активная конфигурация читается из репозитория **на каждый compose** — отключение tenant/профиля действует немедленно; кэш лишь мемо чистого построения. Проверка T6: нет изменяемого объекта, достижимого из композиций двух tenant.

## 5. Выбор профиля и API (D7)
* Необязательное поле `profile` (`[a-z][a-z0-9_]{0,31}`) в `POST /v1/tickets`; отсутствие/`null` = «не указан» → `default_profile`.
* Разрешение — только внутри конфигурации аутентифицированного tenant (`select_profile`). Неизвестный/отключённый/недоступный/malformed профиль, отключённый tenant — **один и тот же** отказ (HTTP 422, тело не повторяет значение) до вставки.
* Tenant **без** конфигурации и без `profile`: билет принимается как раньше (обратная совместимость), `runs.execution_profile = NULL`; исполнение завершится `failed(tenant_config_missing)`. С явным `profile` и без конфигурации — 422.
* Идемпотентность: `request_hash` для не указанного `profile` **побитно равен прежнему** (старые строки/реплеи совместимы); для указанного — хэш включает значение. Тот же ключ с другим запрошенным значением (в т.ч. указанный vs не указанный) → 409. Эффективное имя профиля фиксируется в `runs.execution_profile` при создании; реплей возвращает сохранённое. Реплей, у которого профиль позднее стал недоступен, отклоняется 422 (fail-closed; документированное следствие «валидация до вставки»).
* При claim профиль перепроверяется (`profile_unavailable`); версия конфигурации записывается в `runs.config_version` до запуска модели.

## 6. Trace namespace (P3, D2)
`ResolvedProfile.trace_vocabulary_by_capability` + `composer_capability_id`; значения trace шага проверяются **только** словарём владельца-capability (pre-step — по `resolved.capability_id`, degrade-final — по деградирующему шагу, composer-extra — по capability композера). Неизвестный владелец → пустой словарь (fail-closed). Плоский `trace_vocabulary` сохранён для читателей; профиль без карты (собранный вручную) ведёт себя как v1. Не меняется: числа/bool в trace, формат шагов, хранение trace. Ядро (только P3): ≈ +30/−5 строк в `registry.py`, `runtime.py` (полный дифф с тегом v1 по `hermes_core` — те же 2 файла, +53/−6, включая `reconfigure` из Phase 02); тесты `tests/hermes_core/test_core_trace_namespace.py`.

## 7. Что сознательно НЕ делается
Combined profile (P6), Human Approval, Durable Orchestration, секреты/credentials, RLS (D5: application-level изоляция — утверждённая модель эксперимента; статические SQL-проверки и тесты **не** эквивалент БД-принудительной изоляции; пересмотреть до коммерческого использования), persistence trace (D8), PG-бизнес-данные.

## 8. Известные ограничения
L-1 Property Maintenance читает `customer_id` как resident, `order_id` как unit (в API v1 нет общих атрибутов). L-2 зависший `running` не возвращается в работу (D6). L-3 справедливость claim между tenant не гарантируется. L-4 `claim_next` глобален по tenant (исполнитель — доверенный сервисный код, не tenant-запрос). L-5 регрессия на PG 18.6 локально (baseline PG 16.14).
