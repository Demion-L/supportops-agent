# Оценка готовности к Phase 04 — AI Dispatcher

Только оценка. Phase 04 не начата, Stories не регистрируются (требуется отдельное решение владельца).

## Готово к использованию (существует и доказано в пределах HX-1-MT)
| Возможность | Где | Для Phase 04 |
|---|---|---|
| Модульное ядро и контракты v1.2 | `hermes_core` | Capability Contracts, Authorization Gate, trace metadata-only |
| Домен Property Maintenance (второй домен, 21 сценарий) | `hermes_capabilities/property_maintenance`, `evaluation/domains` | Основа Work Order Management, Request Classification, Urgency policies |
| Multi-tenant композиция и изоляция | `hermes_tenancy`, tenant-scoped сторы | Dispatcher как tenant-capability без глобального состояния |
| Execution bridge, PG run store, claim | `hermes_service`, `hermes_demo` | Асинхронный запуск runs, воркер |
| Evaluation Framework: fake / replay, SEC-004 harness | `evaluation`, `tests/security_eval` | Dispatcher Evaluation, регрессия по найденным дефектам (D18, D19) |
| Human escalation | частично (SupportOps) | Переиспользуемая логика; ACT-001…004 — пересмотр scope владельцем |

## Известные зависимости и риски
* **Durable Business State** — work orders и маршрутизация подрядчиков требуют долговечного состояния; текущие сторы in-memory (D43). Либо принять demonstrator на process-local состоянии (заявленное ограничение), либо сначала решать вопрос с Phase 07.
* **Contractor Routing / Human Escalation** — внешние уведомления требуют каналов (Phase 05) и Credential Isolation (D17); в Phase 04 допустим только внутренний/demo канал.
* **Untrusted Tool Results (D15)** — решение не позже Phase 05; в Phase 04 при внешнем тексте — учитывать.
* **Trace Security (P7)** — до trace с чувствительными данными (адреса, телефоны) нужен strict `_keys` (D47).
* **Explicit Tenant Provisioning / Execution Timeouts** — условия пилота (D34, D49), не блокируют внутренний demonstrator, блокируют внешних пользователей.
* **Live Evaluation** — Phase 08; Dispatcher Evaluation в Phase 04 — на fake/replay; платные вызовы нужны отдельным решением.
* Границы HX-1-MT (3 синтетических tenant, fake LLM) переносятся: на реальной модели поведение не проверено.

Вывод: архитектурный фундамент для Commercial Demonstrator достаточен; выбор между demonstrator на process-local состоянии и предварительным Durable Business State — решение владельца.
