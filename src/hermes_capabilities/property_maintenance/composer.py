"""Детерминированный финальный ответ: срочность/SLA не зависят от текста LLM."""

from __future__ import annotations
from types import MappingProxyType

from collections.abc import Mapping

from .models import IssueCategory, Urgency, UrgencyReason
from .urgency import UrgencyDecision

_PHRASE = MappingProxyType({
    "emergency": "This is an emergency. A technician will be dispatched within {h} hours; if you are in danger, leave the unit and call emergency services.",
    "urgent": "This request is urgent. We will respond within {h} hours.",
    "routine": "This is a routine repair. We will schedule it within {h} hours.",
    "cosmetic": "This is a cosmetic request and is queued with low priority (within {h} hours).",
})


def compose_final_answer(decision: UrgencyDecision | None, llm_text: str) -> tuple[str, dict]:
    if decision is None:
        return llm_text, {"composed": False}
    line = _PHRASE[decision.urgency.value].format(h=decision.sla_hours)
    return f"{line}\n\n{llm_text}".strip(), {
        "composed": True,
        "urgency": decision.urgency.value,
        "reason": decision.reason.value,
    }


class PropertyComposer:
    """FinalComposer: берёт решение urgency_triage из outcomes pre-step'ов."""

    def compose(self, outcomes: Mapping[str, object], llm_text: str) -> tuple[str, dict[str, object]]:
        decision = outcomes.get("urgency_triage")
        return compose_final_answer(decision if isinstance(decision, UrgencyDecision) else None, llm_text)


def trace_vocabulary() -> dict[str, frozenset[str]]:
    return {
        "urgency": frozenset(u.value for u in Urgency),
        "reason": frozenset(r.value for r in UrgencyReason),
        "category": frozenset(c.value for c in IssueCategory),
        "error": frozenset({"unit_not_bound"}),
    }
