"""``CapabilityFactory`` of Property Maintenance (structural; no ``hermes_tenancy`` import).

Settings: the schema is EMPTY in Phase 03 (limits belong to the profile, outside temperature is
untrusted per-run input). Any key is rejected (fail-closed), so a typo can never silently disable
a control.

``prepare`` implements ADR L-1: ``customer_id`` is read as the resident, ``order_id`` as the unit.
A missing unit reference gives an empty ``unit_id`` -> the capability's ``unit_binding`` pre-step
degrades fail-closed (never guessed).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from hermes_capabilities.errors import CapabilityConfigurationError
from .capability import CAPABILITY_ID, PropertyPayload, build_capability
from .store import PropertyStore


# Binds every tool to the run's trusted tenant (the key itself is set only by the composer).
_BOUND_TRUSTED_PARAMS = MappingProxyType({"trusted_tenant_id": "tenant_id"})


@dataclass(frozen=True)
class _RunInput:
    subject_id: str
    message: str
    trusted_ids: Mapping[str, str]
    payload: object | None = None


class PropertyMaintenanceCapabilityFactory:
    capability_id = CAPABILITY_ID
    trusted_keys = frozenset({"resident_id", "unit_id", "request_id"})

    def build(self, settings: Mapping[str, object], scope):
        if not isinstance(settings, Mapping) or len(settings) != 0:
            raise CapabilityConfigurationError("invalid settings")
        try:
            store = scope.store(CAPABILITY_ID)
        except Exception:
            raise CapabilityConfigurationError("business store unavailable") from None
        if (
            not isinstance(store, PropertyStore)
            or store.tenant_id is None
            or store.tenant_id != getattr(scope, "tenant_id", None)
        ):
            raise CapabilityConfigurationError("business store unavailable")
        return build_capability(store, extra_trusted_params=_BOUND_TRUSTED_PARAMS)

    def prepare(self, ticket) -> _RunInput:
        ids = {"resident_id": ticket.customer_id, "request_id": ticket.ticket_id}
        if ticket.order_id:  # L-1; absent unit -> key absent -> unit_binding degrades (fail-closed)
            ids["unit_id"] = ticket.order_id
        return _RunInput(
            subject_id=ticket.ticket_id,
            message=ticket.message,
            trusted_ids=ids,
            payload=PropertyPayload(),
        )
