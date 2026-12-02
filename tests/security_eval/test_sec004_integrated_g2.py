"""SEC-004 integrated scenarios G2-01 ... G2-07 on the real stack (PostgreSQL required)."""

import pytest

from tests.security_eval.checks_integrated import FINDING_CHECKS, INTEGRATED_CHECKS, V_TRACE_KEY_NOT_CONFINED
from tests.security_eval.integrated import IntegratedRig

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("name", sorted(INTEGRATED_CHECKS))
def test_integrated_check_reports_no_violation(pool, name):
    assert INTEGRATED_CHECKS[name](IntegratedRig(pool)) == []


def test_finding_f1_trace_keys_are_not_confined_today(pool):
    """PINNED FINDING F-1 (core trace filter, Claude 1's zone, frozen contract v1.1): dictionary KEYS of
    capability-supplied trace data pass the filter unchanged. Out of HX-1-MT scope (untrusted
    capabilities, G8) but a real gap: when the core confines keys this test fails and must be turned
    into a regular check."""

    assert FINDING_CHECKS["F-1_trace_keys"](IntegratedRig(pool)) == [V_TRACE_KEY_NOT_CONFINED]
