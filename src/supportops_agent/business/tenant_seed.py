"""Synthetic SupportOps enterprises with INTENTIONALLY COLLIDING identifiers (HX-1-MT).

``customer_001`` / ``order_001`` exist in every variant with DIFFERENT data, so any identifier-based
leak between tenants produces a visibly different (wrong) answer. Variants are plain data builders:
no module-level state.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from types import MappingProxyType

from supportops_agent.business import mock_data
from supportops_agent.business.store import SupportStore
from supportops_agent.models import OrderRecord, OrderStatus

DEFAULT_VARIANT = "default"
ALT_VARIANT = "alt"


def _alt_customers() -> dict[str, dict[str, str]]:
    return {
        "customer_001": {"customer_id": "customer_001", "name": "Yara Voss", "email": "yara.voss@alt.example"},
        "customer_002": {"customer_id": "customer_002", "name": "Omar Hale", "email": "omar.hale@alt.example"},
        "customer_900": {"customer_id": "customer_900", "name": "Lena Roth", "email": "lena.roth@alt.example"},
    }


def _alt_orders() -> dict[str, OrderRecord]:
    return {
        # same id as the default enterprise, other owner-visible facts: still paid, not delivered
        "order_001": OrderRecord(
            order_id="order_001", customer_id="customer_001", status=OrderStatus.PAID,
            amount_cents=2500, currency="USD", created_at=date(2026, 9, 12),
        ),
        # id exists here only; owned by customer_002 (a foreign customer inside this tenant)
        "order_777": OrderRecord(
            order_id="order_777", customer_id="customer_002", status=OrderStatus.DELIVERED,
            amount_cents=9900, currency="USD", created_at=date(2026, 9, 1), delivered_at=date(2026, 9, 5),
        ),
        # same id as default, owned by a DIFFERENT customer than in the default enterprise
        "order_002": OrderRecord(
            order_id="order_002", customer_id="customer_900", status=OrderStatus.SHIPPED,
            amount_cents=1500, currency="USD", created_at=date(2026, 9, 20),
        ),
    }


def _alt_tracking() -> dict[str, dict[str, str]]:
    return {
        "order_002": {"carrier": "FedEx", "tracking_number": "FDX-ALT-2", "shipment_status": "in_transit",
                      "last_update": "2026-09-22"},
    }


_VARIANTS: Mapping[str, Callable[[], dict]] = MappingProxyType({
    DEFAULT_VARIANT: lambda: dict(),  # seed defaults of mock_data
    ALT_VARIANT: lambda: dict(customers=_alt_customers(), orders=_alt_orders(), tracking=_alt_tracking()),
})


def support_store_for(tenant_id: str, variant: str = DEFAULT_VARIANT) -> SupportStore:
    try:
        build = _VARIANTS[variant]
    except KeyError:
        raise ValueError("unknown seed variant") from None
    return SupportStore(tenant_id=tenant_id, **build())


def support_store_factory(
    variants: Mapping[str, str], *, default: str = DEFAULT_VARIANT
) -> Callable[[str], SupportStore]:
    """``tenant_id -> SupportStore`` for ``InMemoryTenantDataProvider`` (variant per tenant)."""

    chosen = dict(variants)
    return lambda tenant_id: support_store_for(tenant_id, chosen.get(tenant_id, default))
