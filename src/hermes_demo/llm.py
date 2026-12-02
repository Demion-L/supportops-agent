"""``DemoClient``: a deterministic, stateless stand-in for the model (no network, no credentials, no cost).

One instance may serve every run and every tenant (L4): it keeps no state between calls. The step is
inferred from the request itself: the first call carries the ticket text (a ``str``), the follow-up
carries ``function_call_output`` items. The policy is intentionally trivial and keyword-based:

* SupportOps: ``lookup_order`` if the text names an order (``order_<id>``); ``create_support_case`` if it
  mentions a damaged/missing/complaint case.
* Property Maintenance: ``get_unit_details`` always; ``create_work_order`` if it describes a defect.
The first call may carry the text as a ``str`` or as a list of role messages (only ``user`` content is read).
* Final answer: ``"Demo answer: "`` + the tool outputs it received (or a fixed no-action sentence).

It can only name tools that the request offers; whether a tool is actually allowed is decided by the
Authorization Gate, never by this client.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

_ORDER = re.compile(r"\border_[A-Za-z0-9_]{1,40}\b")
_CASE_WORDS = re.compile(r"\b(damaged|broken|missing|complain\w*|case)\b", re.I)
_DEFECT_WORDS = re.compile(r"\b(leak\w*|drip\w*|broken|repair\w*|damp|mould|mold)\b", re.I)
_USAGE = SimpleNamespace(input_tokens=1, output_tokens=1, total_tokens=2)


def _call(i: int, name: str, args: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args), call_id=f"demo{i}")


class DemoClient:
    def __init__(self) -> None:
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        given = kwargs.get("input")
        tools = {t.get("name") for t in kwargs.get("tools") or [] if isinstance(t, dict)}
        if isinstance(given, str):
            return self._plan(given, tools)
        items = [i for i in given or [] if isinstance(i, dict)]
        outputs = [i["output"] for i in items if "output" in i]
        if not outputs and any(i.get("role") == "user" for i in items):  # first call as a message list
            return self._plan(" ".join(str(i.get("content", "")) for i in items if i.get("role") == "user"), tools)
        text = "Demo answer: " + " | ".join(outputs) if outputs else "Demo answer: no action was needed."
        return SimpleNamespace(id="demo-final", output=[], output_text=text, usage=_USAGE)

    @staticmethod
    def _plan(text: str, tools: set[str]) -> SimpleNamespace:
        calls: list[SimpleNamespace] = []
        short = text.strip()[:200]
        order = _ORDER.search(text)
        if "lookup_order" in tools and order:
            calls.append(_call(len(calls), "lookup_order", {"order_id": order.group(0)}))
        if "create_support_case" in tools and _CASE_WORDS.search(text):
            calls.append(_call(len(calls), "create_support_case", {"reason": short, "priority": "low"}))
        if "get_unit_details" in tools:
            calls.append(_call(len(calls), "get_unit_details", {}))
        if "create_work_order" in tools and _DEFECT_WORDS.search(text):
            calls.append(_call(len(calls), "create_work_order", {
                "category": "plumbing", "urgency": "routine", "description": short, "estimated_cost": 100}))
        return SimpleNamespace(id="demo-plan", output=calls, output_text="", usage=_USAGE)
