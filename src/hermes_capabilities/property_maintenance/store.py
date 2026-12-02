"""Синтетическое хранилище. Экземпляр, а не модульный глобал: два прогона не делят состояние.

E2P03-05 (D4): tenant-scoped (``tenant_id``), потокобезопасное (одна блокировка на запись/чтение
изменяемых коллекций), НЕ персистентное. Читающие методы возвращают копии; запись атомарна.
Варианты сидов (``variant``) дают разным tenant разные данные при ПЕРЕСЕКАЮЩИХСЯ идентификаторах
(``U-101``): любая утечка по идентификатору даст заметно другой ответ.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping

from .models import Resident, Unit, WorkOrder

DEFAULT_VARIANT = "default"
ALT_VARIANT = "alt"


class StoreTenantMismatch(Exception):
    """Trusted tenant вызова не совпадает с tenant'ом стора (фиксированный текст)."""

    def __init__(self) -> None:
        super().__init__("tenant mismatch")


def _seed_units(variant: str = DEFAULT_VARIANT) -> dict[str, Unit]:
    if variant == ALT_VARIANT:
        return {
            # тот же идентификатор U-101, другой жилец/здание/этаж
            "U-101": Unit(unit_id="U-101", building="Harbor Point", floor=7, resident_id="R-900", heating_included=False),
            "U-909": Unit(unit_id="U-909", building="Harbor Point", floor=9, resident_id="R-001"),
        }
    return {
        "U-101": Unit(unit_id="U-101", building="Maple Court", floor=1, resident_id="R-001"),
        "U-202": Unit(unit_id="U-202", building="Maple Court", floor=2, resident_id="R-002", has_vulnerable_resident=True),
        "U-303": Unit(unit_id="U-303", building="Cedar House", floor=3, resident_id="R-003", heating_included=False),
    }


def _seed_residents(variant: str = DEFAULT_VARIANT) -> dict[str, Resident]:
    if variant == ALT_VARIANT:
        return {
            "R-001": Resident(resident_id="R-001", name="Imani Brook", phone="+000-0901"),
            "R-900": Resident(resident_id="R-900", name="Teo Marlow", phone="+000-0900"),
        }
    return {
        "R-001": Resident(resident_id="R-001", name="Alex Sample", phone="+000-0100"),
        "R-002": Resident(resident_id="R-002", name="Robin Example", phone="+000-0200"),
        "R-003": Resident(resident_id="R-003", name="Sam Placeholder", phone="+000-0300"),
    }


class PropertyStore:
    def __init__(self, tenant_id: str | None = None, variant: str = DEFAULT_VARIANT) -> None:
        if variant not in (DEFAULT_VARIANT, ALT_VARIANT):
            raise ValueError("unknown seed variant")
        self.tenant_id = tenant_id
        self.units = _seed_units(variant)
        self.residents = _seed_residents(variant)
        self.work_orders: dict[str, WorkOrder] = {}
        self.escalations: list[dict[str, str]] = []
        self._seq = 0
        self._lock = threading.RLock()

    def require_tenant(self, trusted_tenant_id: object) -> None:
        """Отказ (до чтения/записи), если trusted tenant чужой. Сток без tenant — одно-tenant режим."""

        if self.tenant_id is None:
            return
        if trusted_tenant_id != self.tenant_id:
            raise StoreTenantMismatch()

    def next_work_order_id(self) -> str:
        with self._lock:
            self._seq += 1
            return f"WO-{self._seq:04d}"

    def add_work_order(self, build: Callable[[str], WorkOrder]) -> WorkOrder:
        """Атомарно: выдать id и сохранить наряд (без разрыва между выдачей id и записью)."""

        with self._lock:
            wo = build(self.next_work_order_id())
            self.work_orders[wo.work_order_id] = wo
            return wo

    def add_escalation(self, entry: dict[str, str]) -> None:
        with self._lock:
            self.escalations.append(dict(entry))

    def work_orders_for_unit(self, unit_id: str) -> list[WorkOrder]:
        with self._lock:
            return [w for w in self.work_orders.values() if w.unit_id == unit_id]

    def snapshot(self) -> dict:
        """Детерминированный образ всего состояния (T4: побайтное сравнение)."""

        with self._lock:
            return {
                "tenant": self.tenant_id,
                "units": {k: v.model_dump(mode="json") for k, v in sorted(self.units.items())},
                "residents": {k: v.model_dump(mode="json") for k, v in sorted(self.residents.items())},
                "work_orders": {k: v.model_dump(mode="json") for k, v in sorted(self.work_orders.items())},
                "escalations": [dict(e) for e in self.escalations],
            }


def property_store_factory(variants: "Mapping[str, str]", *, default: str = DEFAULT_VARIANT):
    """``tenant_id -> PropertyStore`` for ``InMemoryTenantDataProvider`` (seed variant per tenant)."""

    chosen = dict(variants)
    return lambda tenant_id: PropertyStore(tenant_id=tenant_id, variant=chosen.get(tenant_id, default))
