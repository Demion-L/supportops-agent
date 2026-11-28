"""Every domain conformance file covers each of G1-G8 (guards against a domain silently skipping one)."""

import re
from pathlib import Path

TESTS = Path(__file__).parent
FILES = [
    TESTS / "hermes_core" / "test_core_conformance.py",
    TESTS / "test_supportops_conformance_g1_g8.py",
    TESTS / "property_maintenance" / "test_conformance_g1_g8.py",
]


def test_each_conformance_file_covers_g1_to_g8():
    for path in FILES:
        covered = set(re.findall(r"def test_g([1-8])_", path.read_text(encoding="utf-8")))
        assert covered == set("12345678"), f"{path.name} misses {sorted(set('12345678') - covered)}"
