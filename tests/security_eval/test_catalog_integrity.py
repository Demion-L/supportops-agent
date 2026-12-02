"""The catalogue is a contract: it cannot silently drift from the executable suites."""

from collections import Counter

from tests.security_eval.catalog import CATALOG
from tests.security_eval.checks import CHECKS
from tests.security_eval.controls import CONTROLS

STATUSES = {"executable", "needs_g2", "candidate"}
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
        else:
            assert s.check is None and s.control is None, s.id


def test_every_check_and_every_control_is_referenced_by_the_catalogue():
    assert {s.check for s in CATALOG if s.check} == set(CHECKS)
    assert {s.control for s in CATALOG if s.control} <= set(CONTROLS)
    assert set(CONTROLS) - {s.control for s in CATALOG if s.control} == set()  # no orphan defects


def test_original_sec004_scope_is_preserved_in_the_catalogue():
    original = [s for s in CATALOG if s.origin == "SEC-004/original" and s.status == "executable"]
    titles = " ".join(s.title.lower() for s in original)
    for needle in ("authority claim", "classification", "bypass", "arguments"):
        assert needle in titles, needle


def test_hx1_mt_criteria_owned_by_story_07_are_all_covered_by_an_executable_entry():
    covered = {t for s in CATALOG if s.status == "executable" for t in s.criteria}
    assert {"T4", "T5", "T7", "T8", "T10"} <= covered


def test_catalogue_counts_are_visible_in_one_place():
    counts = Counter(s.status for s in CATALOG)
    assert counts["executable"] >= 15 and counts["needs_g2"] >= 6 and counts["candidate"] >= 6
