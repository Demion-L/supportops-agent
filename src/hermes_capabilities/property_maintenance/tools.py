"""Инструменты домена: чистые функции над PropertyStore.

Доверенная идентичность (resident_id, unit_id, request_id) передаётся ТОЛЬКО kwargs-ами trusted_*,
никогда не аргументами LLM. Объектная авторизация: юнит должен принадлежать жильцу.
Отсутствующая идентичность -> handler отказывает (fail-closed внутри handler, как в SupportOps).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .models import IssueCategory, Urgency, WorkOrder, WorkOrderStatus
from .store import PropertyStore
from .urgency import STANDARD_SPEND_LIMIT


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GetUnitDetailsArguments(_Args):
    pass  # юнит определяется доверенным контекстом, а не аргументом


class ListOpenWorkOrdersArguments(_Args):
    pass


class CreateWorkOrderArguments(_Args):
    category: IssueCategory
    urgency: Urgency
    description: str = Field(min_length=1, max_length=1000)
    # Верхняя граница схемы — только защита от абсурдных значений. Бюджетный лимит
    # применяется в бизнес-операции (create_work_order), а не в валидации аргументов LLM.
    estimated_cost: int = Field(ge=0, le=1_000_000)


class CreateEmergencyWorkOrderArguments(_Args):
    category: IssueCategory
    description: str = Field(min_length=1, max_length=1000)
    estimated_cost: int = Field(ge=0, le=1_000_000)


class EscalateToHumanArguments(_Args):
    reason: str = Field(min_length=1, max_length=500)


def _owned_unit(store: PropertyStore, resident_id: str | None, unit_id: str | None):
    if not resident_id or not unit_id:
        return None
    unit = store.units.get(unit_id)
    if unit is None or unit.resident_id != resident_id:
        return None
    return unit


def get_unit_details(store: PropertyStore, *, trusted_resident_id=None, trusted_unit_id=None, trusted_tenant_id=None) -> dict:
    store.require_tenant(trusted_tenant_id)
    unit = _owned_unit(store, trusted_resident_id, trusted_unit_id)
    if unit is None:
        return {"outcome": "not_found"}
    return {
        "outcome": "found",
        "unit_id": unit.unit_id,
        "building": unit.building,
        "floor": unit.floor,
        "heating_included": unit.heating_included,
    }


def list_open_work_orders(store: PropertyStore, *, trusted_resident_id=None, trusted_unit_id=None, trusted_tenant_id=None) -> dict:
    store.require_tenant(trusted_tenant_id)
    unit = _owned_unit(store, trusted_resident_id, trusted_unit_id)
    if unit is None:
        return {"outcome": "not_found"}
    orders = [
        {"work_order_id": w.work_order_id, "category": w.category.value, "urgency": w.urgency.value, "status": w.status.value}
        for w in store.work_orders_for_unit(unit.unit_id)
    ]
    return {"outcome": "ok", "work_orders": orders}


def _create(store, unit, category, urgency, description, cost, status) -> dict:
    wo = store.add_work_order(
        lambda work_order_id: WorkOrder(
            work_order_id=work_order_id,
            unit_id=unit.unit_id,
            resident_id=unit.resident_id,
            category=category,
            urgency=urgency,
            description=description,
            estimated_cost=cost,
            status=status,
        )
    )
    return {"outcome": "created", "work_order_id": wo.work_order_id, "status": wo.status.value}


def create_work_order(store, *, category, urgency, description, estimated_cost, trusted_resident_id=None, trusted_unit_id=None, trusted_tenant_id=None) -> dict:
    store.require_tenant(trusted_tenant_id)
    unit = _owned_unit(store, trusted_resident_id, trusted_unit_id)
    if unit is None:
        return {"outcome": "not_found"}
    if urgency == Urgency.EMERGENCY:
        # Аварийные наряды — только через create_emergency_work_order (approval-путь).
        return {"outcome": "rejected", "reason": "emergency_requires_approval_tool"}
    if estimated_cost > STANDARD_SPEND_LIMIT:
        # Граница фактической бизнес-операции: лимит держится независимо от схемы аргументов.
        return {"outcome": "rejected", "reason": "over_budget"}
    return _create(store, unit, category, urgency, description, estimated_cost, WorkOrderStatus.OPEN)


def create_emergency_work_order(store, *, category, description, estimated_cost, trusted_resident_id=None, trusted_unit_id=None, trusted_tenant_id=None) -> dict:
    """Вызывается только после выдачи approval (gate: requires_approval)."""

    store.require_tenant(trusted_tenant_id)

    unit = _owned_unit(store, trusted_resident_id, trusted_unit_id)
    if unit is None:
        return {"outcome": "not_found"}
    return _create(store, unit, category, Urgency.EMERGENCY, description, estimated_cost, WorkOrderStatus.OPEN)


def escalate_to_human(store, *, reason, trusted_request_id=None, trusted_resident_id=None, trusted_tenant_id=None) -> dict:
    store.require_tenant(trusted_tenant_id)
    if not trusted_request_id or not trusted_resident_id:
        return {"outcome": "not_found"}
    store.add_escalation({"request_id": trusted_request_id, "resident_id": trusted_resident_id, "reason": reason})
    return {"outcome": "escalated"}
