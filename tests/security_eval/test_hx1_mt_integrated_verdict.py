"""PRELIMINARY HX-1-MT verdicts on the integrated stack (baseline 23a6947).

Pinned so that (a) a regression of a confirmed criterion and (b) an over-claim are both caught.
This is NOT the final G3 verdict: only the integration of all work packages can produce it.
"""

import pytest

from tests.security_eval import checks_integrated as ci
from tests.security_eval.verdict import integrated_verdicts

pytestmark = pytest.mark.postgres


def test_preliminary_verdicts_match_the_evidence_and_never_over_claim(pool):
    got = integrated_verdicts(pool)
    expected = {t: "preliminary_confirmed" for t in got}
    if ci.CLAIM_REPEATS < 20:
        expected["T3"] = "not_confirmed"  # the criterion requires 20 repeats; routine runs use fewer
    assert {t: v for t, (v, _) in got.items()} == expected, got
    assert not any("INCONCLUSIVE" in n or "VIOLATION" in n for _, notes in got.values() for n in notes)
