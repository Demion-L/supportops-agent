"""Domain-side HX-1-MT verdicts on the current build (E2P03-05/07). Pinning them prevents a silent
regression of a confirmed criterion and an over-claim of one that still waits for G2."""

from tests.security_eval.verdict import verdicts

EXPECTED = {
    "T4": "confirmed",       # isolation of mutable business state (static guard in tests/test_no_global_business_state.py)
    "T5": "not_confirmed",   # domain half only (G2-02/G2-03 need the real stack: see the integrated verdict)
    "T7": "confirmed",
    "T3": "not_confirmed",   # domain half only; integrated 50x20 stand + PG claim after G2
    "T8": "not_confirmed",   # domain half confirmed; HTTP 404/422 + TenantMismatch at new_runtime wait for G2
    "T9": "not_confirmed",   # domain half confirmed; executor-level closed codes wait for G2
    "T10": "not_confirmed",  # PII/tenant-id half confirmed; integrated P3 evidence waits for G2
}


def test_domain_verdicts_match_the_evidence_and_never_over_claim():
    got = verdicts()
    assert {t: v for t, (v, _) in got.items()} == EXPECTED, got
