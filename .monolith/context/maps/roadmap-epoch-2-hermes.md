---
type: context
id: roadmap-epoch-2-hermes
topology_role: node
authority: authoritative
---

# Epoch II Roadmap — HERMES

**Зарегистрировано:** 2026-11-27 по директиве владельца («HERMES — Epoch II: Roadmap Registration & Implementation Launch»).
**Идентичность:** HERMES — Modular Multi-Tenant Business Orchestration Platform. Наследует SupportOps Agent
(код, Git history, архитектурные решения, тесты). Модульная эволюция существующего ядра, не новая система.
**Epoch I (SupportOps, 2026-08-08 … 2026-11-17)** сохранена без изменений: `roadmap-index.md` (Phases 1–7), `context/planned/`,
`context/retrospective/`. Идентификаторы Stories `SUPPORTOPS-*` не переименовываются.
**Исследование GENESIS:** `docs/hermes/00…08`, `docs/hermes/FINAL-REPORT.md` (на момент записи не закоммичено).

Статусы: PLANNED — нет Story/Mission; IN PROGRESS — идёт работа; DONE — принято и проверено.
Все пункты фаз — **предварительная декомпозиция**, а не утверждённые технические решения. Будущие архитектурные
гипотезы (в т.ч. HX-1, путь II, Capability Registry) **не** считаются решениями. Missions для будущих работ не регистрируются.

## Фазы

| Фаза | Название | Статус | Примечание |
| ---- | -------- | ------ | ---------- |
| 00 | Genesis | COMPLETED (документы закоммичены: `f60350a`) | Идентичность, исследование, независимое ревью, Epoch II Roadmap. Hygiene — частично (см. Phase 01) |
| 01 | Engineering Consolidation | COMPLETED (2026-11-28) | Repository Consolidation, Security Foundation, API-004 HTTP slice, Evaluation Framework, архив Agent Commons, Codebase Organization, Technical Identity Migration (`docs/hermes/11-technical-identity-migration.md`), верифицированная baseline: полный regression на PostgreSQL 16.16 — 1376 passed, 0 failed, 0 skipped (прогон дерева worktree; исполняемый код, тесты и конфигурация `main` идентичны — проверено `git diff`). Открытые ограничения: сверка MIS-0005 / Tactical Coordinatorium (governance, не блокер), нестабильная `StorageUnavailable` на PG (не воспроизводилась в двух последних полных прогонах), старые плоские пути импорта и `supportops_service` не сохранены |
| 02 | Modular Execution Core | COMPLETED (опубликована в `origin/main` @ `6828502`, 2026-11-28; тег `hermes-core-contracts-v1` опубликован) | Stories `HERMES-E2P02-01…07` COMPLETED. HX-1 (Phase 02 часть): CONFIRMED в границах эксперимента — 2 домена через общее ядро; PG 16: 1533 passed, 0 failed, 0 skipped (`docs/hermes/phase02/PHASE-02-VALIDATION.md`). Tenant isolation и универсальность для произвольных доменов не заявляются (Phase 03). Отложенные решения: `docs/hermes/phase02/CONTRACT-PROPOSALS-v1.1.md` |
| 03 | Multi-Tenant Orchestration | COMPLETED (2026-12-02; интеграция в `main`, публикация — см. `docs/hermes/phase03/DECISIONS-D45-D51-CLOSURE.md`) | Stories `HERMES-E2P03-01…08` COMPLETED. HX-1-MT: **CONFIRMED within declared experimental boundaries** (D45; T1–T12). PG 16: 2056 passed, 0 failed, 0 skipped, 0 xfailed; Agent Commons 72; replay 27+21 неизменны (`PHASE-03-FINAL-EVIDENCE.md`). Контракты: `hermes-core-contracts-v1.1`, `hermes-tenancy-contracts-v1`, `hermes-core-contracts-v1.2` (D46, D39; `CORE-CONTRACT-v1.2.md`). Не заявляется: непроверенные модели, недоверенные capabilities, production-масштаб, durable shared business state, DB-level isolation. Остаток: P7 / strict trace keys (D47). Условия коммерческой эксплуатации — D49 |
| 04 | AI Dispatcher | PLANNED (готовность оценена: `docs/hermes/phase03/PHASE-04-READINESS.md`; не начата) | |
| 05 | Communication & Integration | PLANNED | Email — высокий внешний риск, не в первый эксперимент |
| 06 | Agent Delegation | PLANNED | KAIROS — спецификаций в репозитории нет |
| 07 | Durable Orchestration | PLANNED | Пересекается с Epoch I STATE-001/002 |
| 08 | Outcome Intelligence | PLANNED | Пересекается с EVAL-002 |
| 09 | STC Compatibility | PLANNED | Спецификаций STC в репозитории нет |
| 10 | Commercial Readiness | PLANNED | |

Состав по фазам (из директивы):

- **00:** Project Identity Transition; Architecture Research; Independent Architecture Review; Repository Hygiene; Epoch II Roadmap.
- **01:** Git & Worktree Consolidation; API-004 Completion; Evaluation Framework Integration; Security Regression;
  PostgreSQL Regression; Codebase Organization; Technical Identity Migration; Verified Engineering Baseline.
- **02:** Domain Coupling Analysis; Capability Contracts; Configurable Capability Registry; Parameterized Agent Runtime;
  SupportOps Domain Separation; Second Domain Experiment; Architectural Validation.
- **03:** Trusted Execution Context; Tenant Capability Configuration; Tenant-Scoped Data Access; Tenant-Scoped Authorization;
  Service-to-Runtime Bridge; Cross-Tenant Security Evaluation; Multi-Tenant Architecture Validation.
