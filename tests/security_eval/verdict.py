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
        waiting = [s.id for s in entries if s.status == "needs_g2"]
        if waiting:
            notes.append(f"waiting for G2: {waiting}")
        verdict = "refuted" if refuted else "not_confirmed" if (void or waiting or not entries) else "confirmed"
        results[tid] = (verdict, notes)
    return results
