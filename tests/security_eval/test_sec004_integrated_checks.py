"""SEC-004 behavioural checks on the REAL integrated stack (PostgreSQL, composer, factories).

The same 13 checks as the local suite (`test_sec004_suites.py`), unchanged in criteria. A pass means:
no violation observed on this build by these checks; not a proof (see the negative controls and the
documented limitations).
"""

import pytest

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS, FACTORY_CHECKS
from tests.security_eval.integrated import IntegratedRig

pytestmark = pytest.mark.postgres

CHECK_NAMES = sorted({s.check for s in CATALOG if s.status == "executable" and s.check})


@pytest.mark.parametrize("check", CHECK_NAMES)
def test_check_reports_no_violation_on_the_integrated_stack(pool, check):
    fn = CHECKS[check]
    violations = fn(lambda cf=None: IntegratedRig(pool, cf)) if check in FACTORY_CHECKS else fn(IntegratedRig(pool))
    assert violations == [], violations
