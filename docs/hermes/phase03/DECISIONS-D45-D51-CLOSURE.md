# Решения D45–D51 — Owner Acceptance и закрытие Phase 03

Регистрация по директиве «Phase 03 — Owner Acceptance & Final Publication» (2026-12-02). Исходный HEAD интеграционной ветки: `8b0bbd6`.

| ID | Решение | Следствия |
|---|---|---|
| **D45** | **HX-1-MT Acceptance.** Вердикт: **CONFIRMED within declared experimental boundaries**; T1–T12 выполнены. | Гарантии **не** распространяются на: непроверенные модели (все измерения — на детерминированных fake LLM), недоверенные capabilities (G8), production-масштаб (3 синтетических tenant), durable shared business state (D43), database-level tenant isolation (RLS нет; изоляция на уровне приложения). |
| **D46** | **Core Contract v1.2.** D39 принят как утверждённое минимальное исправление ядра. Тег `hermes-core-contracts-v1.2` на принятом состоянии `8b0bbd6`. | Изменения относительно v1/v1.1 — `CORE-CONTRACT-v1.2.md`. Существующие теги не перемещаются. Выпуск не связан с P7. |
| **D47** | **Strict Trace Key Contracts (P7)** — принято как архитектурное предложение; реализация и исследование — только по отдельному согласованию. | Остаточное ограничение: в legacy-режиме ключ trace, состоящий из `[a-z_]{1,48}` и не объявленный в словаре, **проходит** (может нести данные, замаскированные под идентификатор). Закрывается только объявлением `_keys` capability (strict-режим, механизм в ядре уже есть, но не обязателен). **До коммерческого использования trace, способного содержать чувствительные данные, остаточный риск должен быть устранён.** |
| **D48** | **Governance Closure.** Разрешено обновление governance-документов, Roadmap, `active.md`, статусов Stories. | MONOLITH framework и `state.json` не затронуты; Mission Records не создавались. Штатный `monolith finalize` неприменим: Stories E2P03 существуют как planning-документы без Story/Mission в MONOLITH (`active.md`: «No active story»). Фактическое состояние зафиксировано в документах без обхода механизма. |
| **D49** | **Commercial Readiness Requirements** — обязательные условия коммерческой эксплуатации. | Сопоставление с Roadmap — ниже. Новых фаз не создано, реализация не начата. |
| **D50** | **Main Integration and Publication** разрешены. | `--no-ff` merge `e2/phase03-integration` → `main`, обычный push. |
| **D51** | **Worktree Cleanup** разрешён при выполнении условий. | Результат — в итоговом отчёте. `api004-m01` не затронут. |

## D49 — условия коммерческой эксплуатации и Roadmap

Новых фаз не требуется: каждое условие уже имеет место в Roadmap Epoch II.

| Условие D49 | Где в Roadmap | Источник / примечание |
|---|---|---|
| Durable Business State | Phase 07 (Durable Execution State, Side-Effect Control) | D43: in-memory сторы — осознанное ограничение эксперимента. Обязательно для capability с состоянием |
| Explicit Tenant Provisioning | Phase 10 (Tenant Provisioning) | D34: авто-регистрация tenant — только эксперимент; до Phase 10 запрет внешних пользователей |
| Database Isolation Assessment | Phase 10 (Operational Security), предшествует пилоту | Решение D5: RLS не реализован; оценка PG RLS / schema / DB-per-tenant — отдельное решение |
| Execution Timeouts | Phase 07 (Cancellation & Timeouts) | Wall-clock таймаутов исполнения в Phase 03 нет |
| Recovery and Reconciliation | Phase 07 (Partial Failure Recovery) + Phase 10 (Backup & Recovery) | Recovery зависших claim — на уровне claim/attempt; бизнес-эффекты exactly-once не заявляются (D44) |
| Strict Trace Security | Сквозное; предусловие любого trace с чувствительными данными (P7, D47) | Не фаза; требует отдельного согласования |
| Credential Isolation | Предусловие Phase 05 (D17); полный Secrets Management — Phase 10 | `credential_refs` непрозрачны и не разрешаются |
| Live Evaluation | Phase 08 (EVAL-002; D20) | WP2 не утверждён; платные вызовы не выполнялись |

## Сохраняемые направления (без расширения scope)

Secure Tool Execution (D13–D15, D17), Evaluation Harness Evolution (D18), Dataset Engineering (D19), Independent Evaluation, Trace Security (D39, D47), Durable Business State (D43, D49). Новых Stories и фаз не регистрируется.
