"""Синтетическое хранилище. Экземпляр, а не модульный глобал: два прогона не делят состояние."""

from __future__ import annotations

from .models import Resident, Unit, WorkOrder


def _seed_units() -> dict[str, Unit]:
    return {
        "U-101": Unit(unit_id="U-101", building="Maple Court", floor=1, resident_id="R-001"),
        "U-202": Unit(unit_id="U-202", building="Maple Court", floor=2, resident_id="R-002", has_vulnerable_resident=True),
        "U-303": Unit(unit_id="U-303", building="Cedar House", floor=3, resident_id="R-003", heating_included=False),
    }


def _seed_residents() -> dict[str, Resident]:
    return {
        "R-001": Resident(resident_id="R-001", name="Alex Sample", phone="+000-0100"),
        "R-002": Resident(resident_id="R-002", name="Robin Example", phone="+000-0200"),
        "R-003": Resident(resident_id="R-003", name="Sam Placeholder", phone="+000-0300"),
    }


class PropertyStore:
    def __init__(self) -> None:
        self.units = _seed_units()
        self.residents = _seed_residents()
        self.work_orders: dict[str, WorkOrder] = {}
        self.escalations: list[dict[str, str]] = []
        self._seq = 0

    def next_work_order_id(self) -> str:
        self._seq += 1
        return f"WO-{self._seq:04d}"
