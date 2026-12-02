---
type: context
id: planned-hermes-e2p03-03
authority: proposal
---

# HERMES-E2P03-03 — Tenant Capability Configuration

**Phase:** E2-Phase 03 — Multi-Tenant Orchestration ([roadmap](../maps/roadmap-epoch-2-hermes.md))
**Status:** COMPLETED (Phase 03 closed 2026-12-02; HX-1-MT CONFIRMED within declared boundaries, D45; evidence: docs/hermes/phase03/PHASE-03-FINAL-EVIDENCE.md)
**Owner session:** Клод 2 (repo, миграция 0002) + Клод 1 (модель, готова в G0)
**Start:** после G0
**Plan:** `docs/hermes/phase03/PHASE-03-PLAN.md`; контракты `docs/hermes/phase03/ADR-001-tenancy-contracts.md`; критерии `docs/hermes/phase03/HX1-MT-CRITERIA.md`

Planning document only: no Missions, not in `active.md` as a story. Scope approved by the owner (D1–D12).

## Purpose / Expected result
`tenants`/`tenant_configs`, `PgTenantConfigRepository`, FK и backfill, сиды A/B/C

## Acceptance Criteria
См. `PHASE-03-PLAN.md` §5 и пакеты `WP-CLAUDE-2-service.md` / `WP-CLAUDE-3-domain.md`; измеримые критерии — `HX1-MT-CRITERIA.md` (T1–T12).

## Dependencies
01

## Invariants (all stories)
Authorization Gate, trusted identity, trace metadata-only, HTTP/persistence contracts (обратная совместимость) и Evaluation Framework сохраняются; тесты не ослабляются; ядро остаётся tenant-нейтральным; push Phase 03 запрещён.
