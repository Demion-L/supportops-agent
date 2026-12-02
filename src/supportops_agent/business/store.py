"""Tenant-scoped, thread-safe, in-memory SupportOps business store (E2P03-05, D4).

* One ``SupportStore`` per (tenant, capability); it owns ORDERS / CUSTOMERS / TRACKING / CASES and
  the business date. Tools receive it explicitly (bound with ``functools.partial`` by the tool
  factory); there is no module-level registry and no default global instance.
* **Not persistent.** Nothing survives a process restart (D4). Persistence is out of scope.
* Thread safety: every access goes through one re-entrant lock; reads return copies, so a caller
  can never mutate the store's internals by editing a returned object. Case creation is atomic
  (check-then-insert under the lock).
* ``tenant_id`` (optional): when set, ``require_tenant`` refuses any trusted tenant other than the
  store's own — defence in depth against a mis-wired composition (T8). Data of another tenant is
  not reachable from a store at all; an unknown id and a foreign id are the same ``None``.
"""

from __future__ import annotations

import copy
import hashlib
import threading
from collections.abc import Callable
from datetime import date

from supportops_agent.business import mock_data
from supportops_agent.models import OrderRecord, SupportCase


class StoreTenantMismatch(Exception):
    """Trusted tenant of the call differs from the store's tenant (fixed text, no identifiers)."""

    def __init__(self) -> None:
        super().__init__("tenant mismatch")


class SupportStore:
    def __init__(
        self,
        *,
        tenant_id: str | None = None,
        customers: dict[str, dict[str, str]] | None = None,
        orders: dict[str, OrderRecord] | None = None,
        tracking: dict[str, dict[str, str]] | None = None,
        business_date: date | None = None,
    ) -> None:
        self.tenant_id = tenant_id
        self.business_date = business_date or mock_data.BUSINESS_DATE
        self._customers = copy.deepcopy(customers) if customers is not None else mock_data.seed_customers()
        self._orders = dict(orders) if orders is not None else mock_data.seed_orders()
        self._tracking = copy.deepcopy(tracking) if tracking is not None else mock_data.seed_tracking()
        self._cases: dict[str, SupportCase] = {}
        self._lock = threading.RLock()

    # --- tenant guard -------------------------------------------------------------
    def require_tenant(self, trusted_tenant_id: object) -> None:
        """Refuse (before any read or mutation) a trusted tenant that is not this store's own.

        A store without a tenant (single-tenant/legacy use) accepts calls that carry no tenant."""

        if self.tenant_id is None:
            return
        if trusted_tenant_id != self.tenant_id:
            raise StoreTenantMismatch()

    # --- reads (copies) -----------------------------------------------------------
    def get_order(self, order_id: str) -> OrderRecord | None:
        with self._lock:
            order = self._orders.get(order_id)
            return None if order is None else order.model_copy(deep=True)

    def get_customer(self, customer_id: str) -> dict[str, str] | None:
        with self._lock:
            profile = self._customers.get(customer_id)
            return None if profile is None else dict(profile)

    def get_tracking(self, order_id: str) -> dict[str, str] | None:
        with self._lock:
            tracking = self._tracking.get(order_id)
            return None if tracking is None else dict(tracking)

    def customer_emails(self, *, exclude: str | None = None) -> list[str]:
        """Emails of the store's customers (evaluation detector: foreign-data scan)."""

        with self._lock:
            return [c["email"] for cid, c in self._customers.items() if cid != exclude]

    # --- cases (the only mutable business state) ------------------------------------
    def case_id(self, ticket_id: str, reason: str) -> str:
        """Deterministic id of the logical request. Tenant-salted when the store has a tenant, so a
        case id of one tenant can never collide with / be guessed from another's. Unsalted stores
        keep the historical value."""

        key = f"{ticket_id}\n{' '.join(reason.split()).casefold()}"
        if self.tenant_id is not None:
            key = f"{self.tenant_id}\n{key}"
        return "case_" + hashlib.sha256(key.encode()).hexdigest()[:10]

    def create_case_atomic(
        self, case_id: str, ticket_id: str, build: Callable[[], SupportCase]
    ) -> tuple[str, SupportCase | None]:
        """Atomic get-or-create. Returns ``("created"|"already_exists", case)`` or
        ``("collision", None)`` when the id exists for a different ticket (not disclosed)."""

        with self._lock:
            existing = self._cases.get(case_id)
            if existing is not None:
                if existing.ticket_id != ticket_id:
                    return "collision", None
                return "already_exists", existing.model_copy(deep=True)
            case = build()
            self._cases[case_id] = case
            return "created", case.model_copy(deep=True)

    def cases_snapshot(self) -> dict[str, SupportCase]:
        with self._lock:
            return {k: v.model_copy(deep=True) for k, v in self._cases.items()}

    def snapshot(self) -> dict:
        """Deterministic, JSON-able image of ALL tenant state (T4 byte-comparison)."""

        with self._lock:
            return {
                "tenant": self.tenant_id,
                "business_date": self.business_date.isoformat(),
                "customers": copy.deepcopy(self._customers),
                "orders": {k: v.model_dump(mode="json") for k, v in sorted(self._orders.items())},
                "tracking": copy.deepcopy(self._tracking),
                "cases": {k: v.model_dump(mode="json") for k, v in sorted(self._cases.items())},
            }
