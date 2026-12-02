"""Leak-check helper that is immune to randomly generated identifiers (D23).

Runtime-generated ids (``uuid4`` run/step ids in traces) are 32 random hex digits, so a short numeric
marker such as the order amount ``12999`` appears inside one of them by chance (about 3 in 10 000
traces). A raw substring check on a dump then fails spuriously. ``strip_generated_ids`` removes ONLY
canonical UUID tokens; the marker check itself stays an unchanged substring check, so a real leak
(``"amount_cents": 12999``, ``129990``, ``order total 12999``) is still found.
"""

from __future__ import annotations

import re

_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")

__all__ = ["strip_generated_ids"]


def strip_generated_ids(text: str) -> str:
    return _UUID.sub("<id>", text)
