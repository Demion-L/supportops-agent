"""Leak-check helper that is immune to runtime-generated randomness (D23).

A trace/response dump contains values that are random or clock-derived by construction: ``uuid4``
run/step/request ids (32 random hex digits), ISO timestamps with microseconds and ``*_ms`` durations.
A short marker such as the order amount ``12999`` or a profile name ``a-b`` appears inside them by
chance (observed: uuid in ~3/10 000 traces, microseconds/durations similarly), failing the raw
substring check spuriously.

``strip_generated_ids`` removes ONLY those three shapes. The marker check itself stays an unchanged
substring check on everything else, so a real leak (``"amount_cents": 12999``, ``129990``,
``order total 12999``, a profile name echoed in an error) is still found.
"""

from __future__ import annotations

import re

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_ISO_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
_DURATION = re.compile(r'("[A-Za-z_]*_ms"\s*:\s*)-?[0-9][0-9.eE+-]*')

__all__ = ["strip_generated_ids"]


def strip_generated_ids(text: str) -> str:
    text = _UUID.sub("<id>", text)
    text = _ISO_TIMESTAMP.sub("<ts>", text)
    return _DURATION.sub(r"\g<1>0", text)
