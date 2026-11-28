"""Executable skeleton of HX-1 Multi-Tenant criteria T1-T12.

Every criterion starts as a strict xfail: when its owner implements the check the test turns into
XPASS(strict) = failure, forcing the owner to remove the marker. Nothing here claims isolation.
"""

import pytest

from tests.tenancy.hx1_criteria import CRITERIA


def _case(tid):
    dim, story, owner, _ = CRITERIA[tid]
    return pytest.param(
        tid, id=f"{tid}-{dim.replace(' ', '_')}",
        marks=pytest.mark.xfail(strict=True, raises=NotImplementedError, reason=f"{story} ({owner})"),
    )


@pytest.mark.parametrize("tid", [_case(t) for t in CRITERIA])
def test_criterion(tid):
    raise NotImplementedError(tid)


def test_catalogue_is_complete_and_owned():
    assert list(CRITERIA) == [f"T{i}" for i in range(1, 13)]
    assert all(len(v) == 4 and all(v) for v in CRITERIA.values())
