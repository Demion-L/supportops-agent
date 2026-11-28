"""Data models used by SupportOps Agent."""

from datetime import UTC, datetime, date
from enum import StrEnum
from uuid import uuid4
from pydantic import AliasChoices, BaseModel, ConfigDict, Field



class OrderStatus(StrEnum):
    """Supported order lifecycle states."""

    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class SupportTicket(BaseModel):
    """Incoming customer support request."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    ticket_id: str = Field(min_length=1, max_length=100)
    customer_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=4000)
    order_id: str | None = None


class OrderRecord(BaseModel):
    """Order information returned by an order lookup tool."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    order_id: str = Field(min_length=1, max_length=100)
    customer_id: str = Field(min_length=1, max_length=100)
    status: OrderStatus
    amount_cents: int = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    created_at: date
    # Канонический источник даты доставки. None — доставка не подтверждена.
    # Не выводится из created_at и не из TRACKING.last_update.
    # Доменная модель сериализуется полностью; публичный контракт инструмента
    # lookup_order задаётся явно в tools.serialize_order_for_tool.
    delivered_at: date | None = None


class CasePriority(StrEnum):
    """Supported priorities of an internal support case."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class SupportCase(BaseModel):
    """Internal support case created from a ticket."""

    case_id: str
    ticket_id: str
    reason: str
    priority: CasePriority
    status: str = "open"


# Trace models are domain-neutral and live in the execution core; ``AgentRun`` keeps the
# SupportOps name ``ticket_id`` for the run's subject (``subject_id`` in the core).
from hermes_core.trace import AgentRunStatus, AgentStep, AgentStepType  # noqa: E402,F401
from hermes_core.trace import AgentRun as _CoreAgentRun  # noqa: E402


class AgentRun(_CoreAgentRun):
    """Execution trace for a single agent run (SupportOps view: subject = ticket)."""

    model_config = ConfigDict(populate_by_name=True)

    subject_id: str = Field(validation_alias=AliasChoices("subject_id", "ticket_id"))

    @property
    def ticket_id(self) -> str:
        return self.subject_id
