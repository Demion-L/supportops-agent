"""D39 / F-1: dictionary KEYS of capability-supplied trace data are a data channel and are confined,
at any depth, exactly like values. Domain-neutral (no tenant/domain words)."""

import json
from unittest import mock

import pytest

from hermes_core import tracing
from hermes_core.tracing import (
    bound_payload,
    TRACE_KEYS_VOCABULARY_KEY, UNRECOGNIZED_KEY_LABEL, filter_capability_trace,
)

VOCAB = {"level": frozenset({"urgent"}), "kind": frozenset({"a"})}
SECRETS = ("acme-7", "Jane Doe", "jane@example.org", "item_001", "AcmeCorp", "12999", "x" * 60)


def keys_of(obj):
    if isinstance(obj, dict):
        return [k for k in obj] + [x for v in obj.values() for x in keys_of(v)]
    if isinstance(obj, (list, tuple)):
        return [x for v in obj for x in keys_of(v)]
    return []


def test_legitimate_static_keys_are_untouched():
    payload = {"level": "urgent", "sla_hours": 24, "has_item_id": True, "message_length": 5,
               "usage": {"input_tokens": 1, "total_tokens": 2}, "kind": "a"}
    assert filter_capability_trace(payload, VOCAB) == {**payload}


@pytest.mark.parametrize("secret", SECRETS)
def test_secret_shaped_keys_are_replaced_flat_nested_and_in_lists(secret):
    payload = {secret: 1, "outer": {secret: {"inner": [{secret: True}, [{secret: "x"}]]}}, "ok": 1}
    out = filter_capability_trace(payload, VOCAB)
    assert secret not in json.dumps(out) and secret not in keys_of(out)
    assert UNRECOGNIZED_KEY_LABEL in keys_of(out) and "ok" in out


def test_values_under_a_replaced_key_are_still_filtered_and_nothing_collides():
    out = filter_capability_trace({"a-1": "secret one", "b-2": "secret two", "c-3": {"d-4": "secret three"}}, VOCAB)
    assert len([k for k in out if k.startswith(UNRECOGNIZED_KEY_LABEL)]) == 3          # no key silently overwritten
    assert "secret" not in json.dumps(out)


def test_non_string_keys_and_oversized_keys_are_replaced():
    out = filter_capability_trace({1: "x", (1, 2): "y", "k" * 100: "z"}, VOCAB)
    assert set(out) <= {"[int_key]", "[tuple_key]", UNRECOGNIZED_KEY_LABEL}


def test_declared_key_set_is_strict_mode_and_closes_letters_only_identifiers():
    vocab = {**VOCAB, TRACE_KEYS_VOCABULARY_KEY: frozenset({"sla_hours", "bound"})}
    payload = {"sla_hours": 1, "bound": True, "jane_doe": 1, "acme": 2, "level": "urgent"}
    out = filter_capability_trace(payload, vocab)
    assert out["sla_hours"] == 1 and out["bound"] is True and out["level"] == "urgent"   # declared + vocabulary keys
    assert "jane_doe" not in out and "acme" not in out
    # legacy (undeclared) mode cannot do this: documented residual, closed by declaring keys (proposal P7)
    assert "jane_doe" in filter_capability_trace(payload, VOCAB)


def test_subclassed_containers_do_not_bypass_the_pipeline():
    """The filter itself only handles exact types; the recording pipeline (filter -> bound) replaces
    anything else with a label, so a dict subclass cannot smuggle keys either."""

    class Weird(dict):
        pass

    out = bound_payload(filter_capability_trace(Weird({"jane@x.org": 1}), VOCAB))
    assert "jane@x.org" not in json.dumps(out)


def test_negative_control_detects_the_removed_key_guard():
    payload = {"acme-7": 1, "nested": {"jane@example.org": [{"item_001": 1}]}}

    def leaks(out):
        return [s for s in ("acme-7", "jane@example.org", "item_001") if s in json.dumps(out)]

    assert leaks(filter_capability_trace(payload, VOCAB)) == []
    with mock.patch.object(tracing, "_safe_key", lambda key, vocabulary: key):   # the defect
        assert leaks(filter_capability_trace(payload, VOCAB)) == ["acme-7", "jane@example.org", "item_001"]
    assert leaks(filter_capability_trace(payload, VOCAB)) == []                    # restored
