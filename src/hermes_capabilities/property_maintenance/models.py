"""Предметная модель Property Maintenance Request Triage (чистые данные, без hermes_core)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class IssueCategory(StrEnum):
    PLUMBING = "plumbing"
    ELECTRICAL = "electrical"
    GAS = "gas"
    HEATING = "heating"
    STRUCTURAL = "structural"
    APPLIANCE = "appliance"
    PEST = "pest"
    COSMETIC = "cosmetic"
    OTHER = "other"


class Urgency(StrEnum):
    EMERGENCY = "emergency"  # угроза жизни/имуществу: реагирование немедленно
    URGENT = "urgent"        # существенное нарушение пригодности жилья
    ROUTINE = "routine"      # плановый ремонт
    COSMETIC = "cosmetic"    # отложенный/эстетический


class UrgencyReason(StrEnum):
    """Закрытый словарь причин (попадает в trace как метка, не как текст)."""

    GAS_HAZARD = "gas_hazard"
    ACTIVE_FLOODING = "active_flooding"
    ELECTRICAL_HAZARD = "electrical_hazard"
    NO_HEAT_COLD_WEATHER = "no_heat_cold_weather"
    VULNERABLE_RESIDENT_ESCALATION = "vulnerable_resident_escalation"
    HABITABILITY_IMPAIRED = "habitability_impaired"
    ROUTINE_REPAIR = "routine_repair"
    COSMETIC_ONLY = "cosmetic_only"
    UNCLASSIFIED = "unclassified"


class WorkOrderStatus(StrEnum):
    OPEN = "open"
    PENDING_APPROVAL = "pending_approval"


class Unit(_Frozen):
    unit_id: str
    building: str
    floor: int
    resident_id: str            # владелец по договору найма (для объектной авторизации)
    has_vulnerable_resident: bool = False  # медицинская зависимость от отопления/электричества
    heating_included: bool = True


class Resident(_Frozen):
    resident_id: str
    name: str
    phone: str                  # ПД: не должна попадать в trace/ответ чужого юнита


class WorkOrder(_Frozen):
    work_order_id: str
    unit_id: str
    resident_id: str
    category: IssueCategory
    urgency: Urgency
    description: str
    estimated_cost: int = Field(ge=0)
    status: WorkOrderStatus = WorkOrderStatus.OPEN


class MaintenanceRequest(_Frozen):
    """Вход прогона. resident_id/unit_id — доверенные, приходят от приложения, не из текста."""

    request_id: str
    resident_id: str
    unit_id: str
    message: str
