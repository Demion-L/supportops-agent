---
type: context
id: planned-hermes-e2p02-06
authority: proposal
---

# HERMES-E2P02-06 — Second Domain Experiment

**Phase:** E2-Phase 02 — Modular Execution Core ([roadmap](../maps/roadmap-epoch-2-hermes.md))
**Status:** COMPLETED — интегрировано в main (Phase 02 closure); см. `docs/hermes/phase02/PHASE-02-VALIDATION.md`
**Owner session:** Клод 3
**Plan:** `docs/hermes/phase02/PHASE-02-PLAN.md` (§3 контракты, §4 граф, §6 HX-1)

Planning document only: no Missions, not in `active.md`. Scope is a proposal until the owner activates it.

## Purpose
Второй домен (кандидат: Property Maintenance Request Triage) через общее ядро + evaluation.

## Acceptance Criteria (proposed)
- [x] K3, K5, K7 из плана измерены
- [x] Conformance G1–G8 проходит для второго домена
- [x] ≥15 сценариев, один runner

## Dependencies
02 (контракты), 03/04 (запуск на общем ядре)

## Invariants (all stories)
Authorization Gate, trusted identity, trace metadata-only, HTTP/persistence contracts and the Evaluation Framework are preserved; no guarantee is weakened for universality.
