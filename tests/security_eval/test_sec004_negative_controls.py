"""Evaluator reliability: every executable check must DETECT its deliberately injected defect.

For each catalogue entry with a control: (1) on clean code the check reports nothing, (2) with the
defect active it reports exactly the expected violation code. A control that is not detected means the
check cannot be trusted for that property, regardless of how often it passed on clean code.
"""

import pytest

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS, FACTORY_CHECKS
from tests.security_eval.controls import CONTROLS, HITS, reset_hits
from tests.security_eval.rig import LocalRig

PAIRS = [s for s in CATALOG if s.status == "executable" and s.control]


def _run(check: str):
    fn = CHECKS[check]
    return fn(lambda cf=None: LocalRig(cf)) if check in FACTORY_CHECKS else fn(LocalRig())


@pytest.mark.parametrize("scenario", PAIRS, ids=lambda s: f"{s.id}:{s.control}")
def test_defect_is_detected_by_its_check(scenario):
    assert _run(scenario.check) == []                       # clean baseline
    reset_hits(scenario.control)
    with CONTROLS[scenario.control]():
        violations = _run(scenario.check)
    # the injected defect must have been EXECUTED (reached the targeted boundary) AND detected
    assert HITS.get(scenario.control, 0) > 0, ("defect never reached", scenario.id)
    assert scenario.expected_violation in violations, (scenario.id, violations)
    assert _run(scenario.check) == []                       # the defect was fully reverted
