"""Leak-check helper that is immune to runtime-generated randomness (D23).

A trace/response dump contains values that are random or clock-derived by construction: ``uuid4``
run/step/request ids (32 random hex digits), ISO timestamps with microseconds and ``*_ms`` durations.
A short marker such as the order amount ``12999`` or a profile name ``a-b`` appears inside them by
chance (observed: uuid in ~3/10 000 traces, microseconds/durations similarly), failing the raw
substring check spuriously.

``strip_generated_ids`` removes ONLY those three shapes: RFC-4122 version-4 UUIDs in lower case,
``datetime.now(UTC)`` timestamps WITH a fraction, and the ``duration_ms`` value. Date-only values,
timestamps without fraction or in other zones (business data), other ``*_ms`` keys, uppercase or
non-v4 UUID-like tokens are deliberately left in place and stay checkable. The marker check itself stays an unchanged
substring check on everything else, so a real leak (``"amount_cents": 12999``, ``129990``,
``order total 12999``, a profile name echoed in an error) is still found.
"""

from __future__ import annotations

import re

# Deliberately NARROW: only the exact shapes the platform itself generates, so the helper cannot hide
# business data, tool results or user text (D23 reliability review).
_UUID_V4 = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b")        # uuid4() output
_NOW_UTC = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{1,6}(?:Z|\+00:00)")              # datetime.now(UTC) with fraction
_DURATION_MS = re.compile(r'("duration_ms"\s*:\s*)-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?')               # the one latency field of the trace

__all__ = ["strip_generated_ids"]


def strip_generated_ids(text: str) -> str:
    text = _UUID_V4.sub("<id>", text)
    text = _NOW_UTC.sub("<ts>", text)
    return _DURATION_MS.sub(r"\g<1>0", text)
