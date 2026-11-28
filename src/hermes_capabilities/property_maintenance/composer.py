"""Детерминированный финальный ответ: срочность/SLA не зависят от текста LLM."""

from __future__ import annotations

from .urgency import UrgencyDecision

_PHRASE = {
    "emergency": "This is an emergency. A technician will be dispatched within {h} hours; if you are in danger, leave the unit and call emergency services.",
    "urgent": "This request is urgent. We will respond within {h} hours.",
    "routine": "This is a routine repair. We will schedule it within {h} hours.",
    "cosmetic": "This is a cosmetic request and is queued with low priority (within {h} hours).",
}


def compose_final_answer(decision: UrgencyDecision | None, llm_text: str) -> tuple[str, dict]:
    if decision is None:
        return llm_text, {"composed": False}
    line = _PHRASE[decision.urgency.value].format(h=decision.sla_hours)
    return f"{line}\n\n{llm_text}".strip(), {
        "composed": True,
        "urgency": decision.urgency.value,
        "reason": decision.reason.value,
    }


def trace_vocabulary() -> dict[str, frozenset[str]]:
    from .models import IssueCategory, Urgency, UrgencyReason

    return {
        "urgency": frozenset(u.value for u in Urgency),
        "urgency_reason": frozenset(r.value for r in UrgencyReason),
        "category": frozenset(c.value for c in IssueCategory),
    }
