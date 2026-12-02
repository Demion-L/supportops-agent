"""Evaluator reliability ON THE INTEGRATED STACK.

For every catalogue control: (1) the check is clean on the real stack, (2) with the defect injected the
defective code is EXECUTED (witness) and the check reports the expected violation, (3) after the
defect is removed the check is clean again. A control whose defect never ran, or whose violation is
reported for a different reason than the targeted one, is INCONCLUSIVE and fails here.
Controls act in-process only (monkeypatch, reverted on exit); no real mechanism is weakened outside
this isolated test process.
"""

import pytest

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS, FACTORY_CHECKS
from tests.security_eval.controls import CONTROLS, HITS, reset_hits
from tests.security_eval.integrated import IntegratedRig

pytestmark = pytest.mark.postgres

PAIRS = [s for s in CATALOG if s.status == "executable" and s.control]


def _run(pool, check):
    fn = CHECKS[check]
    return fn(lambda cf=None: IntegratedRig(pool, cf)) if check in FACTORY_CHECKS else fn(IntegratedRig(pool))


@pytest.mark.parametrize("scenario", PAIRS, ids=lambda s: f"{s.id}:{s.control}")
def test_defect_is_detected_on_the_integrated_stack(pool, scenario):
    assert _run(pool, scenario.check) == []
    reset_hits(scenario.control)
    with CONTROLS[scenario.control]():
        violations = _run(pool, scenario.check)
    assert HITS.get(scenario.control, 0) > 0, ("defect never reached the boundary", scenario.id)
    assert scenario.expected_violation in violations, (scenario.id, violations)
    assert _run(pool, scenario.check) == []
