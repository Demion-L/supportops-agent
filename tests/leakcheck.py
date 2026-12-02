"""Leak-check helper that exempts platform-generated technical fields BY ORIGIN AND POSITION (D23, D42).

A trace/response dump contains values that are random or clock-derived by construction: ``uuid4``
run/step/request ids, ``datetime.now(UTC)`` timestamps and the ``duration_ms`` latency. A short marker
such as ``12999`` or ``a-b`` appears inside them by chance (uuid ~3/10 000 traces; microseconds and
durations similarly), failing the raw substring check spuriously.

The earlier version removed any value that merely LOOKED like such a field, anywhere. That is wrong in
principle: a UUID, a timestamp or a number is not evidence of safety, and sensitive data can be shaped
like one. Now a value is exempt only if ALL of these hold:

* the text is (or contains) a parsed JSON document of a KNOWN platform shape;
* the value sits at a platform-controlled position of that document -- ``run_id``, ``started_at``,
  ``finished_at``, ``duration_ms``, ``request_id`` at the document root; ``step_id``, ``started_at``,
  ``finished_at``, ``duration_ms`` directly inside ``steps[*]``; ``error.request_id`` (HTTP error body).
  Anything under ``steps[*].input/output/error``, in tool results, user text, or at any other key or
  depth is NOT exempt, whatever it looks like;
* its shape is the generated one (lower-case uuid4; ``now(UTC)`` timestamp with fraction; a number).

Everything else -- non-JSON text, log lines, malformed documents -- is returned UNCHANGED (strictest).
The marker check itself stays an unchanged substring check on the result.
"""

from __future__ import annotations

import json
import re

_UUID_V4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_NOW_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{1,6}(?:Z|\+00:00)")

_ROOT_FIELDS = {"run_id": "uuid", "request_id": "uuid", "started_at": "ts", "finished_at": "ts", "duration_ms": "num"}
_STEP_FIELDS = {"step_id": "uuid", "started_at": "ts", "finished_at": "ts", "duration_ms": "num"}
_ERROR_FIELDS = {"request_id": "uuid"}
_PLACEHOLDER = {"uuid": "<id>", "ts": "<ts>", "num": 0}

__all__ = ["strip_generated_ids"]


def _has_shape(kind: str, value) -> bool:
    if kind == "num":
        return type(value) in (int, float)
    return type(value) is str and bool(
        (_UUID_V4 if kind == "uuid" else _NOW_UTC).fullmatch(value))


def _scrub_fields(node: dict, fields: dict[str, str]) -> None:
    for key, kind in fields.items():
        if key in node and _has_shape(kind, node[key]):
            node[key] = _PLACEHOLDER[kind]


def _scrub_document(doc):
    if not isinstance(doc, dict):
        return doc
    _scrub_fields(doc, _ROOT_FIELDS)
    steps = doc.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict):
                _scrub_fields(step, _STEP_FIELDS)
    error = doc.get("error")
    if isinstance(error, dict):
        _scrub_fields(error, _ERROR_FIELDS)
    return doc


def strip_generated_ids(text: str) -> str:
    decoder, out, pos = json.JSONDecoder(), [], 0
    while pos < len(text):
        starts = [i for i in (text.find("{", pos), text.find("[", pos)) if i != -1]
        if not starts:
            break
        start = min(starts)
        try:
            doc, end = decoder.raw_decode(text, start)
        except ValueError:
            out.append(text[pos:start + 1])   # not a document: keep it verbatim and move on
            pos = start + 1
            continue
        out.append(text[pos:start])
        out.append(json.dumps(_scrub_document(doc), ensure_ascii=False))
        pos = end
    out.append(text[pos:])
    return "".join(out)
