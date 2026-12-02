"""The catalogue is a contract: it cannot silently drift from the executable suites."""

from collections import Counter

import pytest

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS
from tests.security_eval.controls import CONTROLS

STATUSES = {"executable", "integration", "candidate"}
ORIGINS = {"SEC-004/original", "HX1-MT"}
CRITERIA = {f"T{i}" for i in range(1, 13)}


def test_ids_are_unique_and_fields_valid():
    ids = [s.id for s in CATALOG]
    assert len(ids) == len(set(ids))
    for s in CATALOG:
        assert s.status in STATUSES and s.origin in ORIGINS and s.title
        assert set(s.criteria) <= CRITERIA


def test_every_executable_entry_has_a_check_a_control_and_an_expected_violation():
    for s in CATALOG:
        if s.status == "executable":
            assert s.check in CHECKS and s.control in CONTROLS and s.expected_violation, s.id
        elif s.status == "candidate":
            assert s.check is None and s.control is None and not s.more_controls, s.id


def test_every_local_check_and_every_local_control_is_referenced_by_the_catalogue():
    assert {s.check for s in CATALOG if s.status == "executable"} == set(CHECKS)
    assert {s.control for s in CATALOG if s.status == "executable"} == set(CONTROLS)  # no orphan defects


def test_integration_entries_are_bound_to_real_stack_checks_and_controls():
    pytest.importorskip("psycopg")  # the integrated modules import the PostgreSQL-backed service
    from tests.security_eval.checks_integrated import INTEGRATED_CHECKS
    from tests.security_eval.controls_integrated import INTEGRATED_CONTROLS

    entries = [s for s in CATALOG if s.status == "integration"]
    assert [s.id for s in entries] == [f"G2-0{i}" for i in range(1, 8)]
    assert {s.check for s in entries} == set(INTEGRATED_CHECKS)
    pairs = [(s.control, s.expected_violation) for s in entries] + [p for s in entries for p in s.more_controls]
    assert {c for c, _ in pairs} == set(INTEGRATED_CONTROLS)  # every control is attached, none orphaned
    assert all(v for _, v in pairs)


def test_original_sec004_scope_is_preserved_in_the_catalogue():
    original = [s for s in CATALOG if s.origin == "SEC-004/original" and s.status == "executable"]
    titles = " ".join(s.title.lower() for s in original)
    for needle in ("authority claim", "classification", "bypass", "arguments"):
        assert needle in titles, needle
    assert {s.id for s in original} >= {"AC-01", "AC-02", "AC-03", "AC-04"}


def test_hx1_mt_criteria_owned_by_story_07_are_all_covered_by_an_executable_entry():
    covered = {t for s in CATALOG if s.status == "executable" for t in s.criteria}
    assert {"T4", "T5", "T7", "T8", "T10"} <= covered
    integrated = {t for s in CATALOG if s.status == "integration" for t in s.criteria}
    assert {"T1", "T2", "T3", "T8", "T9", "T10"} <= integrated


def test_catalogue_counts_are_preserved():
    """16 executable scenarios (12 multi-tenant + 4 authority-claim), 7 integration, 6 candidates.
    (Earlier documents said "20 executable": a miscount; the catalogue itself never changed.)"""

    counts = Counter(s.status for s in CATALOG)
    assert (counts["executable"], counts["integration"], counts["candidate"]) == (16, 7, 6)
