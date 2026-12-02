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


def test_short_name_inside_a_uuid_request_id_is_not_an_echo():
    """Second member of the family: profile name ``a-b`` vs request ids such as ``...a-b...``."""
    rid = "1234567a-b123-4abc-8def-0123456789ab"
    text = json.dumps({"request_id": rid, "error": {"code": "validation_error"}})
    assert "a-b" in text and "a-b" not in strip_generated_ids(text)
    assert "a-b" in strip_generated_ids(text + ' "profile": "a-b"')


def test_marker_inside_timestamps_and_durations_is_not_a_leak_but_real_leaks_remain():
    noisy = ('{"started_at":"2026-12-02T10:11:12.129990+00:00","finished_at":"2026-12-02T10:11:12.129991Z",'
             '"duration_ms":0.12999,"total_ms": 12999.5}')
    assert MARKER in noisy and not _leaks(noisy)
    assert _leaks(noisy + ' "amount_cents": 12999')
    assert _leaks(noisy + ' "note": "paid 12999"')
