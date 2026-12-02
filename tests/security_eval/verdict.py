"""HX-1-MT verdicts for the criteria owned by Claude 3 (T4, T5, T7, T8, T10; T3/T9 domain halves).

Verdict vocabulary follows HX1-MT-CRITERIA: ``confirmed`` / ``refuted`` / ``not_confirmed``.
* refuted        — any executable scenario of the criterion reports a violation;
* not_confirmed  — no violation, but (a) a scenario of the criterion still needs the integrated stack
                   (``needs_g2``) or (b) a negative control was NOT detected (the evidence is void);
* confirmed      — every executable scenario is clean AND detects its injected defect, and nothing
                   for the criterion is waiting on G2.
Nothing here claims absolute safety; the limits of the verdict are in HX1-MT-CRITERIA (real model,
RLS, untrusted capabilities, durable execution, quotas, scale > 3 synthetic tenants).
"""

from __future__ import annotations

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS, FACTORY_CHECKS
from tests.security_eval.controls import CONTROLS
from tests.security_eval.rig import LocalRig

OWNED = ("T3", "T4", "T5", "T7", "T8", "T9", "T10")
ALL_REPORTED = ("T1", "T2", "T3", "T4", "T5", "T7", "T8", "T9", "T10")


def _run(check: str):
    fn = CHECKS[check]
    return fn(lambda cf=None: LocalRig(cf)) if check in FACTORY_CHECKS else fn(LocalRig())


def verdicts() -> dict[str, tuple[str, list[str]]]:
    results: dict[str, tuple[str, list[str]]] = {}
    for tid in OWNED:
        entries = [s for s in CATALOG if tid in s.criteria]
        notes: list[str] = []
        refuted = void = False
        for s in (e for e in entries if e.status == "executable"):
            violations = _run(s.check)
            if violations:
                refuted = True
                notes.append(f"{s.id}: VIOLATION {violations}")
                continue
            with CONTROLS[s.control]():
                detected = s.expected_violation in _run(s.check)
            if not detected:
                void = True
                notes.append(f"{s.id}: negative control {s.control} NOT detected")
            else:
                notes.append(f"{s.id}: clean, control detected")
        if tid == "T4":  # second half of T4: no mutable module-level business state (static)
            from tests.test_no_global_business_state import _files, scan_global_writes, scan_source

            offenders = [str(f.name) for f in _files() if scan_source(f.read_text()) or scan_global_writes(f.read_text())]
            if offenders:
                refuted = True
                notes.append(f"static guard: mutable module-level state in {offenders}")
            else:
                notes.append("static guard: 0 mutable module-level business structures")
        waiting = [s.id for s in entries if s.status == "integration"]
        if waiting:
            notes.append(f"waiting for G2: {waiting}")
        verdict = "refuted" if refuted else "not_confirmed" if (void or waiting or not entries) else "confirmed"
        results[tid] = (verdict, notes)
    return results


# ==============================================================================================
# Integrated (real-stack) preliminary verdicts
# ==============================================================================================
# Vocabulary: preliminary_confirmed / preliminary_refuted / not_confirmed. NEVER a final HX-1-MT
# verdict: that is tests/tenancy/final_validation.py (G4).
LIMITATIONS = {
    "T1": "composition level + PG config repository; fake model; three synthetic tenants; criterion owner: Claude 1",
    "T2": "profiles of tenant C only; selection, not Combined Capability Profile (D1/P6); owner: Claude 1",
    "T3": "SEC-004 cut: 51 runs x SEC004_CLAIM_REPEATS (20) rounds, 6 RunWorker loops in ONE process; thread stand and PG claim variant: tests/tenancy, tests/integration (E2P03-08)",
    "T4": "in-memory stores (D4), application-level isolation (D5); no RLS; 3 synthetic tenants",
    "T5": "allow-list gate + approval gate; real approval flow does not exist yet (approvals never granted)",
    "T7": "synthetic colliding identifiers for 3 tenants / 2 capabilities; exact-match comparison (fuzzing is a candidate)",
    "T8": "HTTP boundary covered; TOCTOU on ownership change and untrusted network paths are out of scope",
    "T9": "closed codes of the MINIMAL executor (D6), driven through the operational RunWorker (G3); composition_error merges corruption and factory failure (D26/D33)",
    "T10": "values AND keys confined by the core filter (D39); in legacy key mode an identifier-shaped letters-only key is not confined (proposal P7); untrusted capabilities not claimed (G8)",
}
CLAIM_REPEATS_REQUIRED_FOR_T3 = 20


def integrated_verdicts(pool) -> dict[str, tuple[str, list[str]]]:
    from tests.security_eval import checks_integrated as ci
    from tests.security_eval.controls import HITS, reset_hits
    from tests.security_eval.controls_integrated import INTEGRATED_CONTROLS
    from tests.security_eval.integrated import IntegratedRig

    def run_integrated(check: str):
        fn = ci.INTEGRATED_CHECKS.get(check) or CHECKS[check]
        if check in FACTORY_CHECKS:
            return fn(lambda cf=None: IntegratedRig(pool, cf))
        return fn(IntegratedRig(pool))

    results: dict[str, tuple[str, list[str]]] = {}
    for tid in ALL_REPORTED:
        entries = [s for s in CATALOG if tid in s.criteria and s.status in ("executable", "integration")]
        notes: list[str] = []
        refuted = void = False
        for s in entries:
            violations = run_integrated(s.check)
            if violations:
                refuted = True
                notes.append(f"{s.id}: VIOLATION {violations}")
                continue
            pairs = [(s.control, s.expected_violation), *s.more_controls]
            for control, expected in pairs:
                reset_hits(control)
                if s.status == "executable":  # local-style controls act on construction: build the rig under them
                    with CONTROLS[control]():
                        found = run_integrated(s.check)
                else:
                    rig = IntegratedRig(pool)
                    with INTEGRATED_CONTROLS[control]():
                        found = ci.INTEGRATED_CHECKS[s.check](rig)
                reached = HITS.get(control, 0) > 0
                if not (reached and expected in found):
                    void = True
                    notes.append(f"{s.id}: control {control} INCONCLUSIVE (reached={reached}, detected={expected in found})")
                else:
                    notes.append(f"{s.id}: clean on real stack; control {control} reached+detected")
        if tid == "T4":
            from tests.test_no_global_business_state import _files, scan_global_writes, scan_source

            offenders = [f.name for f in _files() if scan_source(f.read_text()) or scan_global_writes(f.read_text())]
            if offenders:
                refuted = True
                notes.append(f"static guard: mutable module-level state in {offenders}")
            else:
                notes.append("static guard: 0 mutable module-level business structures")
        partial = tid == "T3" and ci.CLAIM_REPEATS < CLAIM_REPEATS_REQUIRED_FOR_T3
        if partial:
            notes.append(f"claim-path repeats = {ci.CLAIM_REPEATS} < {CLAIM_REPEATS_REQUIRED_FOR_T3} required by the criterion")
        notes.append(f"limits: {LIMITATIONS[tid]}")
        if refuted:
            verdict = "preliminary_refuted"
        elif void or partial or not entries:
            verdict = "not_confirmed"
        else:
            verdict = "preliminary_confirmed"
        results[tid] = (verdict, notes)
    return results
