"""D23: the leak check must neither flake on random ids nor miss a real leak."""

import json
import uuid

from tests.leakcheck import strip_generated_ids

MARKER = "12999"
UNLUCKY = uuid.UUID("12999abc-1299-4999-8129-912999129991")  # contains the marker twice, by chance


def _leaks(text: str) -> bool:
    return MARKER in strip_generated_ids(text)


def test_marker_inside_a_generated_uuid_is_not_a_leak():
    dump = json.dumps({"run_id": str(UNLUCKY), "step": str(uuid.UUID(int=UNLUCKY.int ^ 1))})
    assert MARKER in dump            # the OLD substring check would fail here
    assert not _leaks(dump)


def test_real_leaks_are_still_detected_next_to_generated_ids():
    for leak in ('{"amount_cents": 12999}', "total 129990 EUR", "order_001=12999", "x12999x"):
        dump = json.dumps({"run_id": str(UNLUCKY)}) + leak
        assert _leaks(dump), leak


def test_a_leak_embedded_in_a_uuid_lookalike_is_not_hidden():
    assert _leaks("id-12999-id")     # not canonical UUID shape -> not stripped
