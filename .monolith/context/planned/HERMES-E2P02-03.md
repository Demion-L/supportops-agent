---
type: context
id: planned-hermes-e2p02-03
authority: proposal
---

# HERMES-E2P02-03 — Configurable Capability Registry

**Phase:** E2-Phase 02 — Modular Execution Core ([roadmap](../maps/roadmap-epoch-2-hermes.md))
**Status:** DONE — интегрировано в main (merge `0e8f279`, проверено `da81715`); контракты заморожены (tag `hermes-core-contracts-v1`)
**Owner session:** Клод 1
**Plan:** `docs/hermes/phase02/PHASE-02-PLAN.md` (§3 контракты, §4 граф, §6 HX-1)

Planning document only: no Missions, not in `active.md`. Scope is a proposal until the owner activates it.

## Purpose
Единая точка сборки неизменяемого `ResolvedProfile` из capability и `AgentProfile`.

## Acceptance Criteria (proposed)
- [x] Fail-closed проверки сборки покрыты тестами
- [x] Нет модульных глобалей реестра
- [x] Права только из `AgentProfile.allowed_tools`

## Dependencies
02

## Invariants (all stories)
Authorization Gate, trusted identity, trace metadata-only, HTTP/persistence contracts and the Evaluation Framework are preserved; no guarantee is weakened for universality.
