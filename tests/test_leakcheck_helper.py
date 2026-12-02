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
             '"duration_ms":0.12999}')
    assert MARKER in noisy and not _leaks(noisy)
    assert _leaks('"total_ms": 12999.5')           # only the trace's own duration_ms is exempt
    assert _leaks(noisy + ' "amount_cents": 12999')
    assert _leaks(noisy + ' "note": "paid 12999"')


# ---- reliability review: the exemption must not mask real leaks -------------------------------------
import random

from hermes_core.trace import AgentRun, AgentStep, AgentStepType


def _v4(rng):
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def test_statistics_raw_check_flakes_on_random_ids_stripped_check_never_does_and_never_misses():
    rng = random.Random(20261202)
    raw_false_positives = stripped_false_positives = missed = 0
    for _ in range(100_000):
        clean = json.dumps({"run_id": _v4(rng), "step_id": _v4(rng)})
        leaky = clean + '{"amount_cents": 12999}'
        raw_false_positives += MARKER in clean
        stripped_false_positives += _leaks(clean)
        missed += not _leaks(leaky)
    assert raw_false_positives > 0           # the original check really was unreliable (fixed seed)
    assert stripped_false_positives == 0 and missed == 0


def test_user_data_and_tool_results_are_never_exempt():
    cases = [
        '{"output": {"amount_cents": 12999}, "started_at": "2026-12-02T10:11:12.129990Z"}',   # tool result
        '{"input": {"message": "my order total is 12999"}}',                                  # user text
        '{"created_at": "2026-12-02T10:11:12+02:00", "ref": "12999"}',                         # other zone / no fraction
        '{"note_ms": 12999, "duration_ms": 1}',                                               # not the trace latency key
        "ref 12999ABCD-1299-4999-8129-912999129991",                                          # upper-case / not a v4 token
        "id 12999abc-1299-1999-8129-912999129991",                                            # not version 4
        "email 12999@example.com",
    ]
    for c in cases:
        assert _leaks(c), c
    assert strip_generated_ids("2026-07-20") == "2026-07-20"                                  # business dates untouched
    assert strip_generated_ids("customer john@example.com DHL-0001") == "customer john@example.com DHL-0001"


def test_real_trace_dump_with_a_leaked_tool_result_is_detected_and_a_clean_one_is_not():
    def dump(output):
        step = AgentStep(step_number=1, step_type=AgentStepType.TOOL_EXECUTION, output=output,
                         duration_ms=0.12999)
        run = AgentRun(subject_id="s", steps=[step])
        run.run_id = str(UNLUCKY)
        return run.model_dump_json()

    clean = dump({"outcome": "ok"})
    assert MARKER in clean and not _leaks(clean)                       # chance hits in ids/duration: exempt
    assert _leaks(dump({"order": {"amount_cents": 12999}}))            # real leak inside a trace step: found
    assert _leaks(dump({"note": "12999"}))
