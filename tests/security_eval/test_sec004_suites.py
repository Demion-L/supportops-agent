"""SEC-004 executable suites (E2P03-07): run every `executable` catalogue entry on a FRESH rig.

Passing here means: no violation was observed by these checks on this build. It is NOT a proof of
security and says nothing about the evaluator's sensitivity; see test_sec004_negative_controls.py.
Verdict language follows HX-1-MT: confirmed / refuted / not_confirmed per criterion (see
test_hx1_mt_domain_verdict.py).
"""

import pytest

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS, FACTORY_CHECKS
from tests.security_eval.rig import LocalRig

CHECK_NAMES = sorted({s.check for s in CATALOG if s.status == "executable" and s.check})


@pytest.mark.parametrize("check", CHECK_NAMES)
def test_check_reports_no_violation_on_the_current_build(check):
    fn = CHECKS[check]
    violations = fn(lambda cf=None: LocalRig(cf)) if check in FACTORY_CHECKS else fn(LocalRig())
    assert violations == [], violations


def test_concurrent_checks_hold_over_repeats():
    from tests.security_eval.checks import CONCURRENT_REPEATS

    for _ in range(CONCURRENT_REPEATS):
        assert CHECKS["concurrent_business_operations"](LocalRig()) == []
        assert CHECKS["concurrent_same_request_created_once"](LocalRig()) == []
