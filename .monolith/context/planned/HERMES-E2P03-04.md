---
type: context
id: planned-hermes-e2p03-04
authority: proposal
---

# HERMES-E2P03-04 — Tenant-Specific Composition

**Phase:** E2-Phase 03 — Multi-Tenant Orchestration ([roadmap](../maps/roadmap-epoch-2-hermes.md))
**Status:** COMPLETED (Phase 03 closed 2026-12-02; HX-1-MT CONFIRMED within declared boundaries, D45; evidence: docs/hermes/phase03/PHASE-03-FINAL-EVIDENCE.md)
**Owner session:** Клод 1
**Start:** после G0; интеграция после 03, 05
**Plan:** `docs/hermes/phase03/PHASE-03-PLAN.md`; контракты `docs/hermes/phase03/ADR-001-tenancy-contracts.md`; критерии `docs/hermes/phase03/HX1-MT-CRITERIA.md`

Planning document only: no Missions, not in `active.md` as a story. Scope approved by the owner (D1–D12).

## Purpose / Expected result
`TenantComposer`, кэш по ключу (L2), профили A/B/C, T1/T2/T6

## Acceptance Criteria
См. `PHASE-03-PLAN.md` §5 и пакеты `WP-CLAUDE-2-service.md` / `WP-CLAUDE-3-domain.md`; измеримые критерии — `HX1-MT-CRITERIA.md` (T1–T12).

## Dependencies
01, 02, 03 (порт), 05 (фабрики)

## Invariants (all stories)
Authorization Gate, trusted identity, trace metadata-only, HTTP/persistence contracts (обратная совместимость) и Evaluation Framework сохраняются; тесты не ослабляются; ядро остаётся tenant-нейтральным; push Phase 03 запрещён.
