"""Evaluator reliability for the INTEGRATED-only mechanisms (G2 scenarios).

Each control = one guard of the real composer / executor / repository / core altered in-process.
Required for a control to count: the clean check passes, the altered guard's witness fired (the
defect was reached), the expected violation is reported, and the clean check passes again afterwards.
"""

import pytest

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks_integrated import INTEGRATED_CHECKS
from tests.security_eval.controls import HITS, reset_hits
from tests.security_eval.controls_integrated import INTEGRATED_CONTROLS
from tests.security_eval.integrated import IntegratedRig

pytestmark = pytest.mark.postgres

# (control, targeted check, expected violation): derived from the catalogue, the single source of truth
PAIRS = [
    pair
    for sc in CATALOG
    if sc.status == "integration"
    for pair in [(sc.control, sc.check, sc.expected_violation), *[(c, sc.check, v) for c, v in sc.more_controls]]
]


def test_every_integrated_control_has_a_pair():
    assert {c for c, _, _ in PAIRS} == set(INTEGRATED_CONTROLS)
    assert {k for _, k, _ in PAIRS} <= set(INTEGRATED_CHECKS)


@pytest.mark.parametrize("control,check,expected", PAIRS, ids=[p[0] for p in PAIRS])
def test_defect_is_reached_and_detected(pool, control, check, expected):
    run = INTEGRATED_CHECKS[check]
    assert run(IntegratedRig(pool)) == []
    rig = IntegratedRig(pool)  # built BEFORE the defect: the rig's own setup is not under test
    reset_hits(control)
    with INTEGRATED_CONTROLS[control]():
        violations = run(rig)
    assert HITS.get(control, 0) > 0, ("defect never reached the targeted boundary", control)
    assert expected in violations, (control, violations)
    assert run(IntegratedRig(pool)) == []
