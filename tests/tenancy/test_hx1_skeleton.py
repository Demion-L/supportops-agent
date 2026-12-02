"""Catalogue of HX-1 Multi-Tenant criteria T1-T12. The strict-xfail skeletons are gone (G4): every
criterion points at an executable check. Nothing here claims isolation by itself."""

import pathlib

from tests.tenancy.hx1_criteria import CRITERIA, FAKE_STAND, IMPLEMENTED, PARTIAL


def test_catalogue_is_complete_and_owned():
    assert list(CRITERIA) == [f"T{i}" for i in range(1, 13)]
    assert all(len(v) == 4 and all(v) for v in CRITERIA.values())


def test_implemented_criteria_point_at_existing_checks():
    root = pathlib.Path(__file__).resolve().parents[2]
    refs = [v[:2] for v in IMPLEMENTED.values()] + list(FAKE_STAND.values()) + [v[:2] for v in PARTIAL.values()]
    for path, name in refs:
        assert f"def {name}(" in (root / path).read_text(), (path, name)
    assert set(IMPLEMENTED) <= set(CRITERIA) and set(PARTIAL) <= set(CRITERIA)


def test_no_criterion_remains_a_skeleton():
    """G4: every criterion has an executable check; the strict-xfail skeleton list is empty."""
    assert set(IMPLEMENTED) == set(CRITERIA)
    assert [t for t in CRITERIA if t not in IMPLEMENTED] == []
    root = pathlib.Path(__file__).resolve().parents[2]
    assert (root / "tests/test_t12_historical_evaluation_unchanged.py").exists()
