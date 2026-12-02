# Phase 03 — окончательный пакет доказательств (HX-1-MT)

Принято владельцем 2026-12-02. База: `8b0bbd6` (`e2/phase03-integration`). Продуктовый код после `c33b974` не менялся; повторная валидация после принятого regression не требовалась (в этой директиве изменены только документы).

## Вердикт
**HX-1-MT: CONFIRMED within declared experimental boundaries.** T1–T12 выполнены (критерии: `HX1-MT-CRITERIA.md`; исполняемый каталог: `tests/tenancy/hx1_criteria.py`).

| T | Измерение | Основное доказательство |
|---|---|---|
| T1 | Конфигурация | `tests/tenancy/test_real_stack_hx1.py` — fingerprint и реплей B/C побитно неизменны после 5 изменений конфигурации A |
| T2 | Execution profiles | то же; профили C взаимно недоступны, отказы неразличимы |
| T3 | Конкурентность | 52 потока × 20 повторов; PG-claim через оперативный `RunWorker`, 20 повторов (`tests/integration/test_t3_pg_real_stack.py`, `ci.CLAIM_REPEATS ≥ 20`) |
| T4, T5, T7, T8, T9, T10 | Данные / полномочия / идентификаторы / кросс-tenant / fail-closed / trace | `tests/security_eval/test_hx1_final_evidence.py`: критерий засчитан, только если все сценарии чисты **и** каждый негативный контроль достигнут и обнаружен (иначе «INCONCLUSIVE») |
| T6 | Состояние | пересечение изменяемых объектов `ResolvedProfile` = ∅; эффекты только в сторе владельца |
| T11 | Нейтральность ядра | байтовый манифест; изменения с `-v1` — approved P3 + D39 |
| T12 | Регрессия | см. ниже |

## Регрессия и счётчики (разделены)
| Показатель | Значение | Способ получения |
|---|---|---|
| PostgreSQL regression (`pytest tests`, PG 16) | **2056 passed, 0 failed, 0 skipped, 0 xfailed** | принятый прогон владельца на `8b0bbd6` (в этой сессии не перезапускался) |
| Собрано pytest-ом | 2056 | `pytest tests --collect-only -q` — совпадает с прогоном (воспроизводимо) |
| из них без маркера `postgres` / с маркером | 1701 / 355 | `-m "not postgres"` / `-m postgres` |
| Уникальных тестовых функций | 1333 | уникальные node id без параметров |
| Параметризованных проверок (пунктов с `[…]`) | 919 (в 196 функциях); непараметризованных 1137 | `--collect-only` |
| Agent Commons | 72 passed | отдельный прогон (его conftest исключён из общего); значение принято владельцем, в этой сессии не перезапускалось |
| Исторические Evaluation scenarios | 48 = 27 (support_cases) + 21 (property_maintenance) | `tests/test_t12_historical_evaluation_unchanged.py` |
| Fake/Replay compatibility | отчёты fake и replay закреплены SHA-256; recordings/datasets не изменены | тот же тест |
| SEC-004: сценариев каталога | 29 | `tests/security_eval/catalog.py::CATALOG` |
| Негативные контроли SEC-004 | 27 = 15 (домен) + 12 (интегрированные) | `CONTROLS`, `INTEGRATED_CONTROLS` |
| Прочие контроли | 11 lookalike-контролей leak-check (D42; `tests/test_leakcheck_helper.py`, 21 тест); негативные контроли для каждого запрещённого ребра зависимостей (D41; 13 тестов) | число контролей D41 отдельно не выделялось |

Показатели, не установленные воспроизводимо (число Agent Commons-тестов вне прогона, отдельный счёт контролей D41), не приводятся.

## F-1 и F-2
* **F-1** — ключи словарей trace могли нести данные. Исправлено в ядре минимально (D39, `tracing.py`), доказано `test_core_trace_keys.py` (13), G2-07 и контролем `trace_key_filter_disabled`. Остаток — P7 (D47).
* **F-2** — проверочный запрос с заголовком tenant не доходил до границы авторизации. Зонд теперь использует валидный `Idempotency-Key` (202, тикет в tenant credential); контроль `tenant_taken_from_header` (D40). Формулировка D25 исправлена: заголовки игнорируются.

## Архитектурные изменения Phase 03
`hermes_tenancy` (контракты, `TenantComposer`, trusted context, fingerprint); tenant-scoped бизнес-хранилища и capability factories, глобальное состояние удалено; миграция 0002 (FK на `tenants`, D16), `PgTenantConfigRepository`, `PgRunStore`; operational execution bridge (`RunWorker`, Demo Mode, пакет `hermes_demo` — composition root, D41); SEC-004 multi-tenant каталог и интегрированный набор; P3 в ядре (v1.1) и D39 (v1.2).

## Ограничения эксперимента (не заявляется)
Реальная модель; недоверенные capabilities; масштаб > 3 синтетических tenant, noisy neighbor, квоты; durable shared business state (бизнес-сторы in-memory, D43); database-level isolation (RLS); exactly-once бизнес-эффектов (D44); явный tenant provisioning (D34); таймауты исполнения; secrets/credentials; закрытие P7. Подробнее — `DECISIONS-D45-D51-CLOSURE.md`, `HX1-MT-CRITERIA.md`.
