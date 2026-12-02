---
type: context
id: planned-hermes-e2p03-01
authority: proposal
---

# HERMES-E2P03-01 — Baseline & Tenancy Contracts

**Phase:** E2-Phase 03 — Multi-Tenant Orchestration ([roadmap](../maps/roadmap-epoch-2-hermes.md))
**Status:** COMPLETED (G0; Phase 03 closed 2026-12-02, D45)
**Owner session:** Клод 1
**Start:** G0 (этот коммит)
**Plan:** `docs/hermes/phase03/PHASE-03-PLAN.md`; контракты `docs/hermes/phase03/ADR-001-tenancy-contracts.md`; критерии `docs/hermes/phase03/HX1-MT-CRITERIA.md`

Planning document only: no Missions, not in `active.md` as a story. Scope approved by the owner (D1–D12).

## Purpose / Expected result
Контракты `hermes_tenancy`, ADR-001, P3 в ядре (v1.1), критерии T1–T12, WP Клодов 2/3, общая baseline

## Acceptance Criteria
См. `PHASE-03-PLAN.md` §5 и пакеты `WP-CLAUDE-2-service.md` / `WP-CLAUDE-3-domain.md`; измеримые критерии — `HX1-MT-CRITERIA.md` (T1–T12).

## Dependencies
—

## Invariants (all stories)
Authorization Gate, trusted identity, trace metadata-only, HTTP/persistence contracts (обратная совместимость) и Evaluation Framework сохраняются; тесты не ослабляются; ядро остаётся tenant-нейтральным; push Phase 03 запрещён.
