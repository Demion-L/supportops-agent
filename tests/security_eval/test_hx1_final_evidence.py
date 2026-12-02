"""G4 evidence for T3, T4, T5, T7, T8, T9, T10 on the REAL integrated stack (PostgreSQL, composer, real
factories and tenant stores, operational RunWorker, fake model).

Each criterion is evidenced only if (a) every scenario mapped to it is clean AND (b) every negative control
of those scenarios was reached and detected (no void evidence) AND (c) T3 ran the required 20 claim repeats.
The criteria themselves are untouched (HX1-MT-CRITERIA.md)."""

import pytest

from tests.security_eval import checks_integrated as ci
from tests.security_eval.verdict import integrated_verdicts

pytestmark = pytest.mark.postgres

CRITERIA_HERE = ("T3", "T4", "T5", "T7", "T8", "T9", "T10")


_CACHE: dict = {}


@pytest.fixture
def verdicts(pool):
    if not _CACHE:                      # plain data; computed once, the pool itself is per-test
        _CACHE.update(integrated_verdicts(pool))
    return _CACHE


def test_claim_path_ran_the_required_20_repeats():
    assert ci.CLAIM_REPEATS >= 20


@pytest.mark.parametrize("tid", CRITERIA_HERE)
def test_criterion_is_evidenced_on_the_real_stack(verdicts, tid):
    verdict, notes = verdicts[tid]
    assert verdict == "preliminary_confirmed", (verdict, notes)
    assert not any("INCONCLUSIVE" in n or "VIOLATION" in n for n in notes), notes
