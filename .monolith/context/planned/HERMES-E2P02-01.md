---
type: context
id: planned-hermes-e2p02-01
authority: proposal
---

# HERMES-E2P02-01 — Domain Coupling Analysis

**Phase:** E2-Phase 02 — Modular Execution Core ([roadmap](../maps/roadmap-epoch-2-hermes.md))
**Status:** COMPLETED — интегрировано в main (Phase 02 closure); см. `docs/hermes/phase02/PHASE-02-VALIDATION.md`
**Owner session:** Клод 1
**Plan:** `docs/hermes/phase02/PHASE-02-PLAN.md` (§3 контракты, §4 граф, §6 HX-1)

Planning document only: no Missions, not in `active.md`. Scope is a proposal until the owner activates it.

## Purpose
Зафиксировать, какие части ядра зависят от SupportOps, проверяемо.

## Acceptance Criteria (proposed)
- [ ] Карта зависимостей в `docs/hermes/phase02/PHASE-02-PLAN.md` §2
- [ ] `tests/test_core_coupling_baseline.py` (ratchet) проходит

## Dependencies
—

## Invariants (all stories)
Authorization Gate, trusted identity, trace metadata-only, HTTP/persistence contracts and the Evaluation Framework are preserved; no guarantee is weakened for universality.
