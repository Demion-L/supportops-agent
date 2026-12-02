"""D23 + D42: the leak check must neither flake on platform-generated randomness nor hide a real leak,
including sensitive values that merely LOOK like technical ids, timestamps or latencies."""

import json
import random
import uuid

import pytest

from hermes_core.trace import AgentRun, AgentStep, AgentStepType
from tests.leakcheck import strip_generated_ids

MARKER = "12999"
UNLUCKY = uuid.UUID("12999abc-1299-4999-8129-912999129991")      # v4-shaped, contains the marker twice
UNLUCKY_TS = "2026-12-02T10:11:12.129990Z"


def _leaks(text: str) -> bool:
    return MARKER in strip_generated_ids(text)


def _run(output=None, error=None, *, run_id=None, step_id=None):
    step = AgentStep(step_number=1, step_type=AgentStepType.TOOL_EXECUTION, output=output, error=error,
                     duration_ms=0.12999)
    step.step_id = str(step_id or UNLUCKY)
    step.started_at = step.finished_at = __import__("datetime").datetime(2026, 12, 2, 10, 11, 12, 129990,
                                                                         tzinfo=__import__("datetime").UTC)
    run = AgentRun(subject_id="s", steps=[step])
    run.run_id = str(run_id or UNLUCKY)
    run.started_at = run.finished_at = step.started_at
    return run.model_dump_json()


# ---- the exemption works where it must -------------------------------------------------------------
def test_chance_hits_in_platform_fields_of_a_real_trace_are_exempt():
    dump = _run({"outcome": "ok"})
    assert MARKER in dump and not _leaks(dump)                      # run_id, step_id, timestamps, duration_ms


def test_http_error_body_request_id_is_exempt_only_at_its_position():
    body = json.dumps({"error": {"code": "validation_error", "request_id": str(UNLUCKY)}})
    assert MARKER in body and not _leaks(body)


def test_concatenated_documents_like_run_plus_summary_are_handled():
    dump = _run({"outcome": "ok"}) + json.dumps({"run_id": str(UNLUCKY), "duration_ms": 0.12999})
    assert MARKER in dump and not _leaks(dump)


def test_statistics_raw_check_flakes_on_random_ids_scrubbed_check_never_does_and_never_misses():
    rng = random.Random(20261202)
    raw = scrubbed = missed = 0
    for _ in range(100_000):
        clean = json.dumps({"run_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                            "steps": [{"step_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)), "output": {}}]})
        leaky = json.dumps({**json.loads(clean), "steps": [{"step_id": str(UNLUCKY), "output": {"amount_cents": 12999}}]})
        raw += MARKER in clean
        scrubbed += _leaks(clean)
        missed += not _leaks(leaky)
    assert raw > 0                                                   # the raw check really was unreliable (fixed seed)
    assert scrubbed == 0 and missed == 0


# ---- D42: sensitive values that LOOK technical are never exempt ----------------------------------------
LOOKALIKES = {
    "uuid in a tool result": lambda: _run({"order": {"customer_ref": str(UNLUCKY)}}),
    "uuid in a capability output under a technical-looking key": lambda: _run({"run_id": str(UNLUCKY)}),
    "uuid in a step error": lambda: _run(error=f"failed for {UNLUCKY}"),
    "timestamp in a tool result": lambda: _run({"delivered_at": UNLUCKY_TS}),
    "duration-looking number in a tool result": lambda: _run({"duration_ms": 12999}),
    "technical key nested one level too deep": lambda: json.dumps({"payload": {"run_id": str(UNLUCKY)}}),
    "technical key in an array of the root": lambda: json.dumps({"items": [{"step_id": str(UNLUCKY)}]}),
    "request_id outside the error body": lambda: json.dumps({"data": {"request_id": str(UNLUCKY)}}),
    "uuid in user text": lambda: json.dumps({"input": {"message": f"my reference is {UNLUCKY}"}}),
    "uuid in a log line / plain text": lambda: f"request_id={UNLUCKY} user=jane",
    "uuid in malformed json": lambda: '{"run_id": "' + str(UNLUCKY) + '", broken',
}


@pytest.mark.parametrize("name", sorted(LOOKALIKES))
def test_lookalike_values_outside_platform_positions_are_still_detected(name):
    assert _leaks(LOOKALIKES[name]()), name


def test_shape_must_match_even_at_a_platform_position():
    for run_id in ("12999-not-a-uuid", str(UNLUCKY).upper(), "12999abc-1299-1999-8129-912999129991", 12999):
        assert _leaks(json.dumps({"run_id": run_id})), run_id
    assert _leaks(json.dumps({"started_at": "2026-12-02T10:11:12.129990+02:00"}))        # not now(UTC)
    assert _leaks(json.dumps({"started_at": "2026-12-02T10:11:12"}) + " 12999")


def test_real_leaks_next_to_generated_fields_are_found():
    assert _leaks(_run({"order": {"amount_cents": 12999}}))
    assert _leaks(_run({"note": "12999"}))
    assert _leaks(_run(error="paid 12999"))
    assert _leaks(json.dumps({"error": {"request_id": str(UNLUCKY), "detail": "total 12999"}}))


def test_non_ascii_and_pii_markers_survive_the_scrub_unchanged():
    dump = _run({"customer": "José Müller <jose@example.com>"})
    scrubbed = strip_generated_ids(dump)
    assert "José Müller" in scrubbed and "jose@example.com" in scrubbed


def test_text_without_documents_is_returned_verbatim():
    for text in ("2026-07-20", "customer john@example.com DHL-0001", "plain 12999", "[truncated] 12999"):
        assert strip_generated_ids(text) == text


def test_the_scrubber_is_not_a_no_op():
    dump = _run({"outcome": "ok"})
    assert str(UNLUCKY) in dump and str(UNLUCKY) not in strip_generated_ids(dump)


def test_known_ids_and_case_ids_are_removed_but_data_next_to_them_is_not():
    from tests.leakcheck import without_generated_ids

    tid = "tkt_0000" + "12999" + "a" * 23
    text = f"{{'ticket_id': '{tid}', 'case': {{'case_id': 'case_0000129990', 'amount_cents': 12999}}}}"
    cleaned = without_generated_ids(text, tid)
    assert "0000" not in cleaned.replace("amount_cents", "")  # ids gone
    assert "12999" in cleaned                                  # ... the real amount is still there
    assert "'amount_cents': 12999" in cleaned
    assert without_generated_ids("case_id: not-a-case-id 12999") == "case_id: not-a-case-id 12999"