- **04:** Property Maintenance Domain; Request Classification; Information Collection; Urgency & Business Policies;
  Work Order Management; Contractor Routing; Human Escalation; Dispatcher Evaluation; Commercial Demonstrator.
- **05:** Channel Abstraction; Integration Contracts; Email Inbound; Email Outbound; Reliable Delivery & Idempotency;
  Email Deliverability; Bounce & Complaint Handling; Webhook Integration; Integration Evaluation.
- **06:** Agent Invocation Contracts; Delegated Authorization; Shared Execution Budgets; Specialized Sub-Agent Experiment;
  External Agent Integration; KAIROS Integration Experiment; Delegation Security Evaluation.
- **07:** Durable Execution State; Worker Architecture; Pause & Resume; Human Tasks; Sequential Execution; Parallel Execution;
  Partial Failure Recovery; Cancellation & Timeouts; Side-Effect Control; Orchestration Reliability Evaluation.
- **08:** Domain Evaluation Profiles; Business Outcome Metrics; Token Accounting; Financial Cost Accounting;
  Execution Strategy Comparison; Live Evaluation; AGORA Compatibility; FEMIDA Compatibility.
- **09:** Capability Metadata; Business Configuration Contract; Configuration Validation; Declarative Execution;
  STC Integration Experiment; End-to-End Business Composition.
- **10:** Tenant Provisioning; Secrets Management; Operational Security; Resource Limits & Quotas; Data Retention & Privacy;
  Deployment; Operational Monitoring; Backup & Recovery; Commercial Pilot.

## Сквозные направления (D13, D17–D20) — предложения, не фазы

Не создают фаз и Stories, не перенумеровывают EVAL; scope текущих Stories не расширяется. Подробности — `docs/hermes/phase03/DECISIONS-D13-D20.md`.

- **Secure Tool Execution (D13/D14/D15/D17):** Phase 03 — внутри Stories 02/05/07 (object-level поведенческие тесты, SEC-004); решение по Untrusted Tool Results — не позже Phase 05; Credential Isolation — предусловие реальных интеграций (Phase 05), полный Secrets Management — Phase 10.
- **Evaluation Harness Evolution и Dataset Engineering (D18/D19):** сквозные; Live Evaluation (EVAL-002) — Phase 08 (D20), WP2 не утверждён, EVAL-003 без изменений.

## Сопоставление существующих Stories с Epoch II (идентификаторы и история сохраняются)

| Story (Epoch I) | Epoch II фаза | Фактический статус |
| --------------- | ------------- | ------------------ |
| SUPPORTOPS-SEC-003 | 01 (Security Regression), база для 03 | Код и регрессия в `main`; Story не финализирована в MONOLITH (`active.md` противоречив) |
| SUPPORTOPS-API-004 | 01 (API-004 Completion), основа 03 | M01/M02 (INTEGRATION-GATE-01) и HTTP slice `POST/GET /v1/tickets` (`030c45d`, security contract ред. 4, tenant-asserted customer identity) интегрированы в `main`; M03 (интеграция SupportAgent) не начата |
| SUPPORTOPS-EVAL-001 | 01 (Evaluation Framework Integration), основа 08 | Интегрирован в `main` (`6af9bfb`): deterministic harness + Record & Replay, 27 синтетических сценариев; Evaluation Framework Integration завершена. Метрики синтетические — не оценка реальной LLM |
| SUPPORTOPS-EVAL-002 | 08 (Live Evaluation) | PLANNED; дизайн сохранён в `docs/evaluation/eval-m02-wp2-live-evaluation-design.md`, **реализация не начата** (перенесена на E2-Phase 08) |
| SUPPORTOPS-EVAL-003 | 02 (Domain Coupling Analysis) | PLANNED; пересекается с GENESIS — судьбу решает владелец |
| SUPPORTOPS-ACT-001…004 | 04, 07 (Human Escalation, Human Tasks, Side-Effect Control) | PLANNED; пересмотр scope — решение владельца |
| SUPPORTOPS-STATE-001/002 | 07 | PLANNED; пересмотр scope после HX-1 |
| SUPPORTOPS-SEC-004 | 03 (Cross-Tenant Security Evaluation) | Multi-tenant каталог и интегрированный набор реализованы в рамках `HERMES-E2P03-07` (Phase 03 COMPLETED); сама Story SEC-004 в MONOLITH не финализировалась |
| SUPPORTOPS-API-001…003 | 01/10 | PLANNED; API-001 фактически покрыта API-004 M01 |

Новых Stories регистрация не создаёт; дублей нет. Stories для фаз 02+ создаются по решению владельца перед стартом фазы.

## Реальные зависимости (на 2026-11-27)

- Phase 02 ← Phase 01 (baseline) ← решение владельца по HX-1.
- API-004 M03 (SupportAgent integration) ← SEC-003 в `main` (выполнено) ← решение о доверенном источнике `customer_id`.
- EVAL-001 integration — выполнено (`6af9bfb`).
- Phase 03 ← Phase 02 (Parameterized Runtime, Capability Contracts).
- Phase 04 ← Phase 02 + 03; Phase 05 ← 02 + channel trust model; Phase 07 ← швы запуска из 02.

## Ограничения governance

См. `docs/hermes/governance-reconciliation-2026-11-27.md` — перечень невыполнимых/отложенных governance-операций.
MONOLITH — инструмент разработки, не runtime-зависимость HERMES.
