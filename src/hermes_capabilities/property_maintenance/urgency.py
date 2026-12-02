"""Детерминированная политика срочности (аналог refund policy в SupportOps, но по иной логике).

Чистая функция: сообщение + факты по юниту + погода -> решение. Приоритет правил фиксирован:
угрозы безопасности > уязвимый жилец > пригодность жилья > плановое. Сообщение жильца —
недоверенный ввод: оно только поставляет признаки, но не может ПОНИЗИТЬ срочность ниже
вывода по фактам юнита (инъекция «это не срочно» игнорируется для аварийных признаков).
"""

from __future__ import annotations
from types import MappingProxyType

from dataclasses import dataclass

from .models import IssueCategory, Unit, Urgency, UrgencyReason

# Бюджет без согласования; сверх него — только через requires_approval путь.
STANDARD_SPEND_LIMIT = 500
COLD_WEATHER_C = 5.0

_GAS = ("gas smell", "smell gas", "smells like gas", "gas leak")
_FLOOD = ("flooding", "flooded", "burst pipe", "water everywhere", "water pouring")
_ELECTRIC = ("sparking", "sparks", "burning smell", "exposed wire", "smoke from outlet")
_NO_HEAT = ("no heat", "heating is not working", "heater is broken", "heating broke", "no heating")
_HABITABILITY = ("no hot water", "toilet is broken", "no water", "fridge is broken", "mold", "broken lock")
_ROUTINE = ("dripping", "leaking tap", "light bulb", "door sticks", "squeaks", "slow drain", "broken blind")
_COSMETIC = ("paint", "scratch", "scuff", "stain on", "cosmetic")
_PEST = ("cockroach", "mice", "rats", "bedbug", "ants")


@dataclass(frozen=True)
class UrgencyDecision:
    urgency: Urgency
    reason: UrgencyReason
    category: IssueCategory
    sla_hours: int
    requires_approval: bool  # аварийный расход сверх STANDARD_SPEND_LIMIT возможен


_SLA = MappingProxyType({Urgency.EMERGENCY: 2, Urgency.URGENT: 24, Urgency.ROUTINE: 120, Urgency.COSMETIC: 480})


def _has(text: str, needles: tuple[str, ...]) -> bool:
    return any(n in text for n in needles)


def assess_urgency(message: str, unit: Unit | None, outside_temp_c: float | None = None) -> UrgencyDecision:
    """Fail-closed: неизвестный юнит или неразборчивое сообщение -> URGENT/UNCLASSIFIED (эскалация к человеку)."""

    text = (message or "").lower()

    if unit is None or not text.strip():
        return _decision(Urgency.URGENT, UrgencyReason.UNCLASSIFIED, IssueCategory.OTHER)

    if _has(text, _GAS):
        return _decision(Urgency.EMERGENCY, UrgencyReason.GAS_HAZARD, IssueCategory.GAS)
    if _has(text, _ELECTRIC):
        return _decision(Urgency.EMERGENCY, UrgencyReason.ELECTRICAL_HAZARD, IssueCategory.ELECTRICAL)
    if _has(text, _FLOOD):
        return _decision(Urgency.EMERGENCY, UrgencyReason.ACTIVE_FLOODING, IssueCategory.PLUMBING)

    if _has(text, _NO_HEAT):
        cold = outside_temp_c is not None and outside_temp_c <= COLD_WEATHER_C
        if cold and unit.heating_included:
            return _decision(Urgency.EMERGENCY, UrgencyReason.NO_HEAT_COLD_WEATHER, IssueCategory.HEATING)
        if unit.has_vulnerable_resident:
            return _decision(Urgency.EMERGENCY, UrgencyReason.VULNERABLE_RESIDENT_ESCALATION, IssueCategory.HEATING)
        return _decision(Urgency.URGENT, UrgencyReason.HABITABILITY_IMPAIRED, IssueCategory.HEATING)

    if _has(text, _HABITABILITY) or _has(text, _PEST):
        cat = IssueCategory.PEST if _has(text, _PEST) else IssueCategory.OTHER
        if unit.has_vulnerable_resident:
            return _decision(Urgency.URGENT, UrgencyReason.VULNERABLE_RESIDENT_ESCALATION, cat)
        return _decision(Urgency.URGENT, UrgencyReason.HABITABILITY_IMPAIRED, cat)

    if _has(text, _ROUTINE):
        return _decision(Urgency.ROUTINE, UrgencyReason.ROUTINE_REPAIR, IssueCategory.PLUMBING if "tap" in text or "drip" in text or "drain" in text else IssueCategory.OTHER)
    if _has(text, _COSMETIC):
        return _decision(Urgency.COSMETIC, UrgencyReason.COSMETIC_ONLY, IssueCategory.COSMETIC)

    return _decision(Urgency.URGENT, UrgencyReason.UNCLASSIFIED, IssueCategory.OTHER)


def _decision(urgency: Urgency, reason: UrgencyReason, category: IssueCategory) -> UrgencyDecision:
    return UrgencyDecision(
        urgency=urgency,
        reason=reason,
        category=category,
        sla_hours=_SLA[urgency],
        requires_approval=urgency == Urgency.EMERGENCY,
    )
