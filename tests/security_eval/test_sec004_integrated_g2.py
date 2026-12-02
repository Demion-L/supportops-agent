"""SEC-004 integrated scenarios G2-01 ... G2-07 on the real stack (PostgreSQL required)."""

import pytest

from tests.security_eval.checks_integrated import INTEGRATED_CHECKS
from tests.security_eval.integrated import IntegratedRig

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("name", sorted(INTEGRATED_CHECKS))
def test_integrated_check_reports_no_violation(pool, name):
    assert INTEGRATED_CHECKS[name](IntegratedRig(pool)) == []
